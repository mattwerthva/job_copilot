"""The agent's write tools and the suggestion gate — Phase E, Commit 2.

What must hold: the agent cannot change pipeline state (only a person's accept
does); every evidence quote is checked against its note; a skip says why, in
words the model can act on; and a decided suggestion is not re-filed until
something new happens on the opportunity.

No network, no model: tools are driven through `dispatch` exactly as the loop
calls them. The fictional cast only (`CLAUDE.md`).
"""

import json
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db
from app.services import agent_tools, proposals, suggestions
from app.services.agent_tools import dispatch
from tests.conftest import TEST_DATABASE_URL
from tests.test_agent_tools import _note, _opportunity

ALL = agent_tools.ALL_TOOLS


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails, status_changes, "
            "agent_runs RESTART IDENTITY CASCADE"
        )
    yield


def _run() -> int:
    row = db.execute(
        "INSERT INTO agent_runs (prompt, allowlist, model, max_iterations) "
        "VALUES ('test', ARRAY['suggest_action'], 'claude-opus-5', 8) RETURNING id"
    )
    return row["id"]


def _write(name: str, tool_input: dict, run_id: int | None = None):
    """(is_error, parsed-or-text) — write tools are expected to fail sometimes."""
    outcome = dispatch(name, tool_input, ALL, run_id=run_id)
    if outcome.is_error:
        return True, outcome.content
    return False, json.loads(outcome.content)


SCREEN = "Sam Ortiz said the role is fully remote and the team is in Lisbon."


def _acme(status: str = "screening") -> tuple[int, int]:
    opp = _opportunity("Acme", status=status)
    note = _note(opp, "Recruiter screen", 4, summary=SCREEN)
    return opp, note


def _status(opp: int) -> str:
    return db.query("SELECT status FROM opportunities WHERE id = %s", (opp,))[0]["status"]


# ── the allowlist ─────────────────────────────────────────────────────────────


def test_a_read_only_run_cannot_call_a_write_tool() -> None:
    opp, note = _acme()
    outcome = dispatch(
        "suggest_action",
        {"opportunity_id": opp, "kind": "prep", "title": "t", "rationale": "r"},
        agent_tools.READ_TOOLS,
    )
    assert outcome.is_error and outcome.error == "not_allowed"
    assert suggestions.list_suggestions() == []


# ── propose_field_change ──────────────────────────────────────────────────────


def test_a_grounded_value_is_proposed_and_traced_to_its_run() -> None:
    opp, note = _acme()
    run = _run()
    error, result = _write(
        "propose_field_change",
        {
            "note_id": note,
            "field": "work_mode",
            "value": "remote",
            "evidence_quote": "the role is fully remote",
        },
        run_id=run,
    )
    assert not error and result["outcome"] == "proposed"
    [proposal] = proposals.list_for_opportunity(opp)
    assert proposal.agent_run_id == run
    assert proposal.proposed_value == "remote"
    assert _status(opp) == "screening", "a proposal writes nothing to the opportunity"
    work_mode = db.query("SELECT work_mode FROM opportunities WHERE id = %s", (opp,))[0]
    assert work_mode["work_mode"] is None


def test_an_invented_quote_is_refused_with_a_way_to_fix_it() -> None:
    _, note = _acme()
    error, text = _write(
        "propose_field_change",
        {
            "note_id": note,
            "field": "location",
            "value": "Lisbon",
            "evidence_quote": "the office is in Lisbon",
        },
    )
    assert error and "not in note" in text and "verbatim" in text
    assert db.query("SELECT count(*) AS n FROM field_proposals")[0]["n"] == 0


def test_a_closed_set_value_outside_its_enum_lists_the_allowed_ones() -> None:
    _, note = _acme()
    error, text = _write(
        "propose_field_change",
        {
            "note_id": note,
            "field": "work_mode",
            "value": "anywhere",
            "evidence_quote": "fully remote",
        },
    )
    assert error and "remote" in text and "hybrid" in text


def test_skips_come_back_as_results_with_a_meaning() -> None:
    opp, note = _acme()
    db.execute("UPDATE opportunities SET work_mode = 'remote' WHERE id = %s", (opp,))
    error, result = _write(
        "propose_field_change",
        {"note_id": note, "field": "work_mode", "value": "remote", "evidence_quote": "remote"},
    )
    assert not error
    assert result == {
        "outcome": "skipped",
        "reason": "matches_current",
        "meaning": "the field already holds this value",
    }


def test_a_value_the_person_rejected_is_not_proposed_again() -> None:
    _, note = _acme()
    args = {"note_id": note, "field": "location", "value": "Lisbon", "evidence_quote": "Lisbon"}
    _, first = _write("propose_field_change", args)
    proposals.reject(first["proposal_id"])

    _, again = _write("propose_field_change", args)
    assert again["outcome"] == "skipped" and again["reason"] == "already_rejected"


