"""Measure the mail rules on real headers, and store nothing.

    uv run python -m app.mail_dryrun                 # window from the oldest open opportunity
    uv run python -m app.mail_dryrun --show 20       # more sample subjects per bucket
    uv run python -m app.mail_dryrun --sent          # what `in:sent` would add (I3d-3)

Plan: `requirements/016_email_calendar_plan.md` I2. Runs the D2 rules as Gmail
queries, reads `format=metadata` for what they admit (headers, never a body),
runs the D3 ladder, and prints counts. It writes nothing: not to the database,
not to disk. The printout names real companies, so it stays in the terminal;
the plan records only the aggregate numbers.

What it decides: whether the deterministic ladder routes enough mail to ship
I3 as planned, or D3 needs a model step for the unrouted share; and which
rules (job boards, short names) are signal or noise.
"""

import argparse
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.gmail_client import Gmail
from app.google_auth import GoogleAuthExpired, GoogleAuthFailed, GoogleAuthMissing
from app.services import mail_rules
from app.services.mail_rules import Index, Match, Message

RULE_ORDER = mail_rules.ALL_RULES


@dataclass
class Report:
    since: datetime
    queries: int = 0
    #: message id → every rule whose query returned it.
    admitted_by: dict[str, set[str]] = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)
    matches: dict[str, Match] = field(default_factory=dict)
    seconds: float = 0.0


def run(gmail: Gmail, index: Index, since: datetime, *, workers: int = 4, log=print) -> Report:
    started = time.monotonic()
    report = Report(since=since)
    for rule, q in mail_rules.queries(index, since):
        report.queries += 1
        for message_id, _thread in gmail.message_ids(q):
            report.admitted_by.setdefault(message_id, set()).add(rule)
    log(
        f"{len(report.admitted_by)} messages admitted by {report.queries} queries; reading headers…"
    )

    ids = sorted(report.admitted_by)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, raw in enumerate(pool.map(gmail.metadata, ids), start=1):
            report.messages.append(mail_rules.parse_message(raw, index.self_addresses))
            if n % 250 == 0:
                log(f"  {n}/{len(ids)}")

    first = {m.id: mail_rules.match(m, index) for m in report.messages}
    report.matches = mail_rules.thread_pass(report.messages, first)
    report.seconds = time.monotonic() - started
    return report


# ── the printout ──────────────────────────────────────────────────────────────


def _pct(n: int, d: int) -> str:
    return f"{n:>5}  ({100 * n / d:4.1f}%)" if d else f"{n:>5}"


#: Gmail's inbox tabs, as label ids on each message. "sent" is the owner's.
_CATEGORY = {
    "CATEGORY_PERSONAL": "primary",
    "CATEGORY_UPDATES": "updates",
    "CATEGORY_PROMOTIONS": "promotions",
    "CATEGORY_SOCIAL": "social",
    "CATEGORY_FORUMS": "forums",
}


def _categories(messages: list[Message]) -> Counter:
    out: Counter = Counter()
    for m in messages:
        if m.sent_by_me:
            out["sent"] += 1
            continue
        tabs = [_CATEGORY[label] for label in m.labels if label in _CATEGORY]
        out[tabs[0] if tabs else "primary"] += 1
    return out


