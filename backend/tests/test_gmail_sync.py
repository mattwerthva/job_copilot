"""Gmail sync and triage (ingest I3): thin records, routing, the human side.

No network: Gmail is `FakeGmail`, which answers the five calls the sync makes
from fixtures. The fictional cast only (`CLAUDE.md`).
"""

import base64
from collections.abc import Iterator
from datetime import datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db
from app.enums import Status, TaskKind, TriageStatus
from app.main import app
from app.models import ContactCreate, OpportunityCreate
from app.services import emails, gmail_sync, mail_rules, tasks
from app.services import opportunities as opp_svc

client = TestClient(app)
ME = "owner@example.com"


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    yield
    db.execute(
        "TRUNCATE tasks, emails, notes, status_changes, contacts, opportunities, companies, "
        "ignored_senders RESTART IDENTITY CASCADE"
    )
    db.execute("DELETE FROM sync_state")


# ── builders ─────────────────────────────────────────────────────────────────


def _opportunity(company: str, *, url: str | None = None, status: Status = Status.APPLIED) -> int:
    opp = opp_svc.create_opportunity(OpportunityCreate(company_name=company, status=status))
    if url:
        db.execute("UPDATE companies SET url = %s WHERE id = %s", (url, opp.company_id))
    return opp.id


def _raw(
    mid: str,
    *,
    sender: str,
    to: str = ME,
    cc: str = "",
    subject: str = "",
    thread: str | None = None,
    bulk: bool = False,
    snippet: str = "",
) -> dict:
    headers = [
        {"name": "From", "value": sender},
        {"name": "To", "value": to},
        {"name": "Subject", "value": subject},
        {"name": "Message-ID", "value": f"<{mid}@mail.example>"},
        {"name": "References", "value": "<earlier@mail.example>"},
    ]
    if cc:
        headers.append({"name": "Cc", "value": cc})
    if bulk:
        headers.append({"name": "List-Unsubscribe", "value": "<mailto:u@x.example>"})
    return {
        "id": mid,
        "threadId": thread or mid,
        "internalDate": "1792000000000",
        "labelIds": ["INBOX"],
        "snippet": snippet or f"preview of {mid}",
        "payload": {"headers": headers},
    }


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


class FakeGmail:
    """`by_query`: a substring of a Gmail query → the message ids it returns."""

    def __init__(self, by_query: dict[str, list[str]], raws: dict[str, dict]):
        self.by_query, self.raws = by_query, raws
        self.metadata_reads: list[str] = []
        self.thread_reads: list[str] = []
        self.full_reads: list[str] = []
        self.bodies: dict[str, dict] = {}

    def profile(self) -> dict:
        return {"emailAddress": ME}

    def message_ids(self, q: str):
        hits = dict.fromkeys(m for key, ids in self.by_query.items() if key in q for m in ids)
        return [(m, self.raws[m]["threadId"]) for m in hits]

    def metadata(self, mid: str) -> dict:
        self.metadata_reads.append(mid)
        return self.raws[mid]

    def thread(self, thread_id: str) -> list[dict]:
        self.thread_reads.append(thread_id)
        return [r for r in self.raws.values() if r["threadId"] == thread_id]

    def full(self, mid: str) -> dict:
        self.full_reads.append(mid)
        return self.bodies[mid]


def _rows() -> dict[str, dict]:
    return {r["external_id"]: r for r in db.query("SELECT * FROM emails WHERE source = 'gmail'")}


@pytest.fixture
def acme() -> int:
    opp = _opportunity("Acme", url="https://www.acme.example")
    opp_svc.create_contact(opp, ContactCreate(name="Sam Ortiz", email="sam.ortiz@acme.example"))
    return opp


# ── one sync ─────────────────────────────────────────────────────────────────


