"""companies become a table; opportunities point at one (or at none)

Revision ID: 0005
Revises: 0004
Create Date: 2026-08-22

Company-level facts — website, blurb, industry — are per-employer, not per-role.
Held as text on `opportunities` they are duplicated across every role at the same
employer and drift the moment one copy is edited. Extraction (Phase B) is about
to start writing exactly these fields, so the table has to exist before there is
data to migrate.

Renaming is the concrete case, and a real workflow rather than a hypothetical:
one employer in this pipeline changed names mid-conversation. With a FK that is
a one-row `UPDATE companies SET name = ...` and every role follows. With
duplicated text it is a find-and-replace that silently misses rows.

`opportunities.company` is DROPPED, not kept as a cache. Two writable copies of
a name is the drift this migration exists to prevent.

── TBD is a display word, not data ──────────────────────────────────────────
Six opportunities are named `TBD`: six *different* unknown employers, waiting on
a recruiter to say who the client is. `INSERT INTO companies SELECT DISTINCT
company` merges them into one row, and the first rename of that row silently
retitles all six.

So an unknown employer is `company_id IS NULL`. The string "TBD" exists only in
the presentation layer (`frontend/src/lib/display.ts`), a `companies` row named
TBD never exists, and clearing a company deletes nothing. This is PRD Amendment
D's lesson again — don't overload a field with a magic value that every future
reader must remember to special-case. Absence of knowledge is NULL.

The placeholder predicate is deliberately tighter than `LIKE 'tbd%'`, which
would swallow a real employer named e.g. "TBDx Labs". Under-matching leaves a
company row to null out by hand; over-matching silently discards a real employer
name. `unknown` / `n/a` match nothing today and are here because they are the
same class of thing.

`kind = 'reference'` rows are excluded: the profile container is named like an
opportunity but is not one, and must not mint a company.

Near-duplicate names (`{Company}` and `{Company} - {POC}`, leftovers from the
Granola folder convention) were resolved BY HAND before this ran. They are not
auto-merged here and never should be: stripping a ` - {suffix}` is a guess, and
real company names in this pipeline contain both hyphens and slashes. The report
at the end of `upgrade()` surfaces any that appear later for a human to resolve;
under-merging costs two minutes, wrongly merging two employers corrupts the
pipeline silently.
"""

from sqlalchemy import text

from alembic import op

# revision identifiers, used by Alembic.
revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

#: Names that mean "no employer yet" rather than naming one. Anchored, so a real
#: company whose name merely STARTS with these letters is not swallowed.
PLACEHOLDER_PREDICATE = r"""
    lower(trim(company)) = 'tbd'
    OR lower(trim(company)) ~ '^tbd\s*[-—–:]'
    OR lower(trim(company)) IN ('unknown', 'n/a', '')
"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE companies (
            id          SERIAL PRIMARY KEY,
            name        TEXT NOT NULL,
            url         TEXT,
            blurb       TEXT,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)

    # A functional unique index rather than the citext extension: it is the exact
    # predicate `find_or_create_company` matches on, so "reuse or create" cannot
    # disagree with what the database enforces. No extension to install either.
    op.execute("CREATE UNIQUE INDEX companies_name_key ON companies (lower(name))")

    op.execute("DROP TRIGGER IF EXISTS companies_set_updated_at ON companies")
    op.execute("""
        CREATE TRIGGER companies_set_updated_at
            BEFORE UPDATE ON companies
            FOR EACH ROW EXECUTE FUNCTION set_updated_at()
    """)

    # ON DELETE SET NULL, not CASCADE: deleting a company must never delete the
    # roles at it. The role survives with an unknown employer — which is exactly
    # what NULL already means here.
    op.execute("""
        ALTER TABLE opportunities
            ADD COLUMN company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL
    """)
    # "Every role at this company" is the query the FK exists to serve.
    op.execute("CREATE INDEX opportunities_company_id_idx ON opportunities (company_id)")

    # One row per distinct name, case-insensitively. DISTINCT ON prefers a row
    # that actually carries a URL so the value survives the column being dropped;
    # no company in this pipeline has two conflicting URLs (measured), and if one
    # ever did, the lower id wins deterministically rather than at random.
    op.execute(f"""
        INSERT INTO companies (name, url)
        SELECT DISTINCT ON (lower(trim(company)))
               trim(company),
               nullif(trim(company_url), '')
        FROM opportunities
        WHERE kind = 'pipeline'
          AND NOT ({PLACEHOLDER_PREDICATE})
        ORDER BY lower(trim(company)),
                 (nullif(trim(company_url), '') IS NULL),  -- URL-bearing row first
                 id
    """)

    op.execute("""
        UPDATE opportunities o
           SET company_id = c.id
          FROM companies c
         WHERE lower(c.name) = lower(trim(o.company))
    """)

    op.execute("ALTER TABLE opportunities DROP COLUMN company")
    op.execute("ALTER TABLE opportunities DROP COLUMN company_url")

    _report_suspected_duplicates()


def _report_suspected_duplicates() -> None:
    """Print employers that look like the same one under two names.

    Printed, never merged — see the module docstring. Output only: nothing here
    is written to disk, because these are real employer and recruiter names.
    """
    rows = (
        op.get_bind()
        .execute(
            text("""
            SELECT a.name AS a, b.name AS b
            FROM companies a
            JOIN companies b
              ON b.id <> a.id
             AND lower(b.name) LIKE lower(a.name) || '%'
            ORDER BY a.name
        """)
        )
        .fetchall()
    )
    if not rows:
        return
    print("\n⚠️  These companies look like the same employer under two names.")
    print("   Repoint the roles by hand and delete the spare — do not assume.")
    for row in rows:
        print(f"     {row.a!r}  ←→  {row.b!r}")
    print()


def downgrade() -> None:
    op.execute("ALTER TABLE opportunities ADD COLUMN company TEXT")
    op.execute("ALTER TABLE opportunities ADD COLUMN company_url TEXT")
    op.execute("""
        UPDATE opportunities o
           SET company = c.name, company_url = c.url
          FROM companies c
         WHERE c.id = o.company_id
    """)
    # `company` was NOT NULL before 0005. Rows with no company (the TBD six, and
    # the reference row) have no name to restore, so the placeholder string comes
    # back — the very magic value this migration removed. Downgrade is lossy by
    # nature here; that is the cost of the string having been overloaded.
    op.execute("UPDATE opportunities SET company = 'TBD' WHERE company IS NULL")
    op.execute("ALTER TABLE opportunities ALTER COLUMN company SET NOT NULL")
    op.execute("DROP INDEX IF EXISTS opportunities_company_id_idx")
    op.execute("ALTER TABLE opportunities DROP COLUMN company_id")
    op.execute("DROP TABLE companies")
