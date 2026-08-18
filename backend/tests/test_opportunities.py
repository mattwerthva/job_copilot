"""Tests for `app.services.opportunities` and `app.routers.opportunities`.  OWNER: WP1.1.

Runs against a dedicated database (`job_copilot_test`) — NEVER the shared
`job_copilot` dev database, which other agents are using concurrently. The
DATABASE_URL override + schema reset happen in the `_test_db` session fixture
below, before any service function touches the DB.
"""

import os

from tests.conftest import TEST_DATABASE_URL  # single source of truth

os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()
assert get_settings().database_url == TEST_DATABASE_URL, (
    "refusing to run WP1.1 tests against a non-test database"
)

from app import db_migrate  # noqa: E402
from app.db import get_conn  # noqa: E402
from app.enums import Status  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    ContactCreate,
    ContactUpdate,
    OpportunityCreate,
    OpportunityUpdate,
)
from app.services import opportunities as svc  # noqa: E402

client = TestClient(app)

_TABLES = (
    "sync_state",
    "status_changes",
    "emails",
    "notes",
    "opportunity_contacts",
    "contacts",
    "opportunities",
)


@pytest.fixture(scope="session", autouse=True)
def _test_db():
    db_migrate.reset()
    yield


@pytest.fixture(autouse=True)
def _clean_tables():
    """Truncate everything before each test so tests are order-independent."""
    with get_conn() as conn:
        conn.execute(f"TRUNCATE TABLE {', '.join(_TABLES)} RESTART IDENTITY CASCADE")
    yield


def _make_opportunity(**overrides) -> dict:
    payload = {"company": "Acme Corp"} | overrides
    return svc.create_opportunity(OpportunityCreate(**payload)).model_dump()


# ═══════════════════════════════════════════════════════════════════════════
# Service-level: opportunities
# ═══════════════════════════════════════════════════════════════════════════


def test_create_with_only_company_works():
    opp = svc.create_opportunity(OpportunityCreate(company="TBD — Rasha @ LinkedIn"))
    assert opp.company == "TBD — Rasha @ LinkedIn"
    assert opp.status == Status.BOOKMARK
    assert opp.job_title is None
    assert opp.id is not None

    history = svc.list_status_changes(opp.id)
    assert len(history) == 1
    assert history[0].from_status is None
    assert history[0].to_status == Status.BOOKMARK


def test_create_logs_initial_status_when_non_default():
    opp = svc.create_opportunity(OpportunityCreate(company="Helix", status=Status.APPLYING))
    history = svc.list_status_changes(opp.id)
    assert len(history) == 1
    assert history[0].from_status is None
    assert history[0].to_status == Status.APPLYING


def test_get_opportunity_returns_none_for_unknown_id():
    assert svc.get_opportunity(999_999) is None


def test_get_opportunity_round_trips():
    created = svc.create_opportunity(OpportunityCreate(company="Globex", job_title="Eng"))
    fetched = svc.get_opportunity(created.id)
    assert fetched is not None
    assert fetched.company == "Globex"
    assert fetched.job_title == "Eng"


def test_update_opportunity_partial_leaves_other_fields_alone():
    created = svc.create_opportunity(
        OpportunityCreate(company="Initech", job_title="Senior Eng", salary="$150k")
    )
    updated = svc.update_opportunity(created.id, OpportunityUpdate(salary="$180k"))
    assert updated is not None
    assert updated.salary == "$180k"
    assert updated.job_title == "Senior Eng"  # untouched
    assert updated.company == "Initech"


def test_update_opportunity_explicit_null_clears_field():
    created = svc.create_opportunity(OpportunityCreate(company="Umbrella", salary="$200k"))
    updated = svc.update_opportunity(created.id, OpportunityUpdate(salary=None))
    assert updated is not None
    assert updated.salary is None


def test_update_opportunity_absent_field_is_untouched_via_router_payload():
    """Mirrors test_contracts.test_patch_distinguishes_absent_from_explicit_null,
    but exercises the actual service with a payload built the way the router
    receives it (only the keys present in the JSON body are 'set')."""
    created = svc.create_opportunity(OpportunityCreate(company="Wayne Ent", salary="$200k"))
    payload = OpportunityUpdate.model_validate({"job_title": "Staff Eng"})
    updated = svc.update_opportunity(created.id, payload)
    assert updated is not None
    assert updated.job_title == "Staff Eng"
    assert updated.salary == "$200k"  # absent key -> untouched