def test_a_sync_stores_thin_rows_and_never_reads_a_body(acme: int) -> None:
    gmail = FakeGmail(
        {
            "from:sam.ortiz@acme.example": ["a"],
            "from:greenhouse.io": ["b"],
            'subject:"Acme"': ["c"],
        },
        {
            "a": _raw(
                "a",
                sender="Sam Ortiz <sam.ortiz@acme.example>",
                cc="Riley Chen <riley@acme.example>",
                subject="Next steps",
            ),
            "b": _raw("b", sender="no-reply@greenhouse.io", subject="We received your application"),
            "c": _raw("c", sender="news@digest.example", subject="Acme raises a round", bulk=True),
        },
    )
    summary = gmail_sync.sync(gmail)

    rows = _rows()
    a, b, c = rows["a"], rows["b"], rows["c"]
    assert (a["triage_status"], a["opportunity_id"], a["match_method"]) == (
        "matched",
        acme,
        "address",
    )
    assert a["body"] is None and a["body_fetched_at"] is None
    assert gmail.full_reads == [], "the sync never reads a body"
    assert a["snippet"] == "preview of a" and a["from_name"] == "Sam Ortiz"
    assert a["to_addrs"] == [ME, "riley@acme.example"]
    assert a["message_id_header"] == "<a@mail.example>"
    assert a["references_header"] == "<earlier@mail.example>"

    assert (b["triage_status"], b["opportunity_id"]) == ("unrouted", None), "an ATS receipt waits"
    assert c["triage_status"] == "filtered", "bulk mail that only names a company"
    assert c["subject"] is None and c["from_addr"] is None, "a tombstone keeps nothing"

    assert (summary.admitted, summary.new, summary.matched) == (3, 3, 1)
    assert (summary.unrouted, summary.filtered) == (1, 1)
    state = db.query_one("SELECT * FROM sync_state WHERE source = 'gmail'")
    assert state and state["last_success_at"] and state["last_summary"]["matched"] == 1


def test_a_second_sync_reads_no_header_twice(acme: int) -> None:
    gmail = FakeGmail(
        {"from:sam.ortiz@acme.example": ["a"], 'subject:"Acme"': ["c"]},
        {
            "a": _raw("a", sender="sam.ortiz@acme.example", subject="Hi"),
            "c": _raw("c", sender="news@digest.example", subject="Acme news", bulk=True),
        },
    )
    gmail_sync.sync(gmail)
    reads = len(gmail.metadata_reads)
    again = gmail_sync.sync(gmail)
    assert len(gmail.metadata_reads) == reads, "tombstones included"
    assert (again.admitted, again.new) == (2, 0)


def test_job_boards_are_not_an_admission_rule(acme: int) -> None:
    index = mail_rules.load_index([ME])
    qs = " ".join(
        q for _, q in mail_rules.queries(index, datetime(2026, 8, 16), mail_rules.SYNC_RULES)
    )
    assert "linkedin.com" not in qs and "greenhouse.io" in qs


def test_a_matched_thread_brings_in_its_job_board_side() -> None:
    globex = _opportunity("Globex")
    gmail = FakeGmail(
        {'subject:"Globex"': ["reply"]},
        {
            "inmail": _raw(
                "inmail",
                sender="Dana Whitfield <inmail-hit-reply@linkedin.com>",
                subject="Dana sent you a message",
                thread="t1",
                bulk=True,
            ),
            "reply": _raw(
                "reply",
                sender=ME,
                to="dana.whitfield@gmail.com",
                subject="Re: Backend role at Globex",
                thread="t1",
            ),
        },
    )
    summary = gmail_sync.sync(gmail)
    rows = _rows()
    assert rows["reply"]["match_method"] == "company_name"
    assert (rows["inmail"]["opportunity_id"], rows["inmail"]["match_method"]) == (globex, "thread")
    assert gmail.thread_reads == ["t1"] and summary.via_thread == 1


def test_a_gmail_draft_is_never_stored(acme: int) -> None:
    """027 S2: a draft has no `SENT` label, so stored it reads as inbound,
    the employer replying. Admitted directly or brought in by its thread."""
    draft = _raw("draft", sender=ME, to="sam.ortiz@acme.example", subject="Re: Hi", thread="t1")
    draft["labelIds"] = ["DRAFT"]
    gmail = FakeGmail(
        {"to:sam.ortiz@acme.example": ["draft"], "from:sam.ortiz@acme.example": ["a"]},
        {
            "a": _raw("a", sender="sam.ortiz@acme.example", subject="Hi", thread="t1"),
            "draft": draft,
        },
    )
    summary = gmail_sync.sync(gmail)
    assert set(_rows()) == {"a"}
    assert gmail.thread_reads == ["t1"], "the thread was read, and its draft dropped"
    assert (summary.new, summary.via_thread) == (1, 0)


