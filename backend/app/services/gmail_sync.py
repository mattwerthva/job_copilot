"""Gmail sync: admit, store thin, route, and keep routing.

Plan: `requirements/016_email_calendar_plan.md` D2, D3, D5. Two task kinds on the
worker, both derived:

  sync_gmail        SYNC_OWED — the last sync STARTED longer ago than the
                    interval. One live task at a time (subject-less kind).
  fetch_email_body  BODY_OWED — attached to an opportunity, body not yet read.

── one sync ─────────────────────────────────────────────────────────────────
1. Run the D2 rules as Gmail queries over the whole window (D6). Listing ids
   is cheap, so every sync re-asks every question. That is what catches mail
   that only BECAME job mail: a company added to the tracker today, a label
   applied to an old message. A `history.list` cursor (D5 as planned) sees
   only what changed in the mailbox, not what changed in the tracker.
2. Read headers (`format=metadata`) for ids not already stored. A stored row,
   tombstones included, is never read again by the sync.
3. Thread expansion: a thread in which a NEW message matched by rule is read
   whole (`threads.get`, metadata). It brings in the LinkedIn side of a
   recruiter conversation because the owner replied, not because LinkedIn
   sent something — the reason `job_board` stopped being an admission rule.
4. The ladder (D3) over new messages AND every stored row the rules still
   own (`matched`, `unrouted`), so a row unrouted last week is routed this
   week once the tracker knows its sender. Then: a thread a person placed
   pulls its rule-owned messages to the person's opportunity; then the
   thread pass for whatever is still unrouted.
5. Store. A Gmail draft is never stored (027 S2): it has no `SENT` label, so
   the ledger would read it as inbound, the employer replying. Its sent copy
   is a message of its own, admitted like any other. A new message is
   matched, unrouted, or a tombstone: `personal` for an ignored sender,
   `filtered` for unmatched bulk mail that is not from an ATS and not
   hand-labelled, or for a thread-expansion message that is still
   unmatched (it never passed D2, so it gets no row to triage).

The sync never reads a body and never calls a model.
"""

import base64
import html
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from email.utils import getaddresses
from pathlib import Path

import httpx
from psycopg.types.json import Jsonb

from app.config import Settings, get_settings
from app.db import execute, query, query_one, transaction
from app.enums import RULE_OWNED, MatchMethod, Source, TriageStatus
from app.models import GmailSyncStatus
from app.services import mail_rules
from app.services.mail_rules import Match, Message

SOURCE = "gmail"

#: SQL over nothing: is a sync owed? `request_sync` clears `last_started_at`.
SYNC_OWED = """
    NOT EXISTS (
      SELECT 1 FROM sync_state s
      WHERE s.source = 'gmail'
        AND s.last_started_at > now() - make_interval(secs => %(interval)s)
    )
"""

#: SQL over `emails e`: is a body owed?
BODY_OWED = """
    e.source = 'gmail'
    AND e.triage_status IN ('matched', 'assigned')
    AND e.body_fetched_at IS NULL
"""

#: A body longer than this is cut. Long bodies are quoted reply chains, and
#: every message in the chain is stored on its own anyway.
MAX_BODY_CHARS = 50_000


@dataclass
class SyncSummary:
    admitted: int = 0  # ids the D2 queries returned
    new: int = 0  # of those, not stored before
    matched: int = 0  # new rows the rules attached
    unrouted: int = 0  # new rows left for triage
    filtered: int = 0  # new tombstones: unmatched bulk or thread-only mail
    personal: int = 0  # new tombstones: ignored senders
    via_thread: int = 0  # messages read because a thread matched
    rerouted: int = 0  # stored rule-owned rows the rules moved
    contacts_learned: int = 0  # contacts given the address their mail comes from


def is_connected(settings: Settings | None = None) -> bool:
    """Signed in (`make google-auth`). The worker neither derives nor claims
    Gmail tasks without it, so they do not burn their attempts on a refusal."""
    return Path((settings or get_settings()).google_token_path).exists()


# ── the sync ──────────────────────────────────────────────────────────────────


