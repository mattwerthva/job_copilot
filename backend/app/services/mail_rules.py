"""Which mail is job mail, and which opportunity it belongs to.

Plan: `requirements/016_email_calendar_plan.md` D2 (the prefilter) and D3 (the
match ladder). Pure functions over an `Index` loaded once from the database,
so the rules are tested from fixtures and reused unchanged by I3's sync.

── D2, run INSIDE Gmail ─────────────────────────────────────────────────────
Each admission rule is turned into Gmail search queries (`queries()`), so
Gmail does the filtering and a message no rule admits is never fetched, not
even its headers. A personal message never leaves Google. The rules:

  label        — the owner's hand-applied label, the override
  address      — a counterpart address seen on an opportunity's notes
  contact_name — a contact's full name as a sender's display name
  domain       — a company domain (company URL, counterpart addresses)
  company_name — a tracked company's name in the subject or sender name
  ats          — an applicant-tracking-system sender
  job_board    — LinkedIn, Indeed and the like: counted on its own, because
                 their mail mixes real signal (a recruiter's message, an
                 application receipt) with alerts nobody asked a person about

── D3, the ladder, first unambiguous hit wins ───────────────────────────────
address → contact_name → domain → company_name, then a thread pass: an unmatched message
joins its thread's opportunity when the thread's matched messages agree on
one. A rule that finds two or more opportunities does not decide; the next
rule may. Nothing found anywhere is UNROUTED, for a person.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import getaddresses, parseaddr
from urllib.parse import urlparse

from app.db import query

LABEL = "job-search"

ATS_DOMAINS = (
    "greenhouse.io",
    "greenhouse-mail.io",
    "lever.co",
    "ashbyhq.com",
    "myworkday.com",
    "workday.com",
    "smartrecruiters.com",
    "icims.com",
    "jobvite.com",
    "bamboohr.com",
    "workablemail.com",
    "workable.com",
    "recruitee.com",
    "breezy.hr",
    "applytojob.com",
    "taleo.net",
    "successfactors.com",
    "rippling.com",
    "gem.com",
    "dover.com",
)

JOB_BOARD_DOMAINS = (
    "linkedin.com",
    "indeed.com",
    "indeedemail.com",
    "glassdoor.com",
    "ziprecruiter.com",
    "dice.com",
    "wellfound.com",
    "builtin.com",
    "otta.com",
    "welcometothejungle.com",
    "hired.com",
)

#: Scheduling services: one notification address books every employer's
#: calls ("New Event: <person> - <company> - <time>"). Shared like an ATS, but
#: with no admission rule of its own (no `from:calendly.com` query): personal
#: bookings come from the same address. One reaches the tracker when its
#: subject names a tracked company — `company_name` admits and routes it.
#: Learned from one assigned notice, the address once routed every booking
#: since the backfill began to that role (`017_mail_direction_fix.md` P5).
SCHEDULING_DOMAINS = ("calendly.com",)

#: A domain shared by everyone who uses it says nothing about an employer.
CONSUMER_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
    }
)

#: Statuses a reply can no longer change. `no_response` is NOT here: a reply to
#: a role that went quiet is exactly the mail this ingest exists to catch.
CLOSED_STATUSES = frozenset({"not_interested", "not_selected", "archived"})

#: Names shorter than this are matched CASE-SENSITIVELY, as written in the
#: tracker. Three letters case-insensitively is mostly noise ("ibx" inside
#: ordinary prose); as an acronym in a subject ("IBX Application Received")
#: it is the only clue there is. The first dry run skipped them and left
#: exactly that message unrouted.
SHORT_NAME_LENGTH = 4


def is_platform(domain: str) -> bool:
    """A domain many employers send through: mail, ATS, job boards, schedulers.
    Never a company's domain, wherever it was learned. The first dry run found
    a tracked company whose URL was a LinkedIn page, which made every LinkedIn
    notification "match" that opportunity by domain."""
    return _on(domain, (*CONSUMER_DOMAINS, *_SHARED_DOMAINS))


def _on(domain: str, platforms: Iterable[str]) -> bool:
    return any(domain == d or domain.endswith("." + d) for d in platforms)


def is_ats(domain: str) -> bool:
    return _on(domain, ATS_DOMAINS)


#: Senders whose one address speaks for many employers.
_SHARED_DOMAINS = (*ATS_DOMAINS, *JOB_BOARD_DOMAINS, *SCHEDULING_DOMAINS)


def is_shared_sender(domain: str) -> bool:
    """An ATS, a job board or a scheduler: one sending address for every
    employer, so it never becomes an address key, learned from a note, a
    contact or an assigned email. A person's consumer address (a recruiter's
    gmail.com) is NOT shared."""
    return _on(domain, _SHARED_DOMAINS)


#: Gmail accepts long queries, but not unboundedly; keep each one modest.
MAX_QUERY_CHARS = 1200


# ── the index ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CompanyName:
    name: str
    opportunity_ids: frozenset[int]
    open_ids: frozenset[int]
    case_sensitive: bool = False


@dataclass
class Index:
    """What mail is matched against, loaded once per run."""

    self_addresses: frozenset[str]
    address_opps: dict[str, set[int]] = field(default_factory=dict)
    domain_opps: dict[str, set[int]] = field(default_factory=dict)
    #: a contact's full name, normalised (`person_name`) → opportunities.
    contact_names: dict[str, set[int]] = field(default_factory=dict)
    companies: list[CompanyName] = field(default_factory=list)
    #: opportunity id → status, for the open/closed choice and the report.
    status: dict[int, str] = field(default_factory=dict)
    label: dict[int, str] = field(default_factory=dict)


def domain_of(address: str) -> str:
    return address.rsplit("@", 1)[-1].lower() if "@" in address else ""


def company_names(raw: str) -> list[str]:
    """`"Acme/Globex"` → `["Acme", "Globex"]`: the tracker joins an
    agency and its client with a slash, and mail may name either."""
    return [part.strip() for part in raw.split("/") if part.strip()]


def person_name(raw: str) -> str:
    """A display name as a lookup key: lower case, quotes dropped, single
    spaces. Empty unless it has two or more words, because a first name alone
    ("Sam") names too many people to route anyone's mail."""
    words = raw.replace('"', "").replace("'", "").lower().split()
    return " ".join(words) if len(words) >= 2 else ""


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def employer_names(raw: str) -> list[str]:
    """The names in a tracker company that can be an EMPLOYER: the client in
    `"Agency/Client"`, or the whole name when there is no slash."""
    names = company_names(raw)
    return names[1:] if len(names) > 1 else names


