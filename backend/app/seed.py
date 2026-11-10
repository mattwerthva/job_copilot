"""Fixture data for a DISPOSABLE database — never for one holding real data.

    cd backend
    DATABASE_URL=postgresql://test:testpass@localhost:5436/job_copilot_test \\
        uv run python -m app.seed           # migrate + insert fixture
    ... uv run python -m app.seed --reset   # drop every table first

⚠️ **This refuses to run against `job_copilot`.** The target database name must
end in `_test` (`app.dbsafety`). That is not a suggestion or a default — there
is no flag to override it.

Why the hard stop: this file used to be documented as step 2 of local setup,
back when `job_copilot` was genuinely a scratch database. It is now the only
copy of months of real job-search data — 40 opportunities, 55 hand-attached
meetings, contacts, statuses — none of which is recoverable from Granola.
Plain `python -m app.seed` injected fake rows into it (an "Acme Robotics"
opportunity and two invented meetings had to be cleaned out), and `--reset`
would have dropped every table. Same class of trap as the deleted
`apply_schema.py`, with far worse consequences.

DEV TOOL ONLY. This writes raw SQL on purpose: it must work before any Wave-1
service is implemented, so frontend agents have real data to build against on
day one. Production/business writes always go through `app/services/*`.

What it creates:
  * 3 opportunities across the pipeline (one create-with-nothing placeholder)
  * contacts, incl. a primary recruiter
  * a manual note, a Granola-sourced meeting, a manual email
  * status history consistent with each opportunity's current status
  * 1 UNASSIGNED Granola meeting → the Sync inbox has something in it
"""

import json
import sys
from datetime import UTC, datetime, timedelta

from app import db_migrate, dbsafety
from app.config import get_settings
from app.db import get_conn

NOW = datetime.now(UTC)


def _days_ago(n: int) -> datetime:
    return NOW - timedelta(days=n)