def test_update_opportunity_status_change_logs_status_changes():
    created = svc.create_opportunity(OpportunityCreate(company="Soylent"))
    svc.update_opportunity(created.id, OpportunityUpdate(status=Status.APPLYING))
    history = svc.list_status_changes(created.id)
    assert len(history) == 2
    # newest first
    assert history[0].from_status == Status.BOOKMARK
    assert history[0].to_status == Status.APPLYING
    assert history[1].from_status is None
    assert history[1].to_status == Status.BOOKMARK


def test_update_opportunity_unchanged_status_logs_nothing():
    created = svc.create_opportunity(OpportunityCreate(company="Stark Industries"))
    svc.update_opportunity(created.id, OpportunityUpdate(status=Status.BOOKMARK))
    history = svc.list_status_changes(created.id)
    assert len(history) == 1  # only the creation entry


def test_update_opportunity_unknown_id_returns_none():
    assert svc.update_opportunity(999_999, OpportunityUpdate(salary="$1")) is None


def test_delete_opportunity():
    created = svc.create_opportunity(OpportunityCreate(company="Aperture Science"))
    assert svc.delete_opportunity(created.id) is True
    assert svc.get_opportunity(created.id) is None
    assert svc.delete_opportunity(created.id) is False


def test_delete_opportunity_keeps_shared_contacts_but_drops_the_link():
    """Contacts are shared people now (M-M), so deleting an opportunity removes
    the join link but must NOT delete the person — they may front other opps."""
    created = svc.create_opportunity(OpportunityCreate(company="Black Mesa"))
    contact = svc.create_contact(created.id, ContactCreate(name="Gordon Freeman"))
    assert contact is not None
    svc.delete_opportunity(created.id)
    # The person survives...
    assert svc.get_contact(contact.id) is not None
    # ...but is no longer linked to the deleted opportunity.
    assert svc.list_contacts(created.id) == []


def test_list_opportunities_hides_terminal_by_default():
    svc.create_opportunity(OpportunityCreate(company="A", status=Status.BOOKMARK))
    svc.create_opportunity(OpportunityCreate(company="B", status=Status.ARCHIVED))
    rows = svc.list_opportunities()
    companies = {r.company for r in rows}
    assert "A" in companies
    assert "B" not in companies


def test_list_opportunities_include_terminal():
    svc.create_opportunity(OpportunityCreate(company="A", status=Status.BOOKMARK))
    svc.create_opportunity(OpportunityCreate(company="B", status=Status.ARCHIVED))
    rows = svc.list_opportunities(include_terminal=True)
    companies = {r.company for r in rows}
    assert {"A", "B"} <= companies


def test_list_opportunities_status_filter_wins_over_include_terminal():
    svc.create_opportunity(OpportunityCreate(company="A", status=Status.ARCHIVED))
    svc.create_opportunity(OpportunityCreate(company="B", status=Status.BOOKMARK))
    rows = svc.list_opportunities(status=Status.ARCHIVED)
    assert [r.company for r in rows] == ["A"]


def test_list_opportunities_ordered_newest_updated_first():
    a = svc.create_opportunity(OpportunityCreate(company="First"))
    b = svc.create_opportunity(OpportunityCreate(company="Second"))
    svc.update_opportunity(a.id, OpportunityUpdate(notes="touch"))
    rows = svc.list_opportunities()
    assert rows[0].id == a.id
    assert rows[1].id == b.id


def test_list_opportunities_includes_primary_contact_and_counts():
    opp = svc.create_opportunity(OpportunityCreate(company="Tyrell Corp"))
    svc.create_contact(opp.id, ContactCreate(name="Eldon Tyrell", is_primary=True))
    rows = svc.list_opportunities()
    row = next(r for r in rows if r.id == opp.id)
    assert row.primary_contact is not None
    assert row.primary_contact.name == "Eldon Tyrell"
    assert row.note_count == 0
    assert row.email_count == 0


# ═══════════════════════════════════════════════════════════════════════════
# Service-level: contacts
# ═══════════════════════════════════════════════════════════════════════════