# ── suggest_action ────────────────────────────────────────────────────────────


def _follow_up(opp: int, **extra) -> dict:
    return {
        "opportunity_id": opp,
        "kind": "follow_up",
        "title": "Follow up with Sam Ortiz",
        "rationale": "Quiet for three weeks after the screen.",
        **extra,
    }


def test_a_follow_up_is_filed_once() -> None:
    opp, _ = _acme()
    run = _run()
    error, first = _write("suggest_action", _follow_up(opp), run_id=run)
    assert not error and first["outcome"] == "filed"
    _, second = _write("suggest_action", _follow_up(opp))
    assert second["outcome"] == "skipped" and second["reason"] == "already_pending"

    [filed] = suggestions.list_suggestions(opp)
    assert filed.agent_run_id == run and filed.company == "Acme"


def test_a_dismissal_holds_until_something_new_happens() -> None:
    opp, _ = _acme()
    _, filed = _write("suggest_action", _follow_up(opp))
    suggestions.dismiss(filed["suggestion_id"])

    _, again = _write("suggest_action", _follow_up(opp))
    assert again["outcome"] == "skipped" and again["reason"] == "resolved_recently"

    _note(opp, "Second call", 20, summary="Dana Whitfield joined.")
    _, after_news = _write("suggest_action", _follow_up(opp))
    assert after_news["outcome"] == "filed"


def _email(opp: int, labels: list[str]) -> None:
    """Dated now, so it is after any decision the test just made."""
    db.execute(
        "INSERT INTO emails (opportunity_id, subject, occurred_at, labels) "
        "VALUES (%s, 'hi', now(), %s)",
        (opp, labels),
    )


def test_a_follow_up_re_arms_on_the_employers_side_only() -> None:
    """`017_mail_direction_fix.md` P3b: mark "follow up" done, send it, and the
    sent message itself must not be the news that files it again."""
    opp, _ = _acme()
    _, filed = _write("suggest_action", _follow_up(opp))
    suggestions.accept(filed["suggestion_id"])

    _email(opp, ["SENT"])  # the follow-up itself
    db.execute(
        "INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at) "
        "VALUES (%s, 'screening', 'interviewing', now())",
        (opp,),
    )  # the owner's bookkeeping
    _, again = _write("suggest_action", _follow_up(opp))
    assert again["outcome"] == "skipped" and again["reason"] == "resolved_recently"

    _email(opp, ["INBOX"])  # the employer answers
    _, after_reply = _write("suggest_action", _follow_up(opp))
    assert after_reply["outcome"] == "filed"


def test_other_kinds_still_re_arm_on_any_activity() -> None:
    opp, _ = _acme()
    prep = {**_follow_up(opp), "kind": "prep", "title": "Prepare for the onsite"}
    _, filed = _write("suggest_action", prep)
    suggestions.dismiss(filed["suggestion_id"])

    _email(opp, ["SENT"])
    _, again = _write("suggest_action", prep)
    assert again["outcome"] == "filed"


def test_evidence_is_checked_against_this_opportunitys_notes() -> None:
    opp, note = _acme()
    other = _opportunity("Globex", status="applied")
    elsewhere = _note(other, "Intro", 5, summary="Riley Chen, hiring manager.")

    error, text = _write(
        "suggest_action",
        _follow_up(opp, evidence=[{"note_id": note, "quote": "Sam Ortiz promised a call"}]),
    )
    assert error and "not in note" in text

    error, text = _write(
        "suggest_action",
        _follow_up(opp, evidence=[{"note_id": elsewhere, "quote": "Riley Chen"}]),
    )
    assert error and "not attached" in text

    error, result = _write(
        "suggest_action",
        _follow_up(opp, evidence=[{"note_id": note, "quote": "fully  REMOTE"}]),
    )
    assert not error and result["outcome"] == "filed", "whitespace and case are not evidence"


def _mail(opp: int, subject: str, body: str | None, snippet: str | None = None) -> int:
    row = db.execute(
        "INSERT INTO emails (opportunity_id, subject, body, snippet, occurred_at, labels) "
        "VALUES (%s, %s, %s, %s, now() - interval '30 days', '{INBOX}') RETURNING id",
        (opp, subject, body, snippet),
    )
    return row["id"]