def domain_resembles(domain: str, company: str) -> bool:
    """Whether `domain` reads as the employer's own: `helixsystems.example`
    for "Helix Systems", `acme.example` for "Acme Corp", `mail.contoso.example`
    for "Contoso".

    A label equal to the squashed name, or, for names of four or more
    characters, one being a prefix of the other. Shorter names must be
    equal: "SEI" is a prefix of too many words."""
    labels = [lbl for lbl in domain.split(".")[:-1] if lbl]
    for name in employer_names(company):
        n = _squash(name)
        for label in labels:
            if label == n:
                return True
            if (
                len(n) >= SHORT_NAME_LENGTH
                and len(label) >= SHORT_NAME_LENGTH
                and (label.startswith(n) or n.startswith(label))
            ):
                return True
    return False


def host_of(url: str | None) -> str:
    if not url:
        return ""
    host = urlparse(url if "//" in url else f"//{url}").hostname or ""
    return host.lower().removeprefix("www.")


def build_index(
    self_addresses: Iterable[str],
    opportunities: Iterable[dict],
    attendee_addresses: Iterable[tuple[int, str]],
    contact_names: Iterable[tuple[int, str]] = (),
) -> Index:
    """Pure: the rows `load_index` reads, turned into lookup tables.

    `opportunities`: dicts with id, status, company, company_url, job_title.
    `attendee_addresses`: (opportunity_id, address) pairs from notes, contacts
    and stored emails. `contact_names`: (opportunity_id, name) pairs.
    """
    me = frozenset(a.lower() for a in self_addresses)
    index = Index(self_addresses=me)
    by_name: dict[str, tuple[str, set[int], set[int]]] = {}
    company_of: dict[int, str] = {}

    for opp in opportunities:
        company_of[opp["id"]] = opp.get("company") or ""
        oid = opp["id"]
        index.status[oid] = opp["status"]
        index.label[oid] = " — ".join(x for x in (opp.get("company"), opp.get("job_title")) if x)
        if (host := host_of(opp.get("company_url"))) and not is_platform(host):
            index.domain_opps.setdefault(host, set()).add(oid)
        for name in company_names(opp.get("company") or ""):
            key = name if len(name) < SHORT_NAME_LENGTH else name.lower()
            _, ids, open_ids = by_name.setdefault(key, (name, set(), set()))
            ids.add(oid)
            if opp["status"] not in CLOSED_STATUSES:
                open_ids.add(oid)

    for oid, address in attendee_addresses:
        address = address.lower().strip()
        domain = domain_of(address)
        # `no-reply@greenhouse.io` on one opportunity's mail says nothing about
        # the next message from it, which is about some other employer.
        if not address or address in me or is_shared_sender(domain):
            continue
        index.address_opps.setdefault(address, set()).add(oid)
        # A person's address names a domain, but not always the employer's.
        # A staffing agency is one domain with dozens of recruiters on
        # unrelated roles: learned from one of them, it routed every other
        # one's mail to that opportunity. So an address teaches its domain
        # only when the domain reads as the employer's own (the client, not
        # the agency, in "Agency/Client"). The person's address still matches.
        if domain and not is_platform(domain) and domain_resembles(domain, company_of.get(oid, "")):
            index.domain_opps.setdefault(domain, set()).add(oid)

    for oid, name in contact_names:
        if key := person_name(name):
            index.contact_names.setdefault(key, set()).add(oid)

    index.companies = [
        CompanyName(name, frozenset(ids), frozenset(open_ids), len(name) < SHORT_NAME_LENGTH)
        for name, ids, open_ids in by_name.values()
    ]
    return index