def seed() -> None:
    with get_conn() as conn:
        # Idempotent: re-running replaces the fixture instead of duplicating it
        # (and instead of blowing up on the (source, external_id) unique index).
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, opportunity_contacts, notes, "
            "emails, status_changes, sync_state RESTART IDENTITY CASCADE"
        )

        # ── 1. Acme — mid-pipeline, fully enriched ──────────────────────────
        # The employer is its own row now (migration 0005): url and blurb are
        # per-company facts, so every role at Acme shares one copy of them.
        acme_co = conn.execute(
            """INSERT INTO companies (name, url, blurb) VALUES (%s,%s,%s) RETURNING id""",
            (
                "Acme Robotics",
                "https://acme.example.com",
                "Warehouse robotics, Series C, ~400 people.",
            ),
        ).fetchone()["id"]
        acme = conn.execute(
            """
            INSERT INTO opportunities
                (company_id, job_title, jd_url, jd_blurb, jd_text, salary,
                 location, work_mode, excitement, status, source, notes, created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING id
            """,
            (
                acme_co,
                "Staff Backend Engineer",
                "https://acme.example.com/jobs/staff-be",
                "Platform team, Python + Postgres, heavy autonomy.",
                "We are looking for a Staff Backend Engineer to own our ingestion "
                "platform. Python, FastAPI, Postgres, event-driven services.",
                "$210k–$240k base + equity",
                "Boston, MA",
                "hybrid",
                5,
                "interviewing",
                "recruiter",
                "Strong signal from the screen. Loop scheduled.",
                _days_ago(21),
            ),
        ).fetchone()["id"]

        jordan = conn.execute(
            """INSERT INTO contacts (name, title, email, phone, company, notes)
               VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
            (
                "Jordan Ellis",
                "recruiter",
                "jordan@acme.example.com",
                "+1-617-555-0134",
                "Acme Robotics",
                "Found me on LinkedIn.",
            ),
        ).fetchone()["id"]
        dev = conn.execute(
            """INSERT INTO contacts (name, title, email, company)
               VALUES (%s,%s,%s,%s) RETURNING id""",
            ("Dev Kapoor", "hiring_manager", "dev@acme.example.com", "Acme Robotics"),
        ).fetchone()["id"]
        # Link both people to Acme (many-to-many), and mark Jordan primary.
        conn.execute(
            "INSERT INTO opportunity_contacts (opportunity_id, contact_id) VALUES (%s,%s),(%s,%s)",
            (acme, jordan, acme, dev),
        )
        conn.execute("UPDATE opportunities SET primary_contact_id=%s WHERE id=%s", (jordan, acme))

        for frm, to, when in [
            (None, "bookmark", _days_ago(21)),
            ("bookmark", "applied", _days_ago(18)),
            ("applied", "screening", _days_ago(16)),
            ("screening", "interviewing", _days_ago(6)),
        ]:
            conn.execute(
                """INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at)
                   VALUES (%s,%s,%s,%s)""",
                (acme, frm, to, when),
            )

        conn.execute(
            """INSERT INTO notes
                   (opportunity_id, kind, contact_id, title, body, occurred_at, source)
               VALUES (%s,'note',%s,%s,%s,%s,'manual')""",
            (
                acme,
                jordan,
                "Recruiter ping",
                "Jordan reached out on LinkedIn about a staff backend role. Asked for "
                "comp range before scheduling.",
                _days_ago(21),
            ),
        )
        conn.execute(
            """INSERT INTO notes
                   (opportunity_id, kind, contact_id, title, ai_summary, body, occurred_at,
                    meeting_type, attendees, transcript, source, external_id, source_updated_at)
               VALUES (%s,'meeting',%s,%s,%s,%s,%s,'zoom',%s,%s,'granola',%s,%s)""",
            (
                acme,
                jordan,
                "Acme — recruiter screen",
                "Screen went well. Team is 8 engineers, platform-focused. Next step is "
                "a system-design loop.",
                "Discussed background, ingestion platform work, comp expectations.",
                _days_ago(14),
                json.dumps(
                    [
                        {"name": "Jordan Ellis", "email": "jordan@acme.example.com"},
                        {"name": "Matt Werth", "email": "matt@example.com"},
                    ]
                ),
                "Jordan: thanks for making time...\nMatt: happy to be here...",
                "granola-doc-acme-screen-001",
                _days_ago(14),
            ),
        )
        conn.execute(
            """INSERT INTO emails
                   (opportunity_id, contact_id, from_addr, subject, body, notes, occurred_at,
                    source)
               VALUES (%s,%s,%s,%s,%s,%s,%s,'manual')""",
            (
                acme,
                jordan,
                "jordan@acme.example.com",
                "Next steps — system design loop",
                "Great feedback from the screen. Proposing three slots next week.",
                "Replied same day with Tue/Thu availability.",
                _days_ago(5),
            ),
        )

        # ── 2. Create-with-nothing placeholder (PRD §2.4) ───────────────────
        # An unknown employer is `company_id IS NULL` — NOT a company named
        # "TBD" (migration 0005). The POC is what identifies the row, and the UI
        # renders it "TBD - Jordan Ellis".
        tbd = conn.execute(
            """INSERT INTO opportunities (company_id, status, source, created_at)
               VALUES (NULL,'bookmark','inbound',%s) RETURNING id""",
            (_days_ago(2),),
        ).fetchone()["id"]
        conn.execute("UPDATE opportunities SET primary_contact_id=%s WHERE id=%s", (jordan, tbd))
        conn.execute(
            """INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at)
               VALUES (%s,NULL,'bookmark',%s)""",
            (tbd, _days_ago(2)),
        )

        # ── 3. A parked one, so the funnel's "other" bucket is non-empty ────
        northwind_co = conn.execute(
            "INSERT INTO companies (name) VALUES (%s) RETURNING id",
            ("Northwind Data",),
        ).fetchone()["id"]
        parked = conn.execute(
            """INSERT INTO opportunities
                   (company_id, job_title, salary, location, work_mode, excitement, status,
                    source, notes, created_at)
               VALUES (%s,%s,%s,%s,'remote',2,'not_selected','job_board',%s,%s) RETURNING id""",
            (
                northwind_co,
                "Senior Platform Engineer",
                "$185k",
                "Remote (US)",
                "Passed after the take-home. Not a great domain fit anyway.",
                _days_ago(45),
            ),
        ).fetchone()["id"]
        for frm, to, when in [
            (None, "bookmark", _days_ago(45)),
            ("bookmark", "screening", _days_ago(40)),
            ("screening", "not_selected", _days_ago(30)),
        ]:
            conn.execute(
                """INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at)
                   VALUES (%s,%s,%s,%s)""",
                (parked, frm, to, when),
            )

        # ── 4. An UNASSIGNED Granola meeting → the Sync inbox ───────────────
        conn.execute(
            """INSERT INTO notes
                   (opportunity_id, kind, title, ai_summary, occurred_at, meeting_type,
                    attendees, transcript, source, external_id, source_updated_at)
               VALUES (NULL,'meeting',%s,%s,%s,'zoom',%s,%s,'granola',%s,%s)""",
            (
                "Intro call — Helix Systems",
                "Intro chat about a senior backend role on the payments team.",
                _days_ago(1),
                json.dumps([{"name": "Sam Ortiz", "email": "sam@helix.example.com"}]),
                "Sam: we're growing the payments team...",
                "granola-doc-helix-intro-002",
                _days_ago(1),
            ),
        )

        # NO `sync_state` cursor is planted here. Seeding one (it used to be
        # "yesterday", to save the first sync a 30-day re-scan) meant
        # `get_last_synced_at()` was never null, so the first *real* sync was
        # never treated as a first sync — it started from a cursor covering a
        # workspace it had never actually read, and every note older than a day
        # was skipped. Leaving the table empty is what makes the initial
        # lookback window fire.

    print("  seeded 3 opportunities, 2 contacts, 3 notes (1 unassigned), 1 email")


def main() -> None:
    # FIRST statement, before any connection is opened, so a mistake fails with
    # a clear message rather than a partial write.
    dbsafety.require_disposable(get_settings().database_url, "seed fixture data into")

    reset = "--reset" in sys.argv
    if reset:
        db_migrate.reset()
    else:
        db_migrate.upgrade_head()
    seed()
    print("Done. Try: curl http://localhost:8002/api/health")


if __name__ == "__main__":
    main()