def test_create_contact_requires_existing_opportunity():
    assert svc.create_contact(999_999, ContactCreate(name="Nobody")) is None


def test_first_contact_becomes_primary_automatically():
    opp = svc.create_opportunity(OpportunityCreate(company="Weyland-Yutani"))
    contact = svc.create_contact(opp.id, ContactCreate(name="Ripley"))
    assert contact is not None
    refreshed = svc.get_opportunity(opp.id)
    assert refreshed.primary_contact_id == contact.id


def test_second_contact_is_not_auto_primary_unless_flagged():
    opp = svc.create_opportunity(OpportunityCreate(company="Cyberdyne"))
    first = svc.create_contact(opp.id, ContactCreate(name="Sarah Connor"))
    second = svc.create_contact(opp.id, ContactCreate(name="Kyle Reese"))
    assert second is not None
    refreshed = svc.get_opportunity(opp.id)
    assert refreshed.primary_contact_id == first.id

    third = svc.create_contact(opp.id, ContactCreate(name="John Connor", is_primary=True))
    refreshed = svc.get_opportunity(opp.id)
    assert refreshed.primary_contact_id == third.id


def test_list_contacts_ordered_by_id():
    opp = svc.create_opportunity(OpportunityCreate(company="Massive Dynamic"))
    c1 = svc.create_contact(opp.id, ContactCreate(name="Walter Bishop"))
    c2 = svc.create_contact(opp.id, ContactCreate(name="Olivia Dunham"))
    rows = svc.list_contacts(opp.id)
    assert [r.id for r in rows] == [c1.id, c2.id]


def test_update_contact_partial():
    opp = svc.create_opportunity(OpportunityCreate(company="Oscorp"))
    contact = svc.create_contact(opp.id, ContactCreate(name="Norman Osborn", email="n@oscorp.com"))
    updated = svc.update_contact(contact.id, ContactUpdate(email="norman@oscorp.com"))
    assert updated is not None
    assert updated.email == "norman@oscorp.com"
    assert updated.name == "Norman Osborn"


def test_promote_to_primary_via_opportunity_patch():
    """Set-primary is opportunity-scoped now (a contact spans many opps): it's done
    through PATCH /api/opportunities/{id} with primary_contact_id, not on the contact."""
    opp = svc.create_opportunity(OpportunityCreate(company="LexCorp"))
    first = svc.create_contact(opp.id, ContactCreate(name="Lex Luthor"))
    second = svc.create_contact(opp.id, ContactCreate(name="Mercy Graves"))
    assert svc.get_opportunity(opp.id).primary_contact_id == first.id

    svc.update_opportunity(opp.id, OpportunityUpdate(primary_contact_id=second.id))
    assert svc.get_opportunity(opp.id).primary_contact_id == second.id


def test_clear_primary_via_opportunity_patch():
    opp = svc.create_opportunity(OpportunityCreate(company="Wonka Industries"))
    primary = svc.create_contact(opp.id, ContactCreate(name="Willy Wonka"))
    assert svc.get_opportunity(opp.id).primary_contact_id == primary.id

    svc.update_opportunity(opp.id, OpportunityUpdate(primary_contact_id=None))
    assert svc.get_opportunity(opp.id).primary_contact_id is None


def test_update_contact_unknown_id_returns_none():
    assert svc.update_contact(999_999, ContactUpdate(name="x")) is None


def test_delete_contact_sets_primary_contact_id_null():
    opp = svc.create_opportunity(OpportunityCreate(company="Genco"))
    contact = svc.create_contact(opp.id, ContactCreate(name="Tony Soprano"))
    assert svc.get_opportunity(opp.id).primary_contact_id == contact.id
    assert svc.delete_contact(contact.id) is True
    assert svc.get_opportunity(opp.id).primary_contact_id is None
    assert svc.delete_contact(contact.id) is False


# ═══════════════════════════════════════════════════════════════════════════
# Service-level: POC on opportunity create (PRD Amendment A)
# ═══════════════════════════════════════════════════════════════════════════