def test_the_queries_leave_drafts_out(acme: int) -> None:
    index = mail_rules.load_index([ME])
    qs = mail_rules.queries(index, datetime(2026, 8, 16), mail_rules.SYNC_RULES)
    assert qs and all(" -in:drafts " in q for _, q in qs)


def test_an_unmatched_thread_message_is_filtered_not_triaged() -> None:
    _opportunity("Globex")
    _opportunity("Globex")  # two open roles: the reply is ambiguous, so no thread match
    gmail = FakeGmail(
        {'subject:"Globex"': ["reply"]},
        {
            "reply": _raw("reply", sender=ME, to="x@y.example", subject="Globex", thread="t1"),
        },
    )
    gmail_sync.sync(gmail)
    assert gmail.thread_reads == [], "only a MATCHED thread is read whole"
    assert _rows()["reply"]["triage_status"] == "unrouted"


def test_an_unrouted_row_is_routed_once_the_tracker_knows_its_sender() -> None:
    initech = _opportunity("Initech")
    gmail = FakeGmail({}, {"b": _raw("b", sender="jordan@hire.example", subject="Quick chat?")})
    gmail_sync.sync(gmail)
    assert "b" not in _rows(), "not admitted yet: no rule knows the sender"

    gmail.by_query = {"label:job-search": ["b"]}
    gmail_sync.sync(gmail)
    assert _rows()["b"]["triage_status"] == "unrouted", "labelled by hand, still unknown"

    opp_svc.create_contact(initech, ContactCreate(name="Jordan Ellis", email="jordan@hire.example"))
    summary = gmail_sync.sync(gmail)
    row = _rows()["b"]
    assert (row["triage_status"], row["opportunity_id"], row["match_method"]) == (
        "matched",
        initech,
        "address",
    )
    assert summary.rerouted == 1


# ── the person's decision wins ───────────────────────────────────────────────


def _two_message_thread(acme: int) -> FakeGmail:
    return FakeGmail(
        {"from:sam.ortiz@acme.example": ["a"], "from:greenhouse.io": ["b"]},
        {
            "a": _raw("a", sender="sam.ortiz@acme.example", subject="Intro", thread="t1"),
            "b": _raw("b", sender="no-reply@greenhouse.io", subject="Scheduling", thread="t2"),
        },
    )


def test_assigning_moves_the_thread_but_not_what_a_person_placed(acme: int) -> None:
    northwind = _opportunity("Northwind")
    gmail = FakeGmail(
        {"from:greenhouse.io": ["b1", "b2", "b3"]},
        {
            m: _raw(m, sender="no-reply@greenhouse.io", subject="Update", thread="t")
            for m in ("b1", "b2", "b3")
        },
    )
    gmail_sync.sync(gmail)
    ids = {k: r["id"] for k, r in _rows().items()}

    emails.assign_email(ids["b3"], acme)
    email, moved = emails.assign_email(ids["b1"], northwind)
    rows = _rows()
    assert email.triage_status == TriageStatus.ASSIGNED and moved == 1
    assert (rows["b2"]["opportunity_id"], rows["b2"]["match_method"]) == (northwind, "thread")
    assert rows["b3"]["opportunity_id"] == acme, "placed by a person, so it stays"