def sync(gmail, *, workers: int = 4) -> SyncSummary:
    """One sync. `gmail` is an `app.gmail_client.Gmail` (or a fake with the
    same five methods). Records its start, and its outcome, in `sync_state`.

    Starting clears the last error, so a page reading the row can tell a
    retry that is running from the failure before it."""
    execute(
        """
        INSERT INTO sync_state (source, last_started_at) VALUES (%(s)s, now())
        ON CONFLICT (source) DO UPDATE SET last_started_at = now(), last_error = NULL
        """,
        {"s": SOURCE},
    )
    try:
        summary = _sync(gmail, workers)
    except Exception as exc:
        execute(
            "UPDATE sync_state SET last_error = %(e)s WHERE source = %(s)s",
            {"e": f"{type(exc).__name__}: {exc}"[:2000], "s": SOURCE},
        )
        raise
    execute(
        """
        UPDATE sync_state
        SET last_success_at = now(), last_error = NULL, last_summary = %(sum)s
        WHERE source = %(s)s
        """,
        {"sum": Jsonb(asdict(summary)), "s": SOURCE},
    )
    return summary


def _sync(gmail, workers: int) -> SyncSummary:
    summary = SyncSummary()
    since = mail_rules.oldest_open_created()
    if since is None:
        return summary  # nothing open, so no window to read (D6)
    me = gmail.profile()["emailAddress"].lower()
    index = mail_rules.load_index([me])

    # 1. D2, inside Gmail.
    admitted: dict[str, set[str]] = {}
    for rule, q in mail_rules.queries(index, since.replace(tzinfo=None), mail_rules.SYNC_RULES):
        for message_id, _thread in gmail.message_ids(q):
            admitted.setdefault(message_id, set()).add(rule)
    summary.admitted = len(admitted)

    # 2. Headers, for what is not stored.
    known = {
        r["external_id"]
        for r in query("SELECT external_id FROM emails WHERE source = %(s)s", {"s": SOURCE})
    }
    new_ids = sorted(set(admitted) - known)
    raws: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for raw in pool.map(gmail.metadata, new_ids):
            if not is_draft(raw):
                raws[raw["id"]] = raw
    fresh = {mid: mail_rules.parse_message(raw, index.self_addresses) for mid, raw in raws.items()}
    summary.new = len(fresh)

    # 3. Thread expansion, for threads where a new message matched by rule.
    first = {mid: mail_rules.match(m, index) for mid, m in fresh.items()}
    matched_threads = sorted(
        {fresh[mid].thread_id for mid, f in first.items() if f.opportunity_id is not None}
    )
    via_thread: set[str] = set()
    for thread_id in matched_threads:
        for raw in gmail.thread(thread_id):
            mid = raw["id"]
            if mid in known or mid in fresh or is_draft(raw):
                continue
            raws[mid] = raw
            fresh[mid] = mail_rules.parse_message(raw, index.self_addresses)
            first[mid] = mail_rules.match(fresh[mid], index)
            via_thread.add(mid)
    summary.via_thread = len(via_thread)
    summary.new = len(fresh)

    # 4. The ladder, over new messages and every row the rules still own.
    stored = _stored_rule_owned(index.self_addresses)
    for mid, (m, _row) in stored.items():
        first[mid] = mail_rules.match(m, index)
    messages = [m for m in fresh.values()] + [m for m, _ in stored.values()]
    anchors = _human_anchors({m.thread_id for m in messages})
    final = _route(messages, first, anchors)

    # 5. Store.
    ignored = {r["address"] for r in query("SELECT address FROM ignored_senders")}
    with transaction() as conn:
        for mid, m in fresh.items():
            found = final[mid]
            status = _status_for(m, found, admitted.get(mid, set()), mid in via_thread, ignored)
            setattr(summary, status.value, getattr(summary, status.value) + 1)
            if status in (TriageStatus.PERSONAL, TriageStatus.FILTERED):
                _insert_tombstone(conn, mid, status)
            else:
                _insert_thin(conn, raws[mid], m, found, status)
        for mid, (_m, row) in stored.items():
            found = final[mid]
            status = TriageStatus.MATCHED if found.opportunity_id else TriageStatus.UNROUTED
            if (row["opportunity_id"], row["match_method"]) != (found.opportunity_id, found.method):
                conn.execute(
                    """
                    UPDATE emails
                    SET opportunity_id = %(opp)s, triage_status = %(st)s,
                        match_method = %(how)s, triaged_at = now()
                    WHERE id = %(id)s AND triage_status IN ('matched', 'unrouted')
                    """,
                    {
                        "opp": found.opportunity_id,
                        "st": status,
                        "how": found.method,
                        "id": row["id"],
                    },
                )
                summary.rerouted += 1
    summary.contacts_learned = learn_contact_emails(me=index.self_addresses)
    return summary