def load_index(self_addresses: Iterable[str]) -> Index:
    """The tracker's side of matching: every pipeline opportunity with its
    company, and every counterpart address any note, contact or email holds.

    Emails count only when a PERSON placed them (`assigned`). Learning from
    rule-matched rows would let the rules teach themselves: one wrong match
    becomes an address key, and the next sync repeats the mistake as fact."""
    opportunities = query(
        """
        SELECT o.id, o.status, o.job_title, c.name AS company, c.url AS company_url
        FROM opportunities o LEFT JOIN companies c ON c.id = o.company_id
        WHERE o.kind = 'pipeline'
        """
    )
    addresses = query(
        """
        SELECT n.opportunity_id AS opp, a->>'email' AS address
          FROM notes n, jsonb_array_elements(n.attendees) a
         WHERE n.opportunity_id IS NOT NULL AND a->>'email' IS NOT NULL
        UNION
        SELECT oc.opportunity_id, c.email
          FROM opportunity_contacts oc JOIN contacts c ON c.id = oc.contact_id
         WHERE c.email IS NOT NULL
        UNION
        SELECT e.opportunity_id, e.from_addr
          FROM emails e
         WHERE e.triage_status = 'assigned' AND e.from_addr LIKE '%%@%%'
        """
    )
    names = query(
        """
        SELECT oc.opportunity_id AS opp, c.name
          FROM opportunity_contacts oc JOIN contacts c ON c.id = oc.contact_id
          JOIN opportunities o ON o.id = oc.opportunity_id
         WHERE o.kind = 'pipeline'
        """
    )
    return build_index(
        self_addresses,
        opportunities,
        [(row["opp"], parseaddr(row["address"])[1]) for row in addresses],
        [(row["opp"], row["name"]) for row in names],
    )


#: The plan's "open" for the backfill window (D6) and its coverage counts.
OPEN_STATUSES = ("bookmark", "applied", "screening", "interviewing", "on_hold")