def test_the_rules_never_move_an_assigned_row_and_follow_a_placed_thread(acme: int) -> None:
    globex = _opportunity("Globex")
    gmail = FakeGmail(
        {"from:sam.ortiz@acme.example": ["a"], "from:greenhouse.io": ["b"]},
        {
            "a": _raw("a", sender="sam.ortiz@acme.example", subject="Intro", thread="t1"),
            "b": _raw("b", sender="no-reply@greenhouse.io", subject="Scheduling", thread="t1"),
        },
    )
    gmail_sync.sync(gmail)
    rows = _rows()
    assert rows["a"]["opportunity_id"] == acme and rows["b"]["match_method"] == "thread"

    # Sam is actually recruiting for Globex: the person places b, the thread follows.
    emails.assign_email(rows["b"]["id"], globex)
    gmail_sync.sync(gmail)
    rows = _rows()
    assert (rows["b"]["triage_status"], rows["b"]["opportunity_id"]) == ("assigned", globex)
    assert (rows["a"]["opportunity_id"], rows["a"]["match_method"]) == (globex, "thread"), (
        "the address rule says Acme; the person's placement of the thread wins"
    )


def test_personal_erases_the_row_and_the_sync_never_brings_it_back(acme: int) -> None:
    gmail = FakeGmail(
        {"from:greenhouse.io": ["b"]},
        {"b": _raw("b", sender="no-reply@greenhouse.io", subject="Your dentist appointment")},
    )
    gmail_sync.sync(gmail)
    erased = emails.mark_personal(_rows()["b"]["id"])
    assert erased and erased.triage_status == TriageStatus.PERSONAL
    row = _rows()["b"]
    assert all(
        row[k] is None for k in ("subject", "snippet", "from_addr", "thread_id", "occurred_at")
    )
    assert row["to_addrs"] == [] and row["external_id"] == "b"

    gmail_sync.sync(gmail)
    assert _rows()["b"]["triage_status"] == "personal" and gmail.metadata_reads == ["b"]
    with pytest.raises(emails.Tombstoned):
        emails.assign_email(row["id"], acme)


def test_ignoring_a_sender_tombstones_waiting_mail_and_future_mail(acme: int) -> None:
    gmail = FakeGmail(
        {"from:greenhouse.io": ["b1"]},
        {
            "b1": _raw("b1", sender="talent@lever.co", subject="Roles you may like"),
            "b2": _raw("b2", sender="talent@lever.co", subject="More roles"),
        },
    )
    gmail_sync.sync(gmail)
    assert emails.ignore_sender("Talent@Lever.co ") == 1
    assert _rows()["b1"]["triage_status"] == "personal"

    gmail.by_query = {"from:greenhouse.io": ["b1", "b2"]}
    summary = gmail_sync.sync(gmail)
    assert _rows()["b2"]["triage_status"] == "personal" and summary.personal == 1


def test_the_index_learns_only_from_mail_a_person_placed(acme: int) -> None:
    globex = _opportunity("Globex")
    gmail = FakeGmail(
        {"from:greenhouse.io": ["b", "c"], 'subject:"Acme"': ["d"]},
        {
            "b": _raw("b", sender="no-reply@greenhouse.io", subject="Following up"),
            "c": _raw("c", sender="riley@contractors.example", subject="Following up"),
            "d": _raw("d", sender="alex.moreau@agency.example", subject="An Acme role"),
        },
    )
    gmail_sync.sync(gmail)
    rows = _rows()
    assert (rows["d"]["triage_status"], rows["d"]["match_method"]) == ("matched", "company_name")
    emails.assign_email(rows["b"]["id"], acme)
    emails.assign_email(rows["c"]["id"], globex)

    index = mail_rules.load_index([ME])
    assert index.address_opps["riley@contractors.example"] == {globex}, "a person placed it"
    assert "alex.moreau@agency.example" not in index.address_opps, "a rule placed it"
    assert "no-reply@greenhouse.io" not in index.address_opps, "a shared sender is never a person"


# ── the body, after a match ──────────────────────────────────────────────────


def _derive_bodies() -> int:
    return tasks.derive(
        TaskKind.FETCH_EMAIL_BODY,
        gmail_sync.BODY_OWED,
        {},
        max_attempts=3,
        subject=tasks.EMAIL,
    )


