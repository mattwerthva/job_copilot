"""Tests for `app.services.brief` — the Phase C assembly seam (Commit 1).

Runs against the dedicated test database, never `job_copilot`. No network and no
model: `assemble` and `render` are pure functions of the database, which is the
whole reason the seam exists (see the module docstring in `brief.py`).

The fictional cast only (`CLAUDE.md`).
"""

from collections.abc import Iterator
from datetime import UTC, datetime

import psycopg
import pytest

from app import db
from app.services import brief
from tests.conftest import TEST_DATABASE_URL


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
            "TRUNCATE companies, opportunities, contacts, notes, emails, "
            "status_changes, sync_state RESTART IDENTITY CASCADE"
        )
    yield


# ── fixtures in the small ─────────────────────────────────────────────────────


def _company(name: str, blurb: str | None = None) -> int:
    row = db.execute(
        "INSERT INTO companies (name, blurb) VALUES (%s, %s) RETURNING id", (name, blurb)
    )
    assert row is not None
    return row["id"]


def _opportunity(company_id: int | None = None, kind: str = "pipeline", **cols) -> int:
    keys = ["company_id", "kind", *cols.keys()]
    vals = [company_id, kind, *cols.values()]
    placeholders = ", ".join(["%s"] * len(keys))
    row = db.execute(
        f"INSERT INTO opportunities ({', '.join(keys)}) VALUES ({placeholders}) RETURNING id",
        tuple(vals),
    )
    assert row is not None
    return row["id"]


def _note(
    opportunity_id: int | None,
    title: str,
    *,
    summary: str = "",
    transcript: str = "",
    body: str = "",
    occurred_at: datetime | None = None,
    dismissed: bool = False,
) -> int:
    row = db.execute(
        "INSERT INTO notes (opportunity_id, title, ai_summary, transcript, body, occurred_at, "
        "dismissed_at) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            opportunity_id,
            title,
            summary,
            transcript,
            body,
            occurred_at,
            datetime(2026, 1, 1, tzinfo=UTC) if dismissed else None,
        ),
    )
    assert row is not None
    return row["id"]


def _at(day: int) -> datetime:
    return datetime(2026, 8, day, 12, 0, tzinfo=UTC)


# ── assemble ──────────────────────────────────────────────────────────────────


def test_unknown_opportunity_returns_none() -> None:
    assert brief.assemble(9999) is None


def test_notes_are_oldest_first() -> None:
    """The ordering is load-bearing, not cosmetic.

    Facts arrive in layers, so a brief read newest-first announces the ending
    before the story. Ordering by `occurred_at` is also the free approximation
    of the note-stage field `next_steps.md` §7 parks.
    """
    opp = _opportunity(_company("Acme"))
    _note(opp, "third", occurred_at=_at(3))
    _note(opp, "first", occurred_at=_at(1))
    _note(opp, "second", occurred_at=_at(2))

    ctx = brief.assemble(opp)
    assert ctx is not None
    assert [n.title for n in ctx.notes] == ["first", "second", "third"]


def test_dismissed_notes_are_excluded() -> None:
    """Dismissal is a human judgment that the note is noise."""
    opp = _opportunity(_company("Globex"))
    _note(opp, "kept", occurred_at=_at(1))
    _note(opp, "dismissed", occurred_at=_at(2), dismissed=True)

    ctx = brief.assemble(opp)
    assert ctx is not None
    assert [n.title for n in ctx.notes] == ["kept"]


def test_other_opportunities_are_excluded() -> None:
    """Per-opportunity BY CONSTRUCTION — that is what makes it a control group."""
    opp = _opportunity(_company("Initech"))
    other = _opportunity(_company("Northwind"))
    _note(opp, "mine", occurred_at=_at(1))
    _note(other, "theirs", occurred_at=_at(1))

    ctx = brief.assemble(opp)
    assert ctx is not None
    assert [n.title for n in ctx.notes] == ["mine"]