def render(report: Report, index: Index, *, show: int = 10) -> str:
    out: list[str] = []
    w = out.append
    total = len(report.messages)
    w(
        f"\nmail dry run — since {report.since:%Y-%m-%d}, {report.queries} Gmail queries, "
        f"{report.seconds:.0f}s. NOTHING WAS STORED.\n"
    )
    sent = sum(m.sent_by_me for m in report.messages)
    w(f"admitted messages     {total}   (sent by you: {sent})")

    w("\n── D2: what each rule admits ─────────────────────────────")
    w(f"{'rule':14} {'admitted':>8} {'only this rule':>15} {'→ matched':>10} {'→ unrouted':>11}")
    for rule in RULE_ORDER:
        ids = [i for i, rules in report.admitted_by.items() if rule in rules]
        only = sum(1 for i in ids if report.admitted_by[i] == {rule})
        matched = sum(1 for i in ids if report.matches[i].opportunity_id is not None)
        w(f"{rule:14} {len(ids):>8} {only:>15} {matched:>10} {len(ids) - matched:>11}")

    w("\n── D3: how the ladder routed them ────────────────────────")
    methods = Counter(m.method or f"unrouted: {m.why_unrouted}" for m in report.matches.values())
    for key in (
        "address",
        "contact_name",
        "domain",
        "company_name",
        "thread",
        "unrouted: ambiguous",
        "unrouted: no_match",
    ):
        w(f"{key:22} {_pct(methods.get(key, 0), total)}")

    # Precision, which the counts above cannot show: WHO each method matched,
    # and which Gmail tab it landed in. A method whose matches are mostly
    # promotions from one sender is matching a newsletter, not a recruiter.
    by_id = {m.id: m for m in report.messages}
    w("\n── who each method matched (top sender domains · Gmail category) ──")
    for key in ("address", "contact_name", "domain", "company_name", "thread"):
        picked = [by_id[i] for i, f in report.matches.items() if f.method == key]
        if not picked:
            continue
        senders = Counter(mail_rules.domain_of(m.from_addr) for m in picked if not m.sent_by_me)
        w(f"{key:13} " + ", ".join(f"{d} {n}" for d, n in senders.most_common(6)))
        w(f"{'':13} " + ", ".join(f"{c} {n}" for c, n in _categories(picked).most_common()))

    w("\n── coverage of open opportunities ────────────────────────")
    per_opp: dict[int, list[Message]] = defaultdict(list)
    for mid, found in report.matches.items():
        if found.opportunity_id is not None:
            per_opp[found.opportunity_id].append(by_id[mid])
    open_ids = [o for o, s in index.status.items() if s in mail_rules.OPEN_STATUSES]
    recent = datetime.now() - timedelta(days=30)
    with_mail = [o for o in open_ids if per_opp.get(o)]
    with_recent = [
        o
        for o in open_ids
        if any(m.internal_date and m.internal_date >= recent for m in per_opp.get(o, []))
    ]
    w(f"open opportunities          {len(open_ids)}")
    w(f"  with any matched mail     {len(with_mail)}")
    w(f"  with matched mail ≤30d    {len(with_recent)}")
    w(f"  opportunities matched, any status: {len(per_opp)}")
    missing = [index.label[o] or f"#{o}" for o in open_ids if o not in per_opp]
    if missing:
        w("  open, no mail matched:   " + "; ".join(sorted(missing)[:40]))

    w("\n── company_name rule ─────────────────────────────────────")
    hits = Counter(
        index.label.get(found.opportunity_id, "?").split(" — ")[0]
        for found in report.matches.values()
        if found.method == "company_name"
    )
    w("matched per company (top 15): " + ", ".join(f"{c} {n}" for c, n in hits.most_common(15)))

    def samples(title: str, picked: list[Message]) -> None:
        if not show or not picked:
            return
        w(f"\n── sample: {title} ({len(picked)}) ──")
        for m in sorted(picked, key=lambda m: m.internal_date or datetime.min, reverse=True)[:show]:
            when = f"{m.internal_date:%m-%d}" if m.internal_date else "     "
            who = mail_rules.domain_of(m.from_addr) or m.from_addr
            w(f"  {when}  {who[:28]:28}  {m.subject[:80]}")

    unrouted = [by_id[i] for i, f in report.matches.items() if f.opportunity_id is None]
    samples(
        "unrouted, ambiguous",
        [m for m in unrouted if report.matches[m.id].why_unrouted == "ambiguous"],
    )
    samples(
        "unrouted, no match",
        [m for m in unrouted if report.matches[m.id].why_unrouted == "no_match"],
    )
    samples(
        "job_board, admitted",
        [by_id[i] for i, rules in report.admitted_by.items() if "job_board" in rules],
    )
    return "\n".join(out)


# ── --sent: what `in:sent` would add (017_mail_direction_fix.md I3d-3) ────────────


def by_recipient_domain(m: Message, index: Index) -> set[int]:
    """Candidate rung for owner-sent mail, measured before it is built: the
    opportunities whose company a counterpart's domain resembles
    (`domain_resembles`), so `acme.example` finds Acme with no stored URL."""
    found: set[int] = set()
    for address in m.counterparts:
        domain = mail_rules.domain_of(address)
        if not domain or mail_rules.is_platform(domain):
            continue
        for company in index.companies:
            if mail_rules.domain_resembles(domain, company.name):
                found |= company.opportunity_ids
    return found