def test_a_body_is_owed_only_once_a_message_is_attached(acme: int) -> None:
    gmail = _two_message_thread(acme)
    gmail_sync.sync(gmail)
    rows = _rows()
    assert _derive_bodies() == 1 and _derive_bodies() == 0, "matched a; not unrouted b"
    (task,) = db.query("SELECT * FROM tasks WHERE kind = 'fetch_email_body'")
    assert task["email_id"] == rows["a"]["id"] and task["note_id"] is None

    emails.assign_email(rows["b"]["id"], acme)
    assert _derive_bodies() == 1, "a person attached b"


def test_fetching_a_body_stores_its_text(acme: int) -> None:
    gmail = _two_message_thread(acme)
    gmail_sync.sync(gmail)
    a = _rows()["a"]
    gmail.bodies["a"] = {
        "payload": {
            "mimeType": "multipart/mixed",
            "parts": [
                {"mimeType": "text/plain", "body": {"data": _b64("Hi,\r\nAre you free Tuesday?")}},
                {"mimeType": "text/html", "body": {"data": _b64("<p>ignored</p>")}},
                {"mimeType": "text/plain", "filename": "cv.txt", "body": {"data": _b64("x")}},
            ],
        }
    }
    assert gmail_sync.fetch_body(a["id"], gmail)
    row = _rows()["a"]
    assert row["body"] == "Hi,\nAre you free Tuesday?" and row["body_fetched_at"] is not None
    assert not gmail_sync.fetch_body(a["id"], gmail), "nothing owed twice"


@pytest.mark.usefixtures("acme")
def test_a_tombstone_never_gets_a_body() -> None:
    gmail = FakeGmail(
        {"from:greenhouse.io": ["b"]}, {"b": _raw("b", sender="no-reply@greenhouse.io")}
    )
    gmail_sync.sync(gmail)
    row = _rows()["b"]
    emails.mark_personal(row["id"])
    assert not gmail_sync.fetch_body(row["id"], gmail) and gmail.full_reads == []


def test_html_only_mail_is_reduced_to_text() -> None:
    payload = {
        "mimeType": "text/html",
        "body": {
            "data": _b64(
                "<html><head><style>p{}</style></head><body><p>Dear owner,</p>"
                "<p>Offer &amp; next steps<br>attached</p></body></html>"
            )
        },
    }
    assert gmail_sync.body_text(payload) == "Dear owner,\nOffer & next steps\nattached"


# ── the queue: a task about an email, a task about nothing ───────────────────


def test_a_subjectless_kind_has_one_live_task() -> None:
    assert tasks.enqueue(TaskKind.SYNC_GMAIL) is not None
    assert tasks.enqueue(TaskKind.SYNC_GMAIL) is None, "NULLS NOT DISTINCT"


def _derive_sync() -> int:
    return tasks.derive(
        TaskKind.SYNC_GMAIL,
        gmail_sync.SYNC_OWED,
        {"interval": 900},
        max_attempts=3,
        subject=tasks.NONE,
    )


def test_a_sync_is_owed_by_the_interval_or_on_request(acme: int) -> None:
    assert _derive_sync() == 1 and _derive_sync() == 0, "one live at a time"
    db.execute("DELETE FROM tasks")
    gmail_sync.sync(FakeGmail({}, {}))
    assert _derive_sync() == 0, "started just now"
    gmail_sync.request_sync()
    assert _derive_sync() == 1


def test_a_failed_sync_records_why() -> None:
    _opportunity("Acme")

    class Broken(FakeGmail):
        def message_ids(self, q: str):
            raise RuntimeError("quota")

    with pytest.raises(RuntimeError):
        gmail_sync.sync(Broken({}, {}))
    assert gmail_sync.status().last_error == "RuntimeError: quota"

    # The retry clears it as it starts, so "running again" never reads as "failed".
    seen: list[str | None] = []

    class Watching(FakeGmail):
        def message_ids(self, q: str):
            seen.append(gmail_sync.status().last_error)
            return []

    gmail_sync.sync(Watching({}, {}))
    assert seen and seen[0] is None
    assert gmail_sync.status().last_error is None


