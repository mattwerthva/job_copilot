"""Tests for `app.services.tasks` and `app.worker` — Phase E, Commit 0c.

Runs against the dedicated test database (`conftest.py`). NO NETWORK: the
worker tests use fake handlers, because what is under test is the queue — that
a task is claimed once, retried on schedule, recovered after a crash, and
derived exactly when it is owed — not embedding or extraction, which have their
own suites.

Time is moved by rewriting `run_after` rather than by sleeping: "the lease
expired" is a fact about one column, and a suite that waits for it is a suite
that gets skipped.
"""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from app import db, db_migrate
from app.config import Settings, get_settings
from app.enums import TaskKind, TaskStatus
from app.models import OpportunityCreate, Task
from app.services import chunks, proposals, tasks
from app.services import opportunities as opp_svc
from app.worker import Handler, Worker, build_handlers
from tests.conftest import TEST_DATABASE_URL

EMBED, EXTRACT = TaskKind.EMBED_NOTE, TaskKind.EXTRACT_NOTE
# Relative to now, not fixed dates: the "covered" rule compares a note's text
# time with a task's `created_at`, which is the database's now(). A fixed AFTER
# date is in the future on the day it is written, and the rule then reads every
# task as older than the text it covers.
CUTOVER = datetime.now(UTC) - timedelta(days=30)
AFTER = datetime.now(UTC) - timedelta(days=1)
BEFORE = CUTOVER - timedelta(days=30)
LEASE = timedelta(minutes=10)


@pytest.fixture(scope="session", autouse=True)
def _schema() -> None:
    db_migrate.reset()


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE tasks, field_proposals, chunks, notes, opportunities, companies "
            "RESTART IDENTITY CASCADE"
        )
    yield


# ── builders ─────────────────────────────────────────────────────────────────


def _opportunity() -> int:
    return opp_svc.create_opportunity(OpportunityCreate(company_name="Globex")).id


def _note(
    opportunity_id: int | None = None,
    *,
    changed: datetime | None = AFTER,
    transcript: str = "Them: the role is remote.",
    summary: str | None = None,
) -> int:
    row = db.execute(
        "INSERT INTO notes (opportunity_id, title, ai_summary, transcript, source_updated_at) "
        "VALUES (%s, 'Globex — screen', %s, %s, %s) RETURNING id",
        (opportunity_id, summary, transcript, changed),
    )
    assert row is not None
    return row["id"]


def _derive_extract() -> int:
    return tasks.derive(EXTRACT, proposals.EXTRACTION_OWED, {"cutover": CUTOVER}, max_attempts=3)


def _derive_embed() -> int:
    return tasks.derive(
        EMBED,
        chunks.STALE_PREDICATE,
        {"embedding_version": get_settings().embedding_version},
        max_attempts=3,
    )


def _row(task_id: int) -> dict:
    row = db.query_one("SELECT * FROM tasks WHERE id = %s", (task_id,))
    assert row is not None
    return row


def _expire(task_id: int) -> None:
    """The lease ran out — the worker died, or overran."""
    db.execute("UPDATE tasks SET run_after = now() - interval '1 second' WHERE id = %s", (task_id,))


def _tasks_for(note_id: int, kind: TaskKind) -> list[dict]:
    return db.query("SELECT * FROM tasks WHERE note_id = %s AND kind = %s", (note_id, kind.value))


# ═══════════════════════════════════════════════════════════════════════════
# Derivation — what is owed
# ═══════════════════════════════════════════════════════════════════════════


def test_a_new_note_gets_exactly_one_task_per_kind_however_many_passes_run():
    note = _note(_opportunity())

    for _ in range(3):
        _derive_embed()
        _derive_extract()

    assert len(_tasks_for(note, EMBED)) == 1
    assert len(_tasks_for(note, EXTRACT)) == 1


def test_a_note_from_before_the_cutover_is_never_extracted_but_is_embedded():
    """The cutover keeps notes deliberately left unextracted in Phase E 0b out of
    the queue. Embedding has no cutover — it is free and nobody reviews it."""
    note = _note(_opportunity(), changed=BEFORE)

    assert _derive_extract() == 0
    assert _derive_embed() == 1
    assert _tasks_for(note, EMBED)


def test_extraction_is_not_status_filtered():
    """Anything new is extracted, whatever stage its opportunity is in."""
    opp = _opportunity()
    db.execute("UPDATE opportunities SET status = 'not_selected' WHERE id = %s", (opp,))
    _note(opp)

    assert _derive_extract() == 1


def test_an_unattached_note_is_not_extracted_until_it_is_filed():
    """Extracting an inbox note can only produce NO_TARGET skips, and stamping
    it would stop it ever being read once filed."""
    note = _note(None)
    assert _derive_extract() == 0

    db.execute("UPDATE notes SET opportunity_id = %s WHERE id = %s", (_opportunity(), note))
    assert _derive_extract() == 1