@dataclass
class SentReport:
    since: datetime
    total: int = 0
    #: stored rows' triage_status, for sent mail already in the database.
    stored: Counter = field(default_factory=Counter)
    #: for sent mail NOT stored: which route would take it, or why none.
    new: Counter = field(default_factory=Counter)
    #: route → open / closed, for the routed new messages.
    new_open: Counter = field(default_factory=Counter)
    samples: dict[str, list[Message]] = field(default_factory=lambda: defaultdict(list))
    seconds: float = 0.0


def _no_route_reason(m: Message) -> str:
    domains = [mail_rules.domain_of(a) for a in m.counterparts]
    if not domains:
        return "none: to yourself only"
    if all(d in mail_rules.CONSUMER_DOMAINS for d in domains):
        return "none: consumer domains only"
    if all(mail_rules.is_platform(d) for d in domains):
        return "none: platforms only"
    return "none: other domain"


def run_sent(
    gmail, index: Index, since: datetime, stored: dict[str, dict], thread_opps, *, workers: int = 4
) -> SentReport:
    """`stored`: external_id → {triage_status}. `thread_opps`: thread id → the
    opportunities stored, routed messages of that thread sit on."""
    started = time.monotonic()
    report = SentReport(since=since)
    ids = [mid for mid, _ in gmail.message_ids(f"in:sent after:{since:%Y/%m/%d}")]
    report.total = len(ids)
    for mid in ids:
        if mid in stored:
            report.stored[stored[mid]["triage_status"]] += 1
    fresh = [mid for mid in ids if mid not in stored]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        messages = [
            mail_rules.parse_message(r, index.self_addresses)
            for r in pool.map(gmail.metadata, fresh)
        ]

    for m in messages:
        found = mail_rules.match(m, index)
        route = None
        if found.opportunity_id is not None:
            route, oid = f"ladder: {found.method}", found.opportunity_id
        elif len(opps := thread_opps.get(m.thread_id, set())) == 1:
            route, oid = "thread (stored)", next(iter(opps))
        elif cands := by_recipient_domain(m, index):
            oid = mail_rules._one(cands, index)
            route = "recipient_domain" if oid is not None else "recipient_domain: ambiguous"
        elif found.why_unrouted == "ambiguous":
            route, oid = "ladder: ambiguous", None
        else:
            route, oid = _no_route_reason(m), None
        report.new[route] += 1
        if oid is not None:
            closed = index.status.get(oid) in mail_rules.CLOSED_STATUSES
            report.new_open[f"{route} → {'closed' if closed else 'open'}"] += 1
        report.samples[route].append(m)
    report.seconds = time.monotonic() - started
    return report


def render_sent(report: SentReport, *, show: int = 10) -> str:
    out: list[str] = []
    w = out.append
    w(
        f"\nsent dry run — in:sent since {report.since:%Y-%m-%d}, {report.seconds:.0f}s. "
        "NOTHING WAS STORED.\n"
    )
    stored = sum(report.stored.values())
    new = sum(report.new.values())
    w(f"sent in window        {report.total}")
    w(f"  already stored      {_pct(stored, report.total)}")
    for status, n in report.stored.most_common():
        w(f"    {status:18}{n:>5}")
    w(f"  not stored          {_pct(new, report.total)}")
    w("\n── not stored: which route would take it ─────────────────")
    for route, n in sorted(report.new.items()):
        w(f"  {route:30} {_pct(n, new)}")
    if report.new_open:
        w("\n── routed, by the opportunity's state ────────────────────")
        for key, n in sorted(report.new_open.items()):
            w(f"  {key:40} {n:>5}")
    if show:
        for route, picked in sorted(report.samples.items()):
            if route.startswith("ladder: ") and route != "ladder: ambiguous":
                continue
            w(f"\n── sample: {route} ({len(picked)}) ──")
            for m in sorted(picked, key=lambda m: m.internal_date or datetime.min, reverse=True)[
                :show
            ]:
                when = f"{m.internal_date:%m-%d}" if m.internal_date else "     "
                to = ", ".join(sorted({mail_rules.domain_of(a) for a in m.counterparts}))
                w(f"  {when}  {to[:28]:28}  {m.subject[:80]}")
    return "\n".join(out)