def test_mail_is_stale_past_three_sync_intervals() -> None:
    """One definition of stale, read by the Mail page and the agent (026 S3).
    Measured from the last SUCCESS: a sync that keeps starting and failing
    stores nothing, so its mail is as old as the last one that worked."""
    from app.config import Settings

    settings = Settings(gmail_sync_interval_seconds=600)  # stale after 30 min

    def synced(minutes_ago: int) -> bool:
        db.execute(
            """
            INSERT INTO sync_state (source, last_started_at, last_success_at)
            VALUES ('gmail', now(), now() - make_interval(mins => %(m)s))
            ON CONFLICT (source) DO UPDATE
              SET last_started_at = now(), last_success_at = excluded.last_success_at
            """,
            {"m": minutes_ago},
        )
        return gmail_sync.status(settings).stale

    db.execute("DELETE FROM sync_state")
    assert gmail_sync.status(settings).stale  # never synced is not "no news"
    assert not synced(29)
    assert synced(31)
    # The interval is the setting's, not a constant.
    assert not gmail_sync.status(Settings(gmail_sync_interval_seconds=900)).stale


def test_attached_and_has_an_opportunity_are_one_fact() -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO emails (source, external_id, triage_status) "
            "VALUES ('gmail', 'z', 'matched')"
        )


# ── the routes ───────────────────────────────────────────────────────────────


def test_the_triage_routes(acme: int) -> None:
    gmail = _two_message_thread(acme)
    gmail_sync.sync(gmail)
    rows = _rows()

    listed = client.get("/api/emails/triage").json()
    assert [e["external_id"] for e in listed] == ["b"]
    assert listed[0]["triage_status"] == "unrouted" and listed[0]["snippet"] == "preview of b"

    assert (
        client.post(
            f"/api/emails/{rows['b']['id']}/assign", json={"opportunity_id": 999}
        ).status_code
        == 404
    )
    done = client.post(f"/api/emails/{rows['b']['id']}/assign", json={"opportunity_id": acme})
    assert done.status_code == 200 and done.json()["email"]["match_method"] == "human"
    assert client.get("/api/emails/triage").json() == []

    gone = client.post(f"/api/emails/{rows['a']['id']}/personal").json()
    assert gone["triage_status"] == "personal" and gone["subject"] is None
    assert (
        client.post(
            f"/api/emails/{rows['a']['id']}/assign", json={"opportunity_id": acme}
        ).status_code
        == 409
    )

    assert client.post("/api/ignored-senders", json={"address": "nope"}).status_code == 422
    assert client.post("/api/ignored-senders", json={"address": "x@y.example"}).json() == {
        "address": "x@y.example",
        "tombstoned": 0,
    }

    status = client.get("/api/gmail/sync").json()
    assert status["last_summary"]["matched"] == 1 and status["unrouted"] == 0
    assert client.post("/api/gmail/sync").json()["last_started_at"] is None


def test_a_manual_email_is_a_persons_placement() -> None:
    opp = _opportunity("Contoso")
    made = client.post(f"/api/opportunities/{opp}/emails", json={"subject": "Hello"}).json()
    assert (made["triage_status"], made["match_method"]) == ("assigned", "human")
    detached = client.patch(f"/api/emails/{made['id']}", json={"opportunity_id": None}).json()
    assert (detached["triage_status"], detached["match_method"]) == ("unrouted", None)


def test_the_gmail_kinds_wait_for_a_sign_in(tmp_path) -> None:
    from app.config import Settings
    from app.worker import build_handlers

    signed_out = build_handlers(Settings(google_token_path=str(tmp_path / "none.json")))
    assert not signed_out[TaskKind.SYNC_GMAIL].enabled()
    assert not signed_out[TaskKind.FETCH_EMAIL_BODY].enabled()
    (tmp_path / "token.json").write_text("{}")
    signed_in = build_handlers(Settings(google_token_path=str(tmp_path / "token.json")))
    assert signed_in[TaskKind.SYNC_GMAIL].subject == tasks.NONE
    assert signed_in[TaskKind.FETCH_EMAIL_BODY].enabled()


# ── I3c: contact names, learned addresses, attach new ───────────────────────


def _contact_email(name: str) -> str | None:
    return db.query_one("SELECT email FROM contacts WHERE name = %s", (name,))["email"]


