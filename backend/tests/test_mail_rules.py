"""The mail rules (ingest I2): D2 as Gmail queries, D3's ladder, the dry run.

No network: Gmail is a fake object or an `httpx.MockTransport`. The fictional
cast only (`CLAUDE.md`).
"""

from collections.abc import Iterator
from datetime import datetime

import httpx
import psycopg
import pytest

from app import db, gmail_client, mail_dryrun
from app.config import Settings
from app.services import mail_rules
from app.services.mail_rules import Index, Match
from tests.conftest import TEST_DATABASE_URL

ME = "owner@example.com"
SINCE = datetime(2026, 8, 16)

OPPS = [
    {
        "id": 1,
        "status": "screening",
        "company": "Acme",
        "company_url": "https://www.acme.example",
        "job_title": "Staff Engineer",
    },
    {
        "id": 2,
        "status": "applied",
        "company": "Globex",
        "company_url": None,
        "job_title": "Backend",
    },
    {
        "id": 3,
        "status": "applied",
        "company": "Initech",
        "company_url": None,
        "job_title": "Platform",
    },
    {
        "id": 4,
        "status": "not_selected",
        "company": "Initech",
        "company_url": None,
        "job_title": "Data",
    },
    {"id": 5, "status": "applied", "company": "Northwind", "company_url": None, "job_title": "API"},
    {
        "id": 6,
        "status": "applied",
        "company": "Northwind",
        "company_url": None,
        "job_title": "Infra",
    },
    {
        "id": 7,
        "status": "applied",
        "company": "Helix Systems/Contoso",
        "company_url": None,
        "job_title": None,
    },
    {"id": 8, "status": "applied", "company": "IBX", "company_url": None, "job_title": None},
]
ATTENDEES = [
    (1, "sam.ortiz@acme.example"),
    (1, ME),
    (2, "dana.whitfield@gmail.com"),
    (5, "riley@talentagency.example"),
    (6, "riley@talentagency.example"),
]
CONTACTS = [(3, "Alex Moreau"), (1, "Sam Ortiz"), (2, "Jordan")]


@pytest.fixture
def index() -> Index:
    return mail_rules.build_index([ME], OPPS, ATTENDEES, CONTACTS)


def _raw(
    mid: str,
    *,
    sender: str,
    to: str = ME,
    subject: str = "",
    thread: str | None = None,
    bulk: bool = False,
) -> dict:
    extra = [{"name": "List-Unsubscribe", "value": "<mailto:u@x.example>"}] if bulk else []
    return {
        "id": mid,
        "threadId": thread or mid,
        "internalDate": "1792000000000",
        "labelIds": ["INBOX"],
        "payload": {
            "headers": [
                {"name": "From", "value": sender},
                {"name": "To", "value": to},
                {"name": "Subject", "value": subject},
                *extra,
            ]
        },
    }


def _match(index: Index, **kw) -> Match:
    return mail_rules.match(mail_rules.parse_message(_raw("m", **kw), index.self_addresses), index)


# ── the index ─────────────────────────────────────────────────────────────────


def test_the_index_drops_the_owner_consumer_domains_and_short_names(index: Index) -> None:
    assert ME not in index.address_opps
    assert "gmail.com" not in index.domain_opps
    assert index.domain_opps["acme.example"] == {1}, "from the company URL and an attendee"
    assert "talentagency.example" not in index.domain_opps, "an agency is not Northwind"
    assert index.address_opps["riley@talentagency.example"] == {5, 6}
    names = {c.name: c for c in index.companies}
    assert {"Helix Systems", "Contoso"} <= names.keys(), "an agency/client name is split"
    assert names["IBX"].case_sensitive and not names["Acme"].case_sensitive


def test_a_platform_domain_is_never_a_company_domain() -> None:
    opps = [
        {
            "id": 1,
            "status": "applied",
            "company": "Acme",
            "job_title": None,
            "company_url": "https://www.linkedin.com/company/acme",
        }
    ]
    index = mail_rules.build_index([ME], opps, [(1, "recruiter@hire.lever.co")])
    assert index.domain_opps == {}
    found = mail_rules.match(
        mail_rules.parse_message(
            _raw("m", sender="jobs-noreply@linkedin.com", subject="New jobs"), index.self_addresses
        ),
        index,
    )
    assert found.opportunity_id is None


CALENDLY = "notifications@calendly.com"