def test_create_opportunity_with_poc_creates_and_links_primary():
    opp = svc.create_opportunity(
        OpportunityCreate(company="TBD — via Rasha", poc_name="Rasha Nadir")
    )
    contacts = svc.list_contacts(opp.id)
    assert [c.name for c in contacts] == ["Rasha Nadir"]
    assert opp.primary_contact_id == contacts[0].id


def test_create_opportunity_reuses_existing_poc_case_insensitive():
    first = svc.create_opportunity(OpportunityCreate(company="First Co", poc_name="Priya Shah"))
    # Different casing + surrounding whitespace must resolve to the SAME person.
    second = svc.create_opportunity(
        OpportunityCreate(company="Second Co", poc_name="  priya shah ")
    )
    assert first.primary_contact_id == second.primary_contact_id
    # One person, linked to both opportunities.
    assert len(svc.list_all_contacts()) == 1
    assert svc.list_contacts(first.id)[0].id == svc.list_contacts(second.id)[0].id


def test_create_opportunity_without_poc_leaves_primary_null():
    """create-with-nothing (PRD §2.4) still holds — poc_name is optional at the API."""
    opp = svc.create_opportunity(OpportunityCreate(company="No POC Co"))
    assert opp.primary_contact_id is None
    assert svc.list_contacts(opp.id) == []


def test_blank_poc_name_is_ignored():
    opp = svc.create_opportunity(OpportunityCreate(company="Blank POC Co", poc_name="   "))
    assert opp.primary_contact_id is None
    assert svc.list_all_contacts() == []


def test_create_contact_reuses_existing_person_by_name():
    a = svc.create_opportunity(OpportunityCreate(company="A Co"))
    b = svc.create_opportunity(OpportunityCreate(company="B Co"))
    c1 = svc.create_contact(a.id, ContactCreate(name="Sam Ortiz", email="sam@x.com"))
    c2 = svc.create_contact(b.id, ContactCreate(name="sam ortiz"))
    assert c1.id == c2.id  # same person reused, not duplicated
    assert len(svc.list_all_contacts()) == 1
    # Reuse does not clobber the existing person's details.
    assert svc.get_contact(c1.id).email == "sam@x.com"


def test_list_all_contacts_is_the_address_book():
    a = svc.create_opportunity(OpportunityCreate(company="A Co", poc_name="Zoe"))
    svc.create_opportunity(OpportunityCreate(company="B Co", poc_name="Amy"))
    svc.create_contact(a.id, ContactCreate(name="Bob"))
    names = [c.name for c in svc.list_all_contacts()]
    assert names == ["Amy", "Bob", "Zoe"]  # ordered case-insensitively by name


# ═══════════════════════════════════════════════════════════════════════════
# Service-level: funnel
# ═══════════════════════════════════════════════════════════════════════════


def test_funnel_counts_zero_filled_and_ordered():
    funnel = svc.funnel_counts()
    assert [b.status for b in funnel.pipeline] == [
        Status.BOOKMARK,
        Status.APPLYING,
        Status.APPLIED,
        Status.INTERVIEWING,
        Status.NEGOTIATING,
    ]
    assert [b.status for b in funnel.other] == [
        Status.ON_HOLD,
        Status.NOT_INTERESTED,
        Status.RECRUITER_LOOKING,
        Status.NOT_SELECTED,
        Status.NO_RESPONSE,
        Status.ARCHIVED,
    ]
    assert funnel.total == 0
    assert funnel.pipeline_total == 0
    assert funnel.other_total == 0


def test_funnel_counts_correct():
    svc.create_opportunity(OpportunityCreate(company="A", status=Status.BOOKMARK))
    svc.create_opportunity(OpportunityCreate(company="B", status=Status.BOOKMARK))
    svc.create_opportunity(OpportunityCreate(company="C", status=Status.APPLYING))
    svc.create_opportunity(OpportunityCreate(company="D", status=Status.ARCHIVED))

    funnel = svc.funnel_counts()
    by_status = {b.status: b.count for b in funnel.pipeline + funnel.other}
    assert by_status[Status.BOOKMARK] == 2
    assert by_status[Status.APPLYING] == 1
    assert by_status[Status.ARCHIVED] == 1
    assert funnel.pipeline_total == 3
    assert funnel.other_total == 1
    assert funnel.total == 4