def learn_contact_emails(
    email_ids: list[int] | None = None, me: frozenset[str] = frozenset()
) -> int:
    """Give a contact with no email the address their mail comes from. A
    message on an opportunity whose sender's display name is a contact of
    that opportunity, by full name, teaches that contact the sender's address.
    Then the next sync matches them by address, the strongest rung.

    Only fills an empty email, never replaces one. Skips shared senders: an
    ATS sends as "Sam Ortiz" <no-reply@…>, and that address is not Sam's.
    Contacts are otherwise written only from the UI; this is the one field
    the sync may fill, and only from a name match on the same opportunity,
    which is evidence the rules did not produce. `email_ids` narrows it to
    some messages (an assign); None looks at every attached message."""
    rows = query(
        """
        SELECT c.id AS contact_id, c.name, e.from_addr, e.from_name
        FROM emails e
        JOIN opportunity_contacts oc ON oc.opportunity_id = e.opportunity_id
        JOIN contacts c ON c.id = oc.contact_id
        WHERE e.triage_status IN ('matched', 'assigned')
          AND e.from_addr LIKE '%%@%%' AND e.from_name IS NOT NULL
          AND c.email IS NULL
          AND (%(ids)s::int[] IS NULL OR e.id = ANY(%(ids)s::int[]))
        ORDER BY c.id, e.occurred_at DESC NULLS LAST
        """,
        {"ids": email_ids},
    )
    learned: set[int] = set()
    for r in rows:  # newest first per contact, so the address in use now wins
        if r["contact_id"] in learned:
            continue
        address = r["from_addr"].lower()
        key = mail_rules.person_name(r["from_name"])
        if (
            not key
            or key != mail_rules.person_name(r["name"])
            or address in me
            or mail_rules.is_shared_sender(mail_rules.domain_of(address))
        ):
            continue
        if execute(
            "UPDATE contacts SET email = %(a)s WHERE id = %(id)s AND email IS NULL RETURNING id",
            {"a": address, "id": r["contact_id"]},
        ):
            learned.add(r["contact_id"])
    return len(learned)


def _stored_rule_owned(me: frozenset[str]) -> dict[str, tuple[Message, dict]]:
    rows = query(
        """
        SELECT id, external_id, thread_id, from_addr, from_name, to_addrs, subject,
               is_bulk, labels, opportunity_id, match_method
        FROM emails
        WHERE source = %(s)s AND triage_status = ANY(%(owned)s)
        """,
        {"s": SOURCE, "owned": [s.value for s in RULE_OWNED]},
    )
    out = {}
    for r in rows:
        from_addr = (r["from_addr"] or "").lower()
        everyone = [from_addr, *r["to_addrs"]]
        out[r["external_id"]] = (
            Message(
                id=r["external_id"],
                thread_id=r["thread_id"] or r["external_id"],
                from_addr=from_addr,
                from_name=r["from_name"] or "",
                counterparts=tuple(dict.fromkeys(a for a in everyone if a and a not in me)),
                subject=r["subject"] or "",
                sent_by_me=from_addr in me,
                bulk=r["is_bulk"],
                labels=tuple(r["labels"]),
            ),
            r,
        )
    return out