def test_a_scheduler_notice_assigned_to_one_role_teaches_nothing() -> None:
    """017_mail_direction_fix.md P5. One booking notice assigned by hand made the
    scheduler's address a key for that role: the next sync admitted (it became
    a `from:` query term) and routed every booking since the backfill began."""
    index = mail_rules.build_index([ME], OPPS, [*ATTENDEES, (2, CALENDLY)], CONTACTS)

    assert CALENDLY not in index.address_opps
    assert "calendly.com" not in index.domain_opps
    assert not any(CALENDLY in q for _, q in mail_rules.queries(index, SINCE))
    # The next booking, for someone else entirely, is not Globex's.
    other = _match(index, sender=f"Calendly <{CALENDLY}>", subject="New Event: Dentist - 9:00am")
    assert other.opportunity_id is None


def test_a_scheduler_notice_naming_a_company_routes_by_name() -> None:
    index = mail_rules.build_index([ME], OPPS, ATTENDEES, CONTACTS)
    found = _match(
        index,
        sender=f"Calendly <{CALENDLY}>",
        subject="New Event: Dana Whitfield - Globex - 02:30pm Thu - 30 minutes",
    )
    assert found == Match(2, "company_name")


def test_a_short_name_matches_only_as_written(index: Index) -> None:
    assert (
        _match(index, sender="x@myworkday.com", subject="IBX Application Received").opportunity_id
        == 8
    )
    assert _match(index, sender="x@news.example", subject="ibx weekly").opportunity_id is None


@pytest.mark.parametrize(
    ("domain", "company", "resembles"),
    [
        ("acme.example", "Acme", True),
        ("acme.example", "Acme Corp", True),  # the name starts with the label
        ("helixsystems.example", "Helix Systems", True),
        ("careers.northwind.example", "Northwind", True),
        ("talentagency.example", "Northwind", False),
        ("talentagency.example", "Talent Agency/Northwind", False),  # the agency half
        ("northwind.example", "Talent Agency/Northwind", True),  # the client half
        ("ibx.example", "IBX", True),
        ("ibxglobal.example", "IBX", False),  # short names must be equal
        ("acme.example", "", False),  # employer unknown
    ],
)
def test_a_domain_resembles_only_its_employer(domain: str, company: str, resembles: bool) -> None:
    assert mail_rules.domain_resembles(domain, company) is resembles


def test_an_agency_address_teaches_its_address_but_not_its_domain() -> None:
    """One staffing-agency recruiter on a meeting used to route every other
    recruiter at the agency, on unrelated roles, to that opportunity."""
    opps = [
        {
            "id": 1,
            "status": "interviewing",
            "company": "Talent Agency/Contoso",
            "company_url": None,
            "job_title": None,
        }
    ]
    index = mail_rules.build_index([ME], opps, [(1, "riley@staffingco.example")])
    assert index.domain_opps == {}
    assert _match(index, sender="riley@staffingco.example") == Match(1, "address")
    assert _match(index, sender="other.recruiter@staffingco.example").opportunity_id is None
    employer = mail_rules.build_index([ME], opps, [(1, "dana@contoso.example")])
    assert employer.domain_opps == {"contoso.example": {1}}


# ── D3: the ladder ────────────────────────────────────────────────────────────


def test_a_known_address_matches_first(index: Index) -> None:
    assert _match(index, sender="Sam Ortiz <sam.ortiz@acme.example>") == Match(1, "address")


def test_a_consumer_address_matches_only_exactly(index: Index) -> None:
    assert _match(index, sender="dana.whitfield@gmail.com") == Match(2, "address")
    found = _match(index, sender="someone.else@gmail.com", subject="hello")
    assert found == Match(None, None, "no_match"), "gmail.com is not Globex's domain"


def test_a_company_domain_matches_a_stranger_there(index: Index) -> None:
    assert _match(index, sender="Jordan Ellis <jordan@acme.example>") == Match(1, "domain")
    assert _match(index, sender="noreply@careers.acme.example") == Match(1, "domain")


def test_mail_i_sent_matches_on_its_recipient(index: Index) -> None:
    found = _match(
        index, sender=ME, to="Sam Ortiz <sam.ortiz@acme.example>", subject="Following up"
    )
    assert found == Match(1, "address")


def test_a_contacts_name_matches_their_mail_from_a_new_address(index: Index) -> None:
    found = _match(index, sender='"Alex Moreau" <alex.m@recruiting.example>', subject="Hi")
    assert found == Match(3, "contact_name")
    found = _match(index, sender="alex  MOREAU <a@x.example>")
    assert found == Match(3, "contact_name"), "case and spacing do not matter"


def test_a_first_name_alone_matches_no_one(index: Index) -> None:
    assert "jordan" not in index.contact_names
    assert _match(index, sender="Jordan <j@x.example>").opportunity_id is None


def test_the_owners_own_mail_is_not_matched_by_its_name(index: Index) -> None:
    index.contact_names["owner person"] = {1}
    found = _match(index, sender=f"Owner Person <{ME}>", to="x@nowhere.example")
    assert found.method != "contact_name"