def oldest_open_created() -> datetime | None:
    """D6: the first sync reads back to when the oldest open opportunity began."""
    row = query(
        "SELECT min(created_at) AS at FROM opportunities "
        "WHERE kind = 'pipeline' AND status = ANY(%(open)s)",
        {"open": list(OPEN_STATUSES)},
    )
    return row[0]["at"] if row else None


# ── D2: rules as Gmail queries ────────────────────────────────────────────────


def _quoted(text: str) -> str:
    return '"' + text.replace('"', "") + '"'


def _chunks(prefix: str, terms: list[str]) -> list[str]:
    """`prefix (t1 OR t2 …)`, split so no query passes MAX_QUERY_CHARS."""
    out: list[str] = []
    current: list[str] = []
    for term in terms:
        candidate = current + [term]
        if current and len(prefix) + len(" OR ".join(candidate)) + 3 > MAX_QUERY_CHARS:
            out.append(f"{prefix} ({' OR '.join(current)})")
            candidate = [term]
        current = candidate
    if current:
        out.append(f"{prefix} ({' OR '.join(current)})")
    return out


#: Every rule, as the I2 dry run measured them.
ALL_RULES = ("label", "address", "contact_name", "domain", "company_name", "ats", "job_board")
#: What the sync admits. `job_board` is out: I2 found it was 286 of the 388
#: unrouted messages, and the recruiter threads it was there for come in
#: through thread expansion once the owner replies (`gmail_sync`).
SYNC_RULES = ("label", "address", "contact_name", "domain", "company_name", "ats")


def queries(
    index: Index, since: datetime, rules: Iterable[str] = ALL_RULES
) -> list[tuple[str, str]]:
    """(rule, Gmail query) pairs. Each rule's queries are unioned by the caller,
    which remembers every rule that admitted a message."""
    wanted = set(rules)
    # Drafts are not mail yet (027 S2); the sync also drops any a thread brings in.
    prefix = f"after:{since:%Y/%m/%d} -in:drafts"
    domains = sorted(index.domain_opps)
    out: list[tuple[str, str]] = [("label", f"{prefix} label:{LABEL}")] if "label" in wanted else []
    by_rule: list[tuple[str, list[str]]] = [
        ("address", [t for a in sorted(index.address_opps) for t in (f"from:{a}", f"to:{a}")]),
        # Gmail's from: matches a sender's display name as well as the address.
        ("contact_name", [f"from:{_quoted(n)}" for n in sorted(index.contact_names)]),
        ("domain", [t for d in domains for t in (f"from:{d}", f"to:{d}")]),
        (
            "company_name",
            [
                t
                for c in sorted(index.companies, key=lambda c: c.name.lower())
                for t in (f"subject:{_quoted(c.name)}", f"from:{_quoted(c.name)}")
            ],
        ),
        ("ats", [f"from:{d}" for d in ATS_DOMAINS]),
        ("job_board", [f"from:{d}" for d in JOB_BOARD_DOMAINS]),
    ]
    for rule, terms in by_rule:
        if rule in wanted:
            out += [(rule, q) for q in _chunks(prefix, terms)]
    return out


# ── a message, as the ladder sees it ──────────────────────────────────────────


@dataclass(frozen=True)
class Message:
    id: str
    thread_id: str
    from_addr: str
    from_name: str
    #: Every address on it that is not the owner's: From, To and Cc.
    counterparts: tuple[str, ...]
    subject: str
    sent_by_me: bool
    #: Has a List-Unsubscribe or List-Id header: a newsletter, a notification,
    #: an ATS template. Not proof of noise, but not a person writing either.
    bulk: bool = False
    internal_date: datetime | None = None
    labels: tuple[str, ...] = ()