def _human_anchors(thread_ids: set[str]) -> dict[str, set[int]]:
    """thread id → the opportunities a PERSON placed messages of it on."""
    if not thread_ids:
        return {}
    rows = query(
        """
        SELECT thread_id, opportunity_id FROM emails
        WHERE source = %(s)s AND triage_status = 'assigned' AND thread_id = ANY(%(t)s)
        """,
        {"s": SOURCE, "t": sorted(thread_ids)},
    )
    out: dict[str, set[int]] = {}
    for r in rows:
        out.setdefault(r["thread_id"], set()).add(r["opportunity_id"])
    return out


def _route(
    messages: list[Message], first: dict[str, Match], anchors: dict[str, set[int]]
) -> dict[str, Match]:
    """The person's placement of a thread beats the rules; then the thread pass."""
    routed = dict(first)
    for m in messages:
        placed = anchors.get(m.thread_id, set())
        if len(placed) == 1:
            routed[m.id] = Match(next(iter(placed)), MatchMethod.THREAD.value)
    return mail_rules.thread_pass(messages, routed)


def is_draft(raw: dict) -> bool:
    """An unsent Gmail draft. Not stored, not even as a tombstone: a row is
    never read again, and nothing is lost by reading the draft's headers
    again while it waits. The queries already leave drafts out; threads.get
    does not, so this is the check that holds."""
    return "DRAFT" in raw.get("labelIds", [])


def _status_for(
    m: Message, found: Match, rules: set[str], thread_only: bool, ignored: set[str]
) -> TriageStatus:
    if m.from_addr in ignored:
        return TriageStatus.PERSONAL
    if found.opportunity_id is not None:
        return TriageStatus.MATCHED
    if thread_only:
        return TriageStatus.FILTERED  # never passed D2, so nothing to triage
    if m.bulk and "label" not in rules and not mail_rules.is_ats(mail_rules.domain_of(m.from_addr)):
        return TriageStatus.FILTERED  # marketing that names a company: I2
    return TriageStatus.UNROUTED


def _headers(raw: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in raw.get("payload", {}).get("headers", []):
        out.setdefault(h["name"].lower(), h["value"])
    return out


def _occurred_at(raw: dict) -> datetime | None:
    millis = raw.get("internalDate")
    return datetime.fromtimestamp(int(millis) / 1000, UTC) if millis else None


def _insert_thin(conn, raw: dict, m: Message, found: Match, status: TriageStatus) -> None:
    h = _headers(raw)
    to_addrs = [
        a.lower() for _, a in getaddresses([h.get("to", ""), h.get("cc", "")]) if a and "@" in a
    ]
    conn.execute(
        """
        INSERT INTO emails (
            opportunity_id, from_addr, from_name, to_addrs, subject, snippet, occurred_at,
            source, external_id, thread_id, message_id_header, references_header,
            labels, is_bulk, triage_status, match_method, triaged_at
        )
        VALUES (
            %(opp)s, %(from)s, %(name)s, %(to)s, %(subject)s, %(snippet)s, %(at)s,
            %(source)s, %(id)s, %(thread)s, %(msgid)s, %(refs)s,
            %(labels)s, %(bulk)s, %(status)s, %(how)s, now()
        )
        ON CONFLICT (source, external_id) WHERE external_id IS NOT NULL DO NOTHING
        """,
        {
            "opp": found.opportunity_id,
            "from": m.from_addr or None,
            "name": m.from_name or None,
            "to": to_addrs,
            "subject": m.subject or None,
            "snippet": html.unescape(raw.get("snippet", "")) or None,
            "at": _occurred_at(raw),
            "source": Source.GMAIL.value,
            "id": m.id,
            "thread": m.thread_id,
            "msgid": h.get("message-id"),
            "refs": h.get("references"),
            "labels": list(m.labels),
            "bulk": m.bulk,
            "status": status.value,
            "how": found.method,
        },
    )


def _insert_tombstone(conn, external_id: str, status: TriageStatus) -> None:
    conn.execute(
        """
        INSERT INTO emails (source, external_id, triage_status, triaged_at)
        VALUES (%(source)s, %(id)s, %(status)s, now())
        ON CONFLICT (source, external_id) WHERE external_id IS NOT NULL DO NOTHING
        """,
        {"source": Source.GMAIL.value, "id": external_id, "status": status.value},
    )


# ── the body, after a match ───────────────────────────────────────────────────


def fetch_body(email_id: int, gmail) -> bool:
    """Read and store one attached message's body. False when nothing was owed
    (detached, tombstoned or already read since the task was derived)."""
    row = query_one(
        f"SELECT external_id FROM emails e WHERE e.id = %(id)s AND {BODY_OWED}", {"id": email_id}
    )
    if row is None:
        return False
    try:
        raw = gmail.full(row["external_id"])
        body = body_text(raw.get("payload", {}))
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        body = None  # deleted in Gmail since the sync: nothing to read, ever
    # Re-checked in the WHERE: a person may have marked it personal meanwhile,
    # and a tombstone must not get its body back.
    execute(
        f"""
        UPDATE emails e SET body = %(body)s, body_fetched_at = now()
        WHERE e.id = %(id)s AND {BODY_OWED}
        """,
        {"body": body, "id": email_id},
    )
    return True


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _parts(payload: dict):
    yield payload
    for part in payload.get("parts", []) or []:
        yield from _parts(part)


_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"<(br|/p|/div|/tr|/li|/h\d)\b[^>]*>", re.IGNORECASE)
_HIDDEN = re.compile(r"<(script|style|head)\b.*?</\1>", re.IGNORECASE | re.DOTALL)