def test_sibling_role_at_the_same_company_is_excluded() -> None:
    """Status is per-role (`next_steps.md` §4d), so a sibling's history is not
    context for this interview. The company-level part is the blurb, and that
    rides along on `opportunity.company`."""
    acme = _company("Acme", blurb="Builds anvils.")
    role_a = _opportunity(acme, job_title="Staff Engineer")
    role_b = _opportunity(acme, job_title="Principal Engineer")
    _note(role_a, "role A call", occurred_at=_at(1))
    _note(role_b, "role B call", occurred_at=_at(1))

    ctx = brief.assemble(role_a)
    assert ctx is not None
    assert [n.title for n in ctx.notes] == ["role A call"]
    assert ctx.opportunity.company is not None
    assert ctx.opportunity.company.blurb == "Builds anvils."


def test_profile_documents_are_loaded_separately() -> None:
    """Half of every interesting question is '…that I don't have'."""
    reference = _opportunity(None, kind="reference")
    _note(reference, "resume", summary="Backend engineer, many years.", occurred_at=_at(1))
    opp = _opportunity(_company("Contoso"))
    _note(opp, "screen", occurred_at=_at(2))

    ctx = brief.assemble(opp)
    assert ctx is not None
    assert [n.title for n in ctx.profile] == ["resume"]
    assert [n.title for n in ctx.notes] == ["screen"]


def test_status_changes_and_contacts_are_included() -> None:
    opp = _opportunity(_company("Helix Systems"))
    db.execute(
        "INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at) "
        "VALUES (%s, %s, %s, %s)",
        (opp, None, "bookmark", _at(1)),
    )
    db.execute(
        "INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at) "
        "VALUES (%s, %s, %s, %s)",
        (opp, "bookmark", "screening", _at(2)),
    )
    contact = db.execute("INSERT INTO contacts (name) VALUES (%s) RETURNING id", ("Sam Ortiz",))
    assert contact is not None
    db.execute(
        "INSERT INTO opportunity_contacts (opportunity_id, contact_id) VALUES (%s, %s)",
        (opp, contact["id"]),
    )

    ctx = brief.assemble(opp)
    assert ctx is not None
    assert [sc.to_status for sc in ctx.status_changes] == ["bookmark", "screening"]
    assert [c.name for c in ctx.contacts] == ["Sam Ortiz"]


# ── the oversize guard ────────────────────────────────────────────────────────