def test_a_contacts_name_routes_their_mail_and_teaches_their_address() -> None:
    globex = _opportunity("Globex")
    opp_svc.create_contact(globex, ContactCreate(name="Dana Whitfield"))
    gmail = FakeGmail(
        {'"dana whitfield"': ["d1"]},
        {"d1": _raw("d1", sender="Dana Whitfield <dana@recruiting.example>", subject="Hi")},
    )
    summary = gmail_sync.sync(gmail)
    row = _rows()["d1"]
    assert (row["opportunity_id"], row["match_method"]) == (globex, "contact_name")
    assert summary.contacts_learned == 1
    assert _contact_email("Dana Whitfield") == "dana@recruiting.example"

    gmail_sync.sync(gmail)
    assert _rows()["d1"]["match_method"] == "address", "the learned address outranks the name"


def test_an_ats_sending_as_a_person_teaches_nothing() -> None:
    globex = _opportunity("Globex")
    opp_svc.create_contact(globex, ContactCreate(name="Dana Whitfield"))
    gmail = FakeGmail(
        {'"dana whitfield"': ["d1"]},
        {"d1": _raw("d1", sender="Dana Whitfield <no-reply@greenhouse.io>", subject="Update")},
    )
    gmail_sync.sync(gmail)
    assert _rows()["d1"]["opportunity_id"] == globex
    assert _contact_email("Dana Whitfield") is None, "that address is the ATS's, not Dana's"


def test_a_learned_address_never_replaces_one() -> None:
    globex = _opportunity("Globex")
    opp_svc.create_contact(
        globex, ContactCreate(name="Dana Whitfield", email="dana@globex.example")
    )
    gmail = FakeGmail(
        {'"dana whitfield"': ["d1"]},
        {"d1": _raw("d1", sender="Dana Whitfield <dana.w@other.example>")},
    )
    assert gmail_sync.sync(gmail).contacts_learned == 0
    assert _contact_email("Dana Whitfield") == "dana@globex.example"


def _waiting(mid: str, sender: str, subject: str = "A role") -> FakeGmail:
    """One message the label admits and no rule routes: it waits in triage."""
    return FakeGmail({"label:": [mid]}, {mid: _raw(mid, sender=sender, subject=subject)})


def test_attach_new_creates_the_opportunity_and_learns_the_poc(acme: int) -> None:
    gmail_sync.sync(_waiting("r1", "Riley Chen <riley@staffing.example>", "Backend role, onsite"))
    email_id = _rows()["r1"]["id"]
    done = client.post(
        f"/api/emails/{email_id}/assign",
        json={"new_opportunity": {"status": "not_interested", "poc_name": "Riley Chen"}},
    )
    assert done.status_code == 200
    body = done.json()
    assert body["created_opportunity"] and body["contacts_learned"] == 1
    passed = body["email"]["opportunity_id"]
    assert passed != acme
    opp = client.get(f"/api/opportunities/{passed}").json()
    assert opp["status"] == "not_interested"
    assert opp["primary_contact"]["email"] == "riley@staffing.example"

    # Riley's next pitch about it is matched there, not left in triage.
    gmail_sync.sync(_waiting("r2", "Riley Chen <riley@staffing.example>", "Re: Backend role"))
    row = _rows()["r2"]
    assert (row["opportunity_id"], row["match_method"]) == (passed, "address")


def test_attach_new_refuses_before_creating_anything(acme: int) -> None:
    gmail_sync.sync(_waiting("p1", "someone@personal.example"))
    email_id = _rows()["p1"]["id"]
    client.post(f"/api/emails/{email_id}/personal")
    count = lambda: db.query_one("SELECT count(*) AS n FROM opportunities")["n"]  # noqa: E731
    before = count()
    refused = client.post(
        f"/api/emails/{email_id}/assign", json={"new_opportunity": {"poc_name": "X Y"}}
    )
    assert refused.status_code == 409 and count() == before
    both = client.post(
        f"/api/emails/{email_id}/assign",
        json={"opportunity_id": acme, "new_opportunity": {}},
    )
    assert both.status_code == 422