def stored_sent_checks(index: Index) -> str:
    """Two checks on sent mail already stored, from the database alone.

    Lag: how long a sent message waited to be stored, for mail sent after the
    first sync (the backfill stored everything late by construction). A lag
    over one sync interval is a message no rule admitted when it was sent.

    Precision: the candidate recipient-domain rung over stored sent rows,
    against where they sit. `assigned` is a person's placement, the truth."""
    from app.db import query

    me = index.self_addresses
    rows = query(
        """
        SELECT external_id, thread_id, from_addr, from_name, to_addrs, subject, is_bulk,
               labels, opportunity_id, triage_status, occurred_at, created_at,
               created_at - occurred_at AS lag
        FROM emails
        WHERE source = 'gmail' AND 'SENT' = ANY(labels)
          AND triage_status IN ('matched', 'assigned')
        """
    )
    first_sync = query("SELECT min(created_at) AS at FROM emails WHERE source = 'gmail'")[0]["at"]
    out = [f"\n── stored sent mail: {len(rows)} rows (matched + assigned) ──"]
    lag: Counter = Counter()
    for r in rows:
        if r["occurred_at"] is None or r["occurred_at"] <= first_sync:
            continue
        hours = r["lag"].total_seconds() / 3600
        lag["≤ 1h" if hours <= 1 else "1h – 1d" if hours <= 24 else "> 1d"] += 1
    out.append(f"lag, sent after the first sync ({first_sync:%Y-%m-%d}): " + str(dict(lag)))

    verdict: Counter = Counter()
    for r in rows:
        everyone = [(r["from_addr"] or "").lower(), *r["to_addrs"]]
        m = Message(
            id=r["external_id"],
            thread_id=r["thread_id"] or r["external_id"],
            from_addr=(r["from_addr"] or "").lower(),
            from_name=r["from_name"] or "",
            counterparts=tuple(dict.fromkeys(a for a in everyone if a and a not in me)),
            subject=r["subject"] or "",
            sent_by_me=True,
        )
        cands = by_recipient_domain(m, index)
        oid = mail_rules._one(cands, index) if cands else None
        if not cands:
            v = "no candidate"
        elif oid is None:
            v = "ambiguous"
        elif oid == r["opportunity_id"]:
            v = "agrees"
        else:
            v = "DISAGREES"
        verdict[(r["triage_status"], v)] += 1
    out.append("recipient_domain rung vs where the row sits:")
    for (status, v), n in sorted(verdict.items()):
        out.append(f"  {status:9} {v:14} {n:>5}")
    return "\n".join(out)


def _stored_sent_context() -> tuple[dict[str, dict], dict[str, set[int]]]:
    from app.db import query

    stored = {
        r["external_id"]: r
        for r in query("SELECT external_id, triage_status FROM emails WHERE source = 'gmail'")
    }
    thread_opps: dict[str, set[int]] = defaultdict(set)
    for r in query(
        "SELECT thread_id, opportunity_id FROM emails WHERE source = 'gmail' "
        "AND opportunity_id IS NOT NULL AND thread_id IS NOT NULL"
    ):
        thread_opps[r["thread_id"]].add(r["opportunity_id"])
    return stored, thread_opps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", type=datetime.fromisoformat, help="YYYY-MM-DD; default: plan D6")
    parser.add_argument("--show", type=int, default=10, help="sample subjects per bucket (0: none)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument(
        "--sent", action="store_true", help="measure what `in:sent` would add (I3d-3)"
    )
    args = parser.parse_args(argv)

    if args.sent:
        try:
            gmail = Gmail()
            me = gmail.profile()["emailAddress"]
            since = args.since or mail_rules.oldest_open_created()
            if since is None:
                print("no open opportunities, so no window to read", file=sys.stderr)
                return 1
            index = mail_rules.load_index([me])
            stored, thread_opps = _stored_sent_context()
            report = run_sent(
                gmail, index, since.replace(tzinfo=None), stored, thread_opps, workers=args.workers
            )
        except (GoogleAuthMissing, GoogleAuthExpired, GoogleAuthFailed) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(render_sent(report, show=args.show))
        print(stored_sent_checks(index))
        return 0

    try:
        gmail = Gmail()
        me = gmail.profile()["emailAddress"]
        since = args.since or mail_rules.oldest_open_created()
        if since is None:
            print("no open opportunities, so no window to read", file=sys.stderr)
            return 1
        index = mail_rules.load_index([me])
        print(
            f"index: {len(index.address_opps)} addresses, {len(index.domain_opps)} domains, "
            f"{len(index.companies)} company names"
        )
        report = run(gmail, index, since.replace(tzinfo=None), workers=args.workers)
    except (GoogleAuthMissing, GoogleAuthExpired, GoogleAuthFailed) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(render(report, index, show=args.show))
    return 0


if __name__ == "__main__":
    sys.exit(main())