def test_a_note_with_only_a_title_is_not_extracted_yet():
    """A Granola note can exist before its text does; the text arriving moves
    `source_updated_at`, which is what makes it owed."""
    _note(_opportunity(), transcript="")
    assert _derive_extract() == 0


def test_an_extracted_note_is_owed_again_only_when_its_text_moves():
    opp = _opportunity()
    note = _note(opp)
    db.execute(
        "UPDATE notes SET extracted_at = %s, extraction_version = 1 WHERE id = %s",
        (AFTER + timedelta(hours=1), note),
    )
    assert _derive_extract() == 0

    db.execute(
        "UPDATE notes SET source_updated_at = %s WHERE id = %s", (AFTER + timedelta(hours=2), note)
    )
    assert _derive_extract() == 1


def test_a_prompt_version_bump_does_not_queue_the_corpus():
    """Re-extraction after a prompt change is a deliberate `make extract`, not a
    side effect of deploying the new prompt."""
    note = _note(_opportunity())
    db.execute(
        "UPDATE notes SET extracted_at = %s, extraction_version = 0 WHERE id = %s",
        (AFTER + timedelta(hours=1), note),
    )
    assert _derive_extract() == 0


def test_a_note_failed_for_good_is_not_retried_but_an_edit_to_it_is():
    """The failed task covers THAT version of the text. New text is new work."""
    note = _note(_opportunity())
    tasks.derive(EXTRACT, proposals.EXTRACTION_OWED, {"cutover": CUTOVER}, max_attempts=1)
    (claimed,) = tasks.claim(EXTRACT, 1, LEASE)
    tasks.fail(claimed, "RuntimeError: boom")
    assert _row(claimed.id)["status"] == TaskStatus.FAILED

    assert _derive_extract() == 0  # not retried forever

    db.execute(
        "UPDATE notes SET source_updated_at = now() + interval '1 minute' WHERE id = %s", (note,)
    )
    assert _derive_extract() == 1


def test_a_done_task_does_not_block_owed_work():
    """`done` covers nothing — its stamp is the record. When the predicate is
    true again (here: the source text moved after embedding), it is owed."""
    note = _note(_opportunity())
    _derive_embed()
    (claimed,) = tasks.claim(EMBED, 1, LEASE)
    db.execute(
        "UPDATE notes SET embedded_at = %s, embedding_version = %s WHERE id = %s",
        (AFTER + timedelta(hours=1), get_settings().embedding_version, note),
    )
    tasks.complete(claimed)
    assert _derive_embed() == 0

    db.execute(
        "UPDATE notes SET source_updated_at = %s WHERE id = %s", (AFTER + timedelta(hours=2), note)
    )
    assert _derive_embed() == 1


# ═══════════════════════════════════════════════════════════════════════════
# Claiming — once, and on schedule
# ═══════════════════════════════════════════════════════════════════════════


def test_concurrent_claims_never_take_the_same_task():
    for _ in range(24):
        tasks.enqueue(EMBED, _note())
    barrier = threading.Barrier(8)
    claimed: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        for _ in range(4):
            got = tasks.claim(EMBED, 3, LEASE)
            with lock:
                claimed.extend(t.id for t in got)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(claimed) == len(set(claimed)) == 24


def test_a_row_mid_claim_elsewhere_is_skipped_not_waited_on():
    """SKIP LOCKED: without it, this claim would block until the other
    transaction ends."""
    first, second = tasks.enqueue(EMBED, _note()), tasks.enqueue(EMBED)
    assert first and second
    with psycopg.connect(TEST_DATABASE_URL) as other:
        other.execute("SELECT id FROM tasks WHERE id = %s FOR UPDATE", (first.id,))
        got = tasks.claim(EMBED, 10, LEASE)
        other.rollback()

    assert [t.id for t in got] == [second.id]


def test_claiming_arms_the_lease_and_it_doubles_per_attempt():
    task = tasks.enqueue(EMBED, _note())
    assert task
    (first,) = tasks.claim(EMBED, 1, LEASE)
    assert first.status == TaskStatus.RUNNING and first.attempts == 1
    assert first.run_after - first.updated_at == pytest.approx(LEASE, abs=timedelta(seconds=1))

    assert tasks.claim(EMBED, 1, LEASE) == []  # held

    _expire(task.id)
    (second,) = tasks.claim(EMBED, 1, LEASE)
    assert second.attempts == 2
    assert second.run_after - second.updated_at == pytest.approx(
        2 * LEASE, abs=timedelta(seconds=1)
    )