# ═══════════════════════════════════════════════════════════════════════════
# Router-level (HTTP) — smoke tests exercising the FastAPI layer end-to-end.
# ═══════════════════════════════════════════════════════════════════════════


def test_router_create_with_only_company():
    res = client.post("/api/opportunities", json={"company": "Only Company Co"})
    assert res.status_code == 201
    body = res.json()
    assert body["company"] == "Only Company Co"
    assert body["status"] == "bookmark"
    assert body["job_title"] is None


def test_router_create_missing_company_is_422():
    res = client.post("/api/opportunities", json={})
    assert res.status_code == 422


def test_router_list_opportunities():
    client.post("/api/opportunities", json={"company": "Router Co"})
    res = client.get("/api/opportunities")
    assert res.status_code == 200
    assert any(o["company"] == "Router Co" for o in res.json())


def test_router_patch_distinguishes_absent_from_null():
    created = client.post(
        "/api/opportunities", json={"company": "Patch Co", "salary": "$100k"}
    ).json()
    # absent 'salary' key -> untouched
    res = client.patch(f"/api/opportunities/{created['id']}", json={"job_title": "PM"})
    assert res.status_code == 200
    assert res.json()["salary"] == "$100k"
    assert res.json()["job_title"] == "PM"

    # explicit null -> cleared
    res = client.patch(f"/api/opportunities/{created['id']}", json={"salary": None})
    assert res.status_code == 200
    assert res.json()["salary"] is None


def test_router_patch_status_change_is_logged():
    created = client.post("/api/opportunities", json={"company": "Status Co"}).json()
    res = client.patch(f"/api/opportunities/{created['id']}", json={"status": "applying"})
    assert res.status_code == 200
    assert res.json()["status"] == "applying"
    history = svc.list_status_changes(created["id"])
    assert len(history) == 2


def test_router_patch_unknown_id_is_404():
    res = client.patch("/api/opportunities/999999", json={"salary": "$1"})
    assert res.status_code == 404


def test_router_delete_opportunity():
    created = client.post("/api/opportunities", json={"company": "Delete Co"}).json()
    res = client.delete(f"/api/opportunities/{created['id']}")
    assert res.status_code == 200
    assert res.json() == {"deleted": True, "id": created["id"]}

    res = client.delete(f"/api/opportunities/{created['id']}")
    assert res.status_code == 404


def test_router_get_opportunity_returns_detail_via_timeline_service():
    """`GET /api/opportunities/{id}` is wired to
    `services.timeline.get_opportunity_detail` (owned by WP1.2). This asserts the
    seam is live: the detail response carries the opportunity fields plus the
    contacts and timeline that WP1.2 assembles."""
    created = client.post("/api/opportunities", json={"company": "Timeline Co"}).json()

    res = client.get(f"/api/opportunities/{created['id']}")
    assert res.status_code == 200

    detail = res.json()
    assert detail["id"] == created["id"]
    assert detail["company"] == "Timeline Co"
    assert detail["contacts"] == []

    # Creating an opportunity logs its initial status, so the timeline is never
    # empty — one status_change event for bookmark.
    assert [e["type"] for e in detail["timeline"]] == ["status_change"]
    assert detail["timeline"][0]["status_change"]["to_status"] == "bookmark"


def test_router_get_opportunity_unknown_id_404s():
    assert client.get("/api/opportunities/999999").status_code == 404


def test_router_contact_crud():
    opp = client.post("/api/opportunities", json={"company": "Contact Co"}).json()

    res = client.post(f"/api/opportunities/{opp['id']}/contacts", json={"name": "Jane Doe"})
    assert res.status_code == 201
    contact = res.json()
    assert contact["name"] == "Jane Doe"
    assert "opportunity_id" not in contact  # contacts are shared people now
    # ...and the link shows up when listing that opportunity's contacts.
    detail = client.get(f"/api/opportunities/{opp['id']}").json()
    assert detail["contacts"][0]["id"] == contact["id"]

    res = client.patch(f"/api/contacts/{contact['id']}", json={"email": "jane@doe.com"})
    assert res.status_code == 200
    assert res.json()["email"] == "jane@doe.com"

    res = client.delete(f"/api/contacts/{contact['id']}")
    assert res.status_code == 200
    assert res.json()["deleted"] is True

    res = client.patch(f"/api/contacts/{contact['id']}", json={"email": "x@y.com"})
    assert res.status_code == 404