def test_oversize_drops_transcripts_oldest_first_and_reports_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard must never be silent.

    An answer built on a quietly shortened context is indistinguishable from a
    correct one — the same distinction Phase B draws between "the conversation
    said nothing" and "we could not read the reply".
    """
    monkeypatch.setattr(brief, "MAX_CONTEXT_CHARS", 1_000)
    opp = _opportunity(_company("Acme"))
    old = _note(opp, "old", summary="s", transcript="x" * 800, occurred_at=_at(1))
    new = _note(opp, "new", summary="s", transcript="y" * 800, occurred_at=_at(2))

    ctx = brief.assemble(opp)
    assert ctx is not None

    # Oldest goes first, and only as far as the budget requires.
    assert ctx.dropped_transcripts == [old]
    by_id = {n.id: n for n in ctx.notes}
    assert by_id[old].transcript == ""
    assert by_id[old].transcript_dropped is True
    assert by_id[old].summary == "s"  # the summary is KEPT — 8x denser than the transcript
    assert by_id[new].transcript == "y" * 800
    assert by_id[new].transcript_dropped is False


def test_no_drop_on_a_normal_opportunity() -> None:
    """The guard is for a future corpus. The largest real opportunity is a
    fifth of the budget, so it must not fire in normal operation."""
    opp = _opportunity(_company("Globex"))
    _note(opp, "call", summary="s", transcript="x" * 200_000, occurred_at=_at(1))

    ctx = brief.assemble(opp)
    assert ctx is not None
    assert ctx.dropped_transcripts == []


# ── render ────────────────────────────────────────────────────────────────────


def test_render_splits_stable_from_volatile() -> None:
    """The split is a cost decision: caching is a PREFIX match, so the parts
    that never change must sit in front of the breakpoint."""
    reference = _opportunity(None, kind="reference")
    _note(reference, "resume", summary="Backend engineer.", occurred_at=_at(1))
    opp = _opportunity(_company("Acme", blurb="Builds anvils."), job_title="Staff Engineer")
    _note(opp, "recruiter screen", summary="Talked comp.", occurred_at=_at(2))

    rendered = brief.render(brief.assemble(opp))

    assert "Backend engineer." in rendered.profile
    assert "Acme" not in rendered.instructions
    assert "Acme" not in rendered.profile  # nothing opportunity-specific ahead of the breakpoint
    assert "Staff Engineer" in rendered.opportunity
    assert "Builds anvils." in rendered.opportunity
    assert "recruiter screen" in rendered.opportunity
    assert rendered.stable_chars < rendered.total_chars


def test_render_is_byte_stable_across_calls() -> None:
    """The property prompt caching depends on, asserted directly rather than
    inferred from a cache-hit number later.

    A timestamp or a set iteration in the stable half would break caching
    silently and expensively; this catches it at test time.
    """
    reference = _opportunity(None, kind="reference")
    _note(reference, "resume", summary="Backend engineer.", occurred_at=_at(1))
    opp = _opportunity(_company("Acme"))
    _note(opp, "screen", summary="s", occurred_at=_at(2))

    first = brief.render(brief.assemble(opp))
    second = brief.render(brief.assemble(opp))
    assert first.instructions == second.instructions
    assert first.profile == second.profile
    assert first.opportunity == second.opportunity


def test_render_says_the_jd_is_missing_rather_than_omitting_it() -> None:
    """6 of 53 rows have `jd_text`. A silently absent section invites the model
    to fill the gap from its priors about what the role probably wants."""
    opp = _opportunity(_company("Initech"))
    rendered = brief.render(brief.assemble(opp))
    assert "Job description" in rendered.opportunity
    assert "not in the tracker" in rendered.opportunity


def test_render_carries_typed_notes_and_labels_them_apart() -> None:
    """A pasted job description reaches the model, and is not mistaken for speech.

    `notes.body` is what the human typed; `ai_summary` is Granola's rewrite of
    it and `transcript` is what was said aloud. They are rendered as three
    labelled sections because a reader that cannot tell them apart cannot weigh
    them — a pasted JD is the employer's own words, a transcript line is
    somebody's recollection of them.
    """
    opp = _opportunity(_company("Globex"))
    _note(
        opp,
        "JD",
        summary="A backend role.",
        body="https://jobs.example.com/globex/staff\n\nRequires Kafka.",
        transcript="Them: we'll send the description over.",
        occurred_at=_at(1),
    )

    rendered = brief.render(brief.assemble(opp))
    assert "Typed notes" in rendered.opportunity
    assert "jobs.example.com/globex/staff" in rendered.opportunity
    # the three sources stay distinguishable
    assert "Summary:" in rendered.opportunity
    assert "Transcript:" in rendered.opportunity


def test_typed_notes_count_toward_the_budget_but_are_never_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dense, and a twentieth of the transcripts at ~133K chars corpus-wide.
    Dropping it would buy almost nothing and lose the pasted JDs."""
    monkeypatch.setattr(brief, "MAX_CONTEXT_CHARS", 1_000)
    opp = _opportunity(_company("Globex"))
    _note(
        opp,
        "old",
        summary="s",
        body="PASTED-JD-MARKER",
        transcript="x" * 900,
        occurred_at=_at(1),
    )
    _note(opp, "new", summary="s", transcript="y" * 900, occurred_at=_at(2))

    rendered = brief.render(brief.assemble(opp))
    assert "omitted — context budget" in rendered.opportunity
    assert "PASTED-JD-MARKER" in rendered.opportunity


def test_render_marks_a_dropped_transcript_in_the_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(brief, "MAX_CONTEXT_CHARS", 1_000)
    opp = _opportunity(_company("Acme"))
    _note(opp, "old", summary="s", transcript="x" * 800, occurred_at=_at(1))
    _note(opp, "new", summary="s", transcript="y" * 800, occurred_at=_at(2))

    rendered = brief.render(brief.assemble(opp))
    assert "omitted — context budget" in rendered.opportunity