def test_a_caught_failure_is_one_write_and_keeps_its_armed_retry():
    task = tasks.enqueue(EMBED, _note(), max_attempts=2)
    assert task
    (claimed,) = tasks.claim(EMBED, 1, LEASE)

    assert tasks.fail(claimed, "TimeoutError: voyage")
    row = _row(task.id)
    assert row["status"] == TaskStatus.PENDING
    assert row["last_error"] == "TimeoutError: voyage"
    assert row["run_after"] == claimed.run_after  # the retry armed at claim, untouched
    assert tasks.claim(EMBED, 1, LEASE) == []  # not due yet

    _expire(task.id)
    (again,) = tasks.claim(EMBED, 1, LEASE)
    tasks.fail(again, "TimeoutError: voyage")
    assert _row(task.id)["status"] == TaskStatus.FAILED


def test_the_spend_meter_counts_failed_attempts_not_just_finished_tasks():
    """Every claim is a paid call. A failure that goes back to pending, or ends
    in `failed`, still spent money today and must count against the ceiling."""
    retried = tasks.enqueue(EXTRACT, _note(_opportunity()), max_attempts=3)
    exhausted = tasks.enqueue(EXTRACT, _note(_opportunity()), max_attempts=1)
    assert retried and exhausted

    for claimed in tasks.claim(EXTRACT, 2, LEASE):
        tasks.fail(claimed, "APIStatusError: overloaded")
    assert _row(retried.id)["status"] == TaskStatus.PENDING
    assert _row(exhausted.id)["status"] == TaskStatus.FAILED
    assert tasks.started_today(EXTRACT) == 2  # two paid calls, nothing done

    _expire(retried.id)
    (again,) = tasks.claim(EXTRACT, 1, LEASE)
    assert tasks.complete(again)
    assert tasks.started_today(EXTRACT) == 3  # the retry is a third paid call


def test_a_stale_worker_cannot_finish_a_task_someone_else_reclaimed():
    """`attempts` is a fencing token. Without it, the worker that overran its
    lease would mark done a task another worker is still running."""
    task = tasks.enqueue(EMBED, _note())
    assert task
    (mine,) = tasks.claim(EMBED, 1, LEASE)
    _expire(task.id)
    (theirs,) = tasks.claim(EMBED, 1, LEASE)

    assert tasks.complete(mine) is False
    assert _row(task.id)["status"] == TaskStatus.RUNNING
    assert tasks.complete(theirs) is True
    assert _row(task.id)["status"] == TaskStatus.DONE


# ═══════════════════════════════════════════════════════════════════════════
# The worker
# ═══════════════════════════════════════════════════════════════════════════


def _handler(run, *, owed=None, concurrency=1, max_attempts=3, enabled=True, claim_limit=None):
    return Handler(
        run=run,
        owed=owed,
        owed_params={},
        lease=LEASE,
        concurrency=concurrency,
        max_attempts=max_attempts,
        enabled=lambda: enabled,
        claim_limit=claim_limit,
    )


def _worker(handlers: dict[TaskKind, Handler]) -> Worker:
    return Worker(handlers, poll_seconds=0.01, log=lambda _m: None)


def test_the_worker_drains_everything_due_concurrently():
    ran: list[int] = []
    lock = threading.Lock()
    peak = [0, 0]  # current, max

    def run(task: Task) -> None:
        with lock:
            peak[0] += 1
            peak[1] = max(peak[1], peak[0])
        threading.Event().wait(0.05)
        with lock:
            ran.append(task.id)
            peak[0] -= 1

    for _ in range(7):
        tasks.enqueue(EXTRACT, _note())
    _worker({EXTRACT: _handler(run, concurrency=3)}).drain()

    assert sorted(ran) == list(range(1, 8))
    assert peak[1] == 3  # really concurrent, and never past the limit
    assert tasks.counts() == {EXTRACT.value: {TaskStatus.DONE.value: 7}}


def test_a_handler_that_raises_is_recorded_and_retried_not_fatal():
    def run(_task: Task) -> None:
        raise RuntimeError("rate limited")

    task = tasks.enqueue(EXTRACT, _note())
    assert task
    _worker({EXTRACT: _handler(run)}).drain()

    row = _row(task.id)
    assert row["status"] == TaskStatus.PENDING
    assert row["last_error"] == "RuntimeError: rate limited"


def test_a_crash_on_the_final_attempt_lands_failed_without_running_again():
    ran: list[int] = []
    task = tasks.enqueue(EXTRACT, _note(), max_attempts=1)
    assert task
    tasks.claim(EXTRACT, 1, LEASE)  # ...and the worker holding it dies
    _expire(task.id)

    _worker({EXTRACT: _handler(lambda t: ran.append(t.id), max_attempts=1)}).drain()

    row = _row(task.id)
    assert ran == []
    assert row["status"] == TaskStatus.FAILED
    assert "abandoned" in row["last_error"]