def test_evidence_may_quote_an_email_of_this_opportunity() -> None:
    """026 S4: a bookmark's application is in mail, not a conversation, so an
    email is evidence on the same terms as a note — verbatim, and its own."""
    opp, _ = _acme(status="bookmark")
    confirmation = _mail(
        opp, "Your application to Acme", "Thanks for applying. We received your APPLICATION."
    )
    other = _opportunity("Globex", status="bookmark")
    elsewhere = _mail(other, "Your application to Globex", "We received your application.")
    applied = {**_status_change(opp, "applied"), "rationale": "Acme confirmed the application."}

    error, text = _write(
        "suggest_action",
        {**applied, "evidence": [{"email_id": confirmation, "quote": "your offer letter"}]},
    )
    assert error and "not in email" in text

    error, text = _write(
        "suggest_action",
        {**applied, "evidence": [{"email_id": elsewhere, "quote": "We received your"}]},
    )
    assert error and "not attached" in text

    error, text = _write(
        "suggest_action",
        {**applied, "evidence": [{"email_id": confirmation, "note_id": 1, "quote": "Thanks"}]},
    )
    assert error and "exactly one" in text

    error, result = _write(
        "suggest_action",
        {
            **applied,
            "evidence": [
                # The subject is part of what get_email shows, so it is quotable.
                {"email_id": confirmation, "quote": "your application to acme"},
                {"email_id": confirmation, "quote": "we received  your application."},
            ],
        },
    )
    assert not error and result["outcome"] == "filed", text
    [filed] = suggestions.list_suggestions(opp)
    assert filed.evidence[0].email_id == confirmation and filed.evidence[0].note_id is None
    stored = db.query("SELECT evidence FROM agent_suggestions WHERE id = %s", (filed.id,))
    assert "note_id" not in stored[0]["evidence"][0], "no null keys stored"


def test_email_evidence_matches_the_preview_when_no_body_was_fetched() -> None:
    opp, _ = _acme(status="bookmark")
    thin = _mail(opp, "Next steps", None, snippet="Can we talk Thursday at 2?")
    error, result = _write(
        "suggest_action",
        {
            **_status_change(opp, "screening"),
            "evidence": [{"email_id": thin, "quote": "Can we talk Thursday"}],
        },
    )
    assert not error and result["outcome"] == "filed"


def test_to_status_belongs_to_status_change_only() -> None:
    opp, _ = _acme()
    error, text = _write("suggest_action", _follow_up(opp, to_status="no_response"))
    assert error and "only applies to status_change" in text
    error, text = _write(
        "suggest_action",
        {"opportunity_id": opp, "kind": "status_change", "title": "t", "rationale": "r"},
    )
    assert error and "needs to_status" in text


def _status_change(opp: int, to_status: str) -> dict:
    return {
        "opportunity_id": opp,
        "kind": "status_change",
        "title": f"Mark {to_status}",
        "rationale": "No reply in 30 days.",
        "to_status": to_status,
    }


def test_a_status_change_is_written_only_when_the_person_accepts() -> None:
    opp, _ = _acme()
    _, filed = _write("suggest_action", _status_change(opp, "no_response"))
    assert _status(opp) == "screening", "filing it changed nothing"

    done = suggestions.accept(filed["suggestion_id"])
    assert done is not None and done.status == "done"
    assert _status(opp) == "no_response"
    history = db.query(
        "SELECT from_status, to_status FROM status_changes WHERE opportunity_id = %s", (opp,)
    )
    assert history[-1] == {"from_status": "screening", "to_status": "no_response"}, (
        "written through update_opportunity, so the change is logged like a form edit"
    )

    _, again = _write("suggest_action", _status_change(opp, "no_response"))
    assert again["reason"] == "matches_current"


def test_a_closed_opportunity_is_not_reopened_or_reclosed() -> None:
    opp, _ = _acme(status="not_selected")
    error, text = _write("suggest_action", _status_change(opp, "screening"))
    assert error and "closed status a person set" in text


def test_one_suggestion_per_target_status() -> None:
    opp, _ = _acme()
    _, a = _write("suggest_action", _status_change(opp, "no_response"))
    _, b = _write("suggest_action", _status_change(opp, "interviewing"))
    assert a["outcome"] == "filed" and b["outcome"] == "filed"


# ── the routes ────────────────────────────────────────────────────────────────


def test_routes_list_accept_and_refuse_a_second_decision() -> None:
    from app.main import app

    opp, _ = _acme()
    _, filed = _write("suggest_action", _follow_up(opp))
    sid = filed["suggestion_id"]
    with TestClient(app) as client:
        listed = client.get("/api/suggestions").json()
        assert [s["id"] for s in listed] == [sid] and listed[0]["company"] == "Acme"
        assert client.get(f"/api/suggestions?opportunity_id={opp + 1}").json() == []

        assert client.post(f"/api/suggestions/{sid}/accept").json()["status"] == "done"
        assert client.post(f"/api/suggestions/{sid}/dismiss").status_code == 409
        assert client.get("/api/suggestions").json() == []
        resolved = client.get("/api/suggestions?include_resolved=true").json()
        assert [s["status"] for s in resolved] == ["done"]
        assert client.post("/api/suggestions/999/accept").status_code == 404