def parse_message(raw: dict, self_addresses: frozenset[str]) -> Message:
    """A Gmail `format=metadata` message → `Message`."""
    headers: dict[str, str] = {}
    for h in raw.get("payload", {}).get("headers", []):
        headers.setdefault(h["name"].lower(), h["value"])
    from_name, from_addr = parseaddr(headers.get("from", ""))
    from_addr = from_addr.lower()
    everyone = getaddresses([headers.get("from", ""), headers.get("to", ""), headers.get("cc", "")])
    counterparts = tuple(
        dict.fromkeys(
            a.lower() for _, a in everyone if a and "@" in a and a.lower() not in self_addresses
        )
    )
    millis = raw.get("internalDate")
    return Message(
        id=raw["id"],
        thread_id=raw.get("threadId", raw["id"]),
        from_addr=from_addr,
        from_name=from_name,
        counterparts=counterparts,
        subject=headers.get("subject", ""),
        sent_by_me=from_addr in self_addresses,
        bulk="list-unsubscribe" in headers or "list-id" in headers,
        internal_date=datetime.fromtimestamp(int(millis) / 1000) if millis else None,
        labels=tuple(raw.get("labelIds", [])),
    )


# ── D3: the ladder ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Match:
    opportunity_id: int | None
    #: address | contact_name | domain | company_name | thread, or None when unrouted.
    method: str | None
    #: For an unrouted message: "ambiguous" (a rule found several) or "no_match".
    why_unrouted: str | None = None


def _names_in(text: str, index: Index) -> list[CompanyName]:
    found = []
    for company in index.companies:
        flags = 0 if company.case_sensitive else re.IGNORECASE
        if re.search(rf"(?<!\w){re.escape(company.name)}(?!\w)", text, flags):
            found.append(company)
    return found


def _one(opps: set[int], index: Index) -> int | None:
    """The single opportunity, or the single open one among several."""
    if len(opps) == 1:
        return next(iter(opps))
    open_ = {o for o in opps if index.status.get(o) not in CLOSED_STATUSES}
    return next(iter(open_)) if len(open_) == 1 else None


def match(message: Message, index: Index) -> Match:
    ambiguous = False

    by_address: set[int] = set()
    for address in message.counterparts:
        by_address |= index.address_opps.get(address, set())
    if by_address:
        if (oid := _one(by_address, index)) is not None:
            return Match(oid, "address")
        ambiguous = True

    # A person the tracker knows by name, writing from an address it has not
    # seen: a recruiter's work address when only a calendar alias was on the
    # meeting. Only the sender: a stored message keeps To/Cc addresses, not names.
    if not message.sent_by_me and (key := person_name(message.from_name)):
        if by_name := index.contact_names.get(key):
            if (oid := _one(by_name, index)) is not None:
                return Match(oid, "contact_name")
            ambiguous = True

    by_domain: set[int] = set()
    for address in message.counterparts:
        domain = domain_of(address)
        if domain and not is_platform(domain):
            for known, opps in index.domain_opps.items():
                if domain == known or domain.endswith("." + known):
                    by_domain |= opps
    if by_domain:
        if (oid := _one(by_domain, index)) is not None:
            return Match(oid, "domain")
        ambiguous = True

    # A company named in BULK mail is usually being written about, not
    # writing: a newsletter mentioning it, a LinkedIn post by someone who
    # works there. The second dry run found those were most of this rule's
    # false matches. An ATS's bulk mail is the exception, because naming
    # the employer is all it does; a job board's never is.
    sender = domain_of(message.from_addr)
    trusted_bulk = is_ats(sender)
    from_board = _on(sender, JOB_BOARD_DOMAINS)
    names_apply = not from_board and (not message.bulk or trusted_bulk)
    names = _names_in(f"{message.subject}\n{message.from_name}", index) if names_apply else []
    if names:
        if len(names) == 1 and (oid := _one(set(names[0].opportunity_ids), index)) is not None:
            return Match(oid, "company_name")
        ambiguous = True

    return Match(None, None, "ambiguous" if ambiguous else "no_match")


def thread_pass(messages: list[Message], matches: dict[str, Match]) -> dict[str, Match]:
    """An unrouted message joins its thread's opportunity when every matched
    message in the thread agrees on one."""
    by_thread: dict[str, set[int]] = defaultdict(set)
    for m in messages:
        if (found := matches[m.id]).opportunity_id is not None:
            by_thread[m.thread_id].add(found.opportunity_id)
    out = dict(matches)
    for m in messages:
        opps = by_thread.get(m.thread_id, set())
        if out[m.id].opportunity_id is None and len(opps) == 1:
            out[m.id] = Match(next(iter(opps)), "thread")
    return out