def test_a_known_address_outranks_a_contact_name(index: Index) -> None:
    found = _match(index, sender="Alex Moreau <sam.ortiz@acme.example>")
    assert found == Match(1, "address")


def test_an_agency_working_two_roles_is_ambiguous(index: Index) -> None:
    found = _match(index, sender="riley@talentagency.example", subject="Next steps")
    assert found == Match(None, None, "ambiguous")


def test_company_name_in_the_subject_from_an_ats(index: Index) -> None:
    found = _match(
        index, sender="no-reply@greenhouse.io", subject="Thank you for applying to Globex"
    )
    assert found == Match(2, "company_name")


def test_company_name_prefers_the_one_open_role(index: Index) -> None:
    found = _match(index, sender="jobs@myworkday.com", subject="Your Initech application")
    assert found == Match(3, "company_name"), "the Data role is closed"
    found = _match(index, sender="jobs@myworkday.com", subject="Your Northwind application")
    assert found.why_unrouted == "ambiguous", "two open roles"


def test_a_name_matches_as_a_word_not_a_substring(index: Index) -> None:
    assert _match(index, sender="x@news.example", subject="Acmeville weekly").method is None


def test_the_thread_pass_routes_a_reply_from_an_unknown_sender(index: Index) -> None:
    raws = [
        _raw("a", sender="sam.ortiz@acme.example", thread="t1"),
        _raw("b", sender="scheduler@calendly.example", subject="Re: time", thread="t1"),
    ]
    messages = [mail_rules.parse_message(r, index.self_addresses) for r in raws]
    first = {m.id: mail_rules.match(m, index) for m in messages}
    assert first["b"].opportunity_id is None
    assert mail_rules.thread_pass(messages, first)["b"] == Match(1, "thread")


# ── D2: rules as Gmail queries ────────────────────────────────────────────────


def test_queries_cover_every_rule_and_stay_short(index: Index) -> None:
    qs = mail_rules.queries(index, SINCE)
    assert {rule for rule, _ in qs} == set(mail_dryrun.RULE_ORDER)
    assert all(q.startswith("after:2026/08/16 ") for _, q in qs)
    assert all(len(q) <= mail_rules.MAX_QUERY_CHARS for _, q in qs)
    names = " ".join(q for rule, q in qs if rule == "company_name")
    assert 'subject:"Helix Systems"' in names and 'subject:"IBX"' in names
    people = " ".join(q for rule, q in qs if rule == "contact_name")
    assert 'from:"alex moreau"' in people and "jordan" not in people


def test_a_long_rule_is_split_into_several_queries(index: Index) -> None:
    index.address_opps.update({f"person{i}@example{i}.example": {1} for i in range(200)})
    address_qs = [q for rule, q in mail_rules.queries(index, SINCE) if rule == "address"]
    assert len(address_qs) > 1


# ── the Gmail client ──────────────────────────────────────────────────────────