def test_the_worker_derives_its_own_work():
    """No enqueue anywhere: a note exists, a pass runs, the note is processed."""
    ran: list[int | None] = []
    note = _note(_opportunity())
    worker = _worker(
        {
            EMBED: Handler(
                run=lambda t: ran.append(t.note_id),
                owed=chunks.STALE_PREDICATE,
                owed_params={"embedding_version": get_settings().embedding_version},
                lease=LEASE,
                concurrency=1,
                max_attempts=3,
                enabled=lambda: True,
            )
        }
    )
    worker.drain()

    assert ran == [note]


def test_a_disabled_handler_neither_derives_nor_claims():
    """A worker without an API key must not burn every task to `failed`."""
    _note(_opportunity())
    task = tasks.enqueue(EXTRACT, _note())
    assert task
    _worker(
        {EXTRACT: _handler(lambda _t: None, owed=proposals.EXTRACTION_OWED, enabled=False)}
    ).drain()

    assert tasks.counts() == {EXTRACT.value: {TaskStatus.PENDING.value: 1}}


def test_over_the_daily_ceiling_nothing_is_claimed_and_work_waits():
    settings = Settings(anthropic_api_key="sk-ant-test", extract_daily_limit=2)
    limit = build_handlers(settings)[EXTRACT].claim_limit
    assert limit is not None

    done = tasks.enqueue(EXTRACT, _note())
    assert done
    (claimed,) = tasks.claim(EXTRACT, 1, LEASE)
    tasks.complete(claimed)
    in_flight = tasks.enqueue(EXTRACT, _note())
    assert in_flight
    tasks.claim(EXTRACT, 1, LEASE)
    waiting = tasks.enqueue(EXTRACT, _note())
    assert waiting

    # one done today + one in flight = the ceiling of 2
    assert limit() == 0
    assert _worker({EXTRACT: _handler(lambda _t: None, claim_limit=limit)}).fill() == 0
    assert _row(waiting.id)["status"] == TaskStatus.PENDING


# ── the loop survives an outage (017_mail_direction_fix.md P1, I3d-0) ───────────

# Port 1 on loopback: nothing listens, so psycopg gets a real "connection
# refused" — the same OperationalError a Postgres restart produced.
REFUSED_URL = "postgresql://test:testpass@127.0.0.1:1/job_copilot_test"


def _embed_worker(ran: list, slept: list, logged: list) -> Worker:
    """A worker whose `derive` hits the database on every turn."""
    return Worker(
        {
            EMBED: Handler(
                run=lambda t: ran.append(t.note_id),
                owed=chunks.STALE_PREDICATE,
                owed_params={"embedding_version": get_settings().embedding_version},
                lease=LEASE,
                concurrency=1,
                max_attempts=3,
                enabled=lambda: True,
            )
        },
        poll_seconds=5,
        log=logged.append,
        sleep=slept.append,
    )


def test_a_refused_connection_backs_off_and_the_loop_resumes(monkeypatch):
    note = _note(_opportunity())
    ran: list[int | None] = []
    slept: list[float] = []
    logged: list[str] = []
    worker = _embed_worker(ran, slept, logged)

    monkeypatch.setattr(get_settings(), "database_url", REFUSED_URL)
    delays = [worker.guarded_step() for _ in range(6)]

    # doubling from the poll interval, capped
    assert delays == [5, 10, 20, 40, 60, 60]
    assert slept == delays
    assert "OperationalError" in logged[0]
    assert ran == []

    monkeypatch.undo()  # the database is back
    slept.clear()
    while not ran:
        assert worker.guarded_step() == 0.0
        assert len(slept) < 5, "never recovered"

    assert ran == [note]  # the deferred derive ran: the turn after an outage still derives
    assert any("recovered after 6" in m for m in logged)


def test_after_recovery_the_next_outage_backs_off_from_the_start(monkeypatch):
    worker = _embed_worker([], [], [])
    monkeypatch.setattr(get_settings(), "database_url", REFUSED_URL)
    worker.guarded_step()
    worker.guarded_step()
    monkeypatch.undo()
    assert worker.guarded_step() == 0.0

    monkeypatch.setattr(get_settings(), "database_url", REFUSED_URL)
    assert worker.guarded_step() == 5


def test_once_mode_stays_fail_fast_on_a_refused_connection(monkeypatch):
    """`--once` is run by hand; an outage there should exit non-zero, not hang."""
    worker = _embed_worker([], [], [])
    monkeypatch.setattr(get_settings(), "database_url", REFUSED_URL)
    with pytest.raises(psycopg.OperationalError):
        worker.drain()