def body_text(payload: dict) -> str | None:
    """The readable text of a `format=full` payload: its text/plain parts, or
    its HTML reduced to text when there is no plain part. Attachments are
    skipped. Cut at MAX_BODY_CHARS."""
    plain, rich = [], []
    for part in _parts(payload):
        if part.get("filename") or not (data := part.get("body", {}).get("data")):
            continue
        mime = part.get("mimeType", "")
        if mime == "text/plain":
            plain.append(_decode(data))
        elif mime == "text/html":
            rich.append(_decode(data))
    if plain:
        text = "\n\n".join(plain)
    elif rich:
        markup = _BLOCK.sub("\n", _HIDDEN.sub("", "\n\n".join(rich)))
        text = html.unescape(_TAG.sub("", markup))
    else:
        return None
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", text.replace("\r\n", "\n"))).strip()
    return text[:MAX_BODY_CHARS] or None


# ── status, for the triage page and the agent ─────────────────────────────────

#: Mail is stale when the last SUCCESSFUL sync is older than this many sync
#: intervals. One missed sync is a slow backfill or a retry; three is a dead
#: worker, an expired token or a laptop that slept. One definition, read by
#: the Mail page, `review_pipeline` and the sweep (026 S3, closes I3d-1).
STALE_AFTER_INTERVALS = 3


def status(settings: Settings | None = None) -> GmailSyncStatus:
    """The `sync_state` row, plus whether the mail in the database can be
    trusted to be current. Never synced counts as stale: no mail is not
    the same as no news."""
    settings = settings or get_settings()
    row = (
        query_one(
            """
            SELECT *, last_success_at < now() - make_interval(secs => %(after)s) AS overdue
            FROM sync_state WHERE source = %(s)s
            """,
            {"s": SOURCE, "after": STALE_AFTER_INTERVALS * settings.gmail_sync_interval_seconds},
        )
        or {}
    )
    unrouted = query_one("SELECT count(*) AS n FROM emails WHERE triage_status = 'unrouted'")
    return GmailSyncStatus(
        connected=is_connected(settings),
        stale=row.get("last_success_at") is None or bool(row["overdue"]),
        last_started_at=row.get("last_started_at"),
        last_success_at=row.get("last_success_at"),
        last_error=row.get("last_error"),
        last_summary=row.get("last_summary") or {},
        unrouted=int(unrouted["n"]) if unrouted else 0,
    )


def request_sync(settings: Settings | None = None) -> GmailSyncStatus:
    """Make a sync owed now: the worker derives it on its next pass. Not run
    in the request, which would hold an HTTP call open for a backfill."""
    execute(
        """
        INSERT INTO sync_state (source) VALUES (%(s)s)
        ON CONFLICT (source) DO UPDATE SET last_started_at = NULL
        """,
        {"s": SOURCE},
    )
    return status(settings)