def test_the_client_pages_and_retries_a_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gmail_client.google_auth, "access_token", lambda *a, **k: "tok")
    monkeypatch.setattr(gmail_client.time, "sleep", lambda s: None)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params.get("pageToken", "first"))
        assert request.headers["Authorization"] == "Bearer tok"
        if len(calls) == 1:
            return httpx.Response(429)
        if "pageToken" not in request.url.params:
            return httpx.Response(
                200, json={"messages": [{"id": "a", "threadId": "t"}], "nextPageToken": "p2"}
            )
        return httpx.Response(200, json={"messages": [{"id": "b", "threadId": "t"}]})

    gmail = gmail_client.Gmail(
        Settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    assert list(gmail.message_ids("after:2026/08/16 from:acme.example")) == [("a", "t"), ("b", "t")]
    assert calls == ["first", "first", "p2"]


def test_metadata_asks_for_headers_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gmail_client.google_auth, "access_token", lambda *a, **k: "tok")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["params"] = request.url.params
        return httpx.Response(200, json={"id": "a"})

    gmail = gmail_client.Gmail(
        Settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    gmail.metadata("a")
    assert seen["params"]["format"] == "metadata"
    assert "Message-ID" in seen["params"].get_list("metadataHeaders")


# ── the dry run ───────────────────────────────────────────────────────────────


class FakeGmail:
    def __init__(self, by_query: dict[str, list[str]], raws: dict[str, dict]):
        self.by_query, self.raws, self.queries = by_query, raws, []

    def message_ids(self, q: str):
        self.queries.append(q)
        rule_hits = [mid for key, ids in self.by_query.items() if key in q for mid in ids]
        return [(mid, self.raws[mid]["threadId"]) for mid in rule_hits]

    def metadata(self, mid: str) -> dict:
        return self.raws[mid]


def test_the_dry_run_counts_by_rule_and_method(index: Index) -> None:
    raws = {
        "a": _raw("a", sender="sam.ortiz@acme.example", subject="Acme next steps"),
        "b": _raw("b", sender="no-reply@greenhouse.io", subject="Thank you for applying to Globex"),
        "c": _raw("c", sender="jobs-noreply@linkedin.com", subject="10 new jobs for you"),
    }
    gmail = FakeGmail(
        {
            "from:sam.ortiz@acme.example": ["a"],
            'subject:"Acme"': ["a"],
            "from:greenhouse.io": ["b"],
            "from:linkedin.com": ["c"],
        },
        raws,
    )
    report = mail_dryrun.run(gmail, index, SINCE, workers=2, log=lambda *_: None)
    assert report.admitted_by == {
        "a": {"address", "company_name"},
        "b": {"ats"},
        "c": {"job_board"},
    }
    assert {k: v.method for k, v in report.matches.items()} == {
        "a": "address",
        "b": "company_name",
        "c": None,
    }
    text = mail_dryrun.render(report, index, show=5)
    assert "NOTHING WAS STORED" in text and "10 new jobs for you" in text


def test_the_sent_dry_run_says_which_route_would_take_new_sent_mail(index: Index) -> None:
    raws = {
        "s1": _raw("s1", sender=ME, to="sam.ortiz@acme.example", subject="hi"),
        "s2": _raw("s2", sender=ME, to="jordan.ellis@globex.example", subject="following up"),
        "s3": _raw("s3", sender=ME, to="pal@gmail.com", subject="dinner"),
        "s4": _raw("s4", sender=ME, to="x@unrelated.example", subject="re", thread="t9"),
    }
    gmail = FakeGmail({"in:sent": list(raws)}, raws)
    report = mail_dryrun.run_sent(
        gmail,
        index,
        SINCE,
        stored={"s1": {"triage_status": "matched"}},
        thread_opps={"t9": {3}},
        workers=2,
    )
    assert report.total == 4
    assert report.stored == {"matched": 1}
    assert report.new == {
        "recipient_domain": 1,  # globex.example resembles Globex; no URL stored
        "none: consumer domains only": 1,
        "thread (stored)": 1,
    }
    assert "NOTHING WAS STORED" in mail_dryrun.render_sent(report, show=0)


# ── load_index, against the test database ─────────────────────────────────────


@pytest.fixture
def _test_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from app import db_migrate

    db_migrate.reset()
    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails RESTART IDENTITY CASCADE"
        )
    yield


@pytest.mark.usefixtures("_test_db")
def test_load_index_reads_attendees_and_company_urls() -> None:
    from tests.test_agent_tools import _note, _opportunity

    opp = _opportunity("Acme", status="screening")
    db.execute("UPDATE companies SET url = 'https://acme.example'")
    note = _note(opp, "Screen", 4, summary="Call with Sam.")
    db.execute(
        "UPDATE notes SET attendees = %s::jsonb WHERE id = %s",
        (
            '[{"name": "Sam Ortiz", "email": "Sam.Ortiz@acme.example"},'
            ' {"email": "owner@example.com"}]',
            note,
        ),
    )
    index = mail_rules.load_index([ME])
    assert index.address_opps == {"sam.ortiz@acme.example": {opp}}
    assert index.domain_opps == {"acme.example": {opp}}
    assert mail_rules.oldest_open_created() is not None


def test_a_quota_403_is_retried_and_a_real_403_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gmail_client.google_auth, "access_token", lambda *a, **k: "tok")
    monkeypatch.setattr(gmail_client.time, "sleep", lambda s: None)
    replies = [
        httpx.Response(403, json={"error": {"errors": [{"reason": "rateLimitExceeded"}]}}),
        httpx.Response(200, json={"id": "a"}),
        httpx.Response(403, json={"error": {"errors": [{"reason": "insufficientPermissions"}]}}),
    ]
    transport = httpx.MockTransport(lambda request: replies.pop(0))
    gmail = gmail_client.Gmail(Settings(), http_client=httpx.Client(transport=transport))
    assert gmail.metadata("a") == {"id": "a"}
    with pytest.raises(httpx.HTTPStatusError):
        gmail.metadata("b")


def test_bulk_mail_naming_a_company_is_not_from_it(index: Index) -> None:
    newsletter = _match(
        index, sender="dan@newsletter.example", subject="Globex ships a model", bulk=True
    )
    assert newsletter.opportunity_id is None
    ats = _match(
        index, sender="no-reply@greenhouse.io", subject="Your Globex application", bulk=True
    )
    assert ats == Match(2, "company_name"), "an ATS template names the employer, and only that"
    post = _match(index, sender="notifications@linkedin.com", subject="A Globex engineer posted")
    assert post.opportunity_id is None, "a job board's mail never routes by name"