def test_router_create_contact_unknown_opportunity_is_404():
    res = client.post("/api/opportunities/999999/contacts", json={"name": "Ghost"})
    assert res.status_code == 404


def test_router_create_opportunity_with_poc_links_primary():
    res = client.post("/api/opportunities", json={"company": "POC Co", "poc_name": "Dana Scully"})
    assert res.status_code == 201
    opp = res.json()
    assert opp["primary_contact_id"] is not None

    detail = client.get(f"/api/opportunities/{opp['id']}").json()
    assert [c["name"] for c in detail["contacts"]] == ["Dana Scully"]
    assert detail["primary_contact"]["name"] == "Dana Scully"


def test_router_list_contacts_typeahead():
    client.post("/api/opportunities", json={"company": "X Co", "poc_name": "Fox Mulder"})
    res = client.get("/api/contacts")
    assert res.status_code == 200
    assert any(c["name"] == "Fox Mulder" for c in res.json())


def test_router_funnel():
    client.post("/api/opportunities", json={"company": "Funnel Co"})
    res = client.get("/api/funnel")
    assert res.status_code == 200
    body = res.json()
    assert "pipeline" in body
    assert "other" in body
    assert body["total"] >= 1


def test_whitespace_only_company_is_rejected():
    """A blank company produced an unusable blank row in the pipeline grid.
    `str_strip_whitespace` on OpportunityCreate strips before min_length runs."""
    res = client.post("/api/opportunities", json={"company": "   "})
    assert res.status_code == 422


def test_company_is_stripped_on_create():
    res = client.post("/api/opportunities", json={"company": "  Acme Corp  "})
    assert res.status_code == 201
    assert res.json()["company"] == "Acme Corp"


# ── kind: pipeline vs reference (migration 0004) ─────────────────────────────


def test_new_opportunities_default_to_pipeline_kind():
    res = client.post("/api/opportunities", json={"company": "Northwind"})
    assert res.status_code == 201
    assert res.json()["kind"] == "pipeline"


def test_reference_rows_are_hidden_from_the_grid_and_funnel():
    """`reference` rows hold the user's resume/skills material, not roles.

    They must never be counted in the funnel or listed as opportunities — the
    first ranking feature would otherwise rank a resume as a live job.
    """
    client.post("/api/opportunities", json={"company": "Real Role"})
    ref = client.post("/api/opportunities", json={"company": "_Profile Data"}).json()
    client.patch(f"/api/opportunities/{ref['id']}", json={"kind": "reference"})

    companies = [o["company"] for o in client.get("/api/opportunities").json()]
    assert "Real Role" in companies
    assert "_Profile Data" not in companies

    funnel = client.get("/api/funnel").json()
    total = sum(b["count"] for b in funnel["pipeline"]) + sum(b["count"] for b in funnel["other"])
    assert total == 1  # only the real role


def test_attach_picker_can_still_see_reference_rows():
    """The Sync screen passes include_reference=true on purpose: filing a new
    profile note under the reference opportunity is the whole point."""
    ref = client.post("/api/opportunities", json={"company": "_Profile Data"}).json()
    client.patch(f"/api/opportunities/{ref['id']}", json={"kind": "reference"})

    default = [o["company"] for o in client.get("/api/opportunities").json()]
    picker = [o["company"] for o in client.get("/api/opportunities?include_reference=true").json()]

    assert "_Profile Data" not in default
    assert "_Profile Data" in picker


def test_kind_flips_through_the_service_layer_not_raw_sql():
    """Marking something as reference is a normal PATCH — no hand-run SQL, and
    it generalises to future reference containers (job boards, prep material)."""
    opp = client.post("/api/opportunities", json={"company": "_Learning Roadmap"}).json()
    assert opp["kind"] == "pipeline"

    res = client.patch(f"/api/opportunities/{opp['id']}", json={"kind": "reference"})
    assert res.status_code == 200
    assert res.json()["kind"] == "reference"

    back = client.patch(f"/api/opportunities/{opp['id']}", json={"kind": "pipeline"})
    assert back.json()["kind"] == "pipeline"
