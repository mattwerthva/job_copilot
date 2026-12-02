"""Opportunities, contacts, status history and the funnel.

This module must NOT import any sibling service module.

Every function here owns its own SQL (see `app/db.py` for the helpers). All
writes stamp nothing about provenance: opportunities/contacts are UI-owned in
MVP; provenance lives on `notes` and `emails`.
"""

import re

import psycopg

from app.db import execute, query, query_one, transaction
from app.enums import (
    FIELD_TARGETS,
    PIPELINE_STATUSES,
    TERMINAL_STATUSES,
    OpportunityKind,
    ProposalStatus,
    ProposalTarget,
    Status,
    SuggestionStatus,
)
from app.jdtext import blurb_from_text, looks_like_url
from app.models import (
    CompanyListItem,
    CompanyOut,
    CompanyUpdate,
    ContactCreate,
    ContactOut,
    ContactUpdate,
    FunnelBucket,
    FunnelOut,
    LinkedContactOut,
    MergeCounts,
    OpportunityCreate,
    OpportunityListItem,
    OpportunityMergeResult,
    OpportunityOut,
    OpportunityUpdate,
    StatusChangeOut,
)

# ── opportunities ───────────────────────────────────────────────────────────

#: Columns that carry the joined employer. Prefixed so the opportunity's own
#: columns can be handed to `OpportunityOut(**row)` untouched, exactly as the
#: joined contact's `pc_` columns already are.
_COMPANY_COLUMNS = "co.id AS co_id, co.name AS co_name, co.url AS co_url, co.blurb AS co_blurb"

#: The join every read of an opportunity needs. LEFT, because an unknown
#: employer is a legitimate state, not a missing row.
_COMPANY_JOIN = "LEFT JOIN companies co ON co.id = o.company_id"


def list_opportunities(
    status: Status | None = None,
    include_terminal: bool = False,
    include_reference: bool = False,
) -> list[OpportunityListItem]:
    """Grid rows for `GET /api/opportunities`, newest-updated first.

    Args:
        status: when given, return ONLY this status (a funnel segment click).
            An explicit terminal status here wins over `include_terminal`.
        include_terminal: when False (the default) rows whose status is in
            `enums.TERMINAL_STATUSES` are hidden — PRD §5 "grid default".
        include_reference: when False (the default) `kind='reference'` rows are
            hidden. Those aren't roles — they hold the user's resume, skills and
            talking points — so they must not appear in the pipeline grid or be
            ranked as live opportunities. The Sync screen's attach picker DOES
            pass True: filing a new profile note under a reference opportunity
            is exactly what it's for.

    Each item carries the resolved `primary_contact` plus `note_count` /
    `email_count`, so the grid renders without N+1 requests.
    Ordering: `updated_at DESC, id DESC`.
    """
    where_clauses: list[str] = []
    params: dict = {}

    if status is not None:
        where_clauses.append("o.status = %(status)s")
        params["status"] = status.value
    elif not include_terminal:
        where_clauses.append("o.status != ALL(%(terminal)s)")
        params["terminal"] = [s.value for s in TERMINAL_STATUSES]

    if not include_reference:
        where_clauses.append("o.kind = %(pipeline_kind)s")
        params["pipeline_kind"] = OpportunityKind.PIPELINE.value

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    sql = f"""
        SELECT
            o.*,
            {_COMPANY_COLUMNS},
            c.id AS pc_id,
            c.name AS pc_name,
            c.title AS pc_title,
            c.email AS pc_email,
            c.phone AS pc_phone,
            c.company AS pc_company,
            c.notes AS pc_notes,
            COALESCE(n.note_count, 0) AS note_count,
            COALESCE(e.email_count, 0) AS email_count
        FROM opportunities o
        {_COMPANY_JOIN}
        LEFT JOIN contacts c ON c.id = o.primary_contact_id
        LEFT JOIN (
            SELECT opportunity_id, COUNT(*) AS note_count
            FROM notes
            WHERE opportunity_id IS NOT NULL
            GROUP BY opportunity_id
        ) n ON n.opportunity_id = o.id
        LEFT JOIN (
            SELECT opportunity_id, COUNT(*) AS email_count
            FROM emails
            WHERE opportunity_id IS NOT NULL
            GROUP BY opportunity_id
        ) e ON e.opportunity_id = o.id
        {where_sql}
        ORDER BY o.updated_at DESC, o.id DESC
    """
    rows = query(sql, params)
    return [_row_to_list_item(row) for row in rows]


def _company_from_row(row: dict) -> CompanyOut | None:
    """Pop the `co_`-prefixed join columns off `row`, returning the employer.

    Mutates `row` so what remains is exactly the opportunity's own columns.
    `None` when `company_id` is NULL — an unknown employer, which the frontend
    renders as "TBD". There is no company row named "TBD" (migration 0005).
    """
    company_id = row.pop("co_id", None)
    name = row.pop("co_name", None)
    url = row.pop("co_url", None)
    blurb = row.pop("co_blurb", None)
    if company_id is None:
        return None
    return CompanyOut(id=company_id, name=name, url=url, blurb=blurb)


def _row_to_out(row: dict) -> OpportunityOut:
    """A joined row → `OpportunityOut`, employer resolved."""
    company = _company_from_row(row)
    return OpportunityOut(**row, company=company)


def _row_to_list_item(row: dict) -> OpportunityListItem:
    company = _company_from_row(row)
    primary_contact = None
    if row.get("pc_id") is not None:
        primary_contact = ContactOut(
            id=row["pc_id"],
            name=row["pc_name"],
            title=row["pc_title"],
            email=row["pc_email"],
            phone=row["pc_phone"],
            company=row["pc_company"],
            notes=row["pc_notes"],
        )
    opp_fields = {k: v for k, v in row.items() if not k.startswith("pc_")}
    note_count = opp_fields.pop("note_count")
    email_count = opp_fields.pop("email_count")
    return OpportunityListItem(
        **opp_fields,
        company=company,
        primary_contact=primary_contact,
        note_count=note_count,
        email_count=email_count,
    )


def get_opportunity(opportunity_id: int) -> OpportunityOut | None:
    """One opportunity row, or None if it does not exist.

    This is the plain row. The detail-page payload (contacts + timeline) is
    `services.timeline.get_opportunity_detail`.
    """
    row = query_one(
        f"""
        SELECT o.*, {_COMPANY_COLUMNS}
        FROM opportunities o
        {_COMPANY_JOIN}
        WHERE o.id = %(id)s
        """,
        {"id": opportunity_id},
    )
    if row is None:
        return None
    return _row_to_out(row)


def create_opportunity(payload: OpportunityCreate) -> OpportunityOut:
    """Insert an opportunity and log its initial status.

    Create-with-nothing (PRD §2.4): only `company` is required. In ONE
    transaction, insert the row and append a `status_changes` entry with
    `from_status=NULL, to_status=<payload.status>`, so the timeline starts with
    "created as bookmark".

    Primary POC (PRD Amendment A): if `payload.poc_name` is given, resolve it in
    the SAME transaction via `find_or_create_contact` (case-insensitive reuse),
    link it to the new opportunity and set it as `primary_contact_id`. `poc_name`
    is a convenience field, not a column, so it is popped before the INSERT.
    """
    data = payload.model_dump()
    status = data.pop("status")
    kind = data.pop("kind")
    poc_name = data.pop("poc_name", None)
    company_name = data.pop("company_name", None)

    with transaction() as conn:
        # Resolve the employer in the SAME transaction as the insert, so a failed
        # create never leaves an orphan company behind.
        company = find_or_create_company(conn, company_name)
        cur = conn.execute(
            """
            INSERT INTO opportunities (
                company_id, job_title, jd_url, jd_text, jd_blurb,
                salary, location, work_mode, excitement, status, kind, source, notes
            ) VALUES (
                %(company_id)s, %(job_title)s, %(jd_url)s, %(jd_text)s,
                %(jd_blurb)s, %(salary)s, %(location)s, %(work_mode)s, %(excitement)s,
                %(status)s, %(kind)s, %(source)s, %(notes)s
            )
            RETURNING *
            """,
            {
                **data,
                "status": status,
                "kind": kind,
                "company_id": company["id"] if company else None,
            },
        )
        row = cur.fetchone()
        conn.execute(
            """
            INSERT INTO status_changes (opportunity_id, from_status, to_status)
            VALUES (%(opportunity_id)s, NULL, %(to_status)s)
            """,
            {"opportunity_id": row["id"], "to_status": status},
        )

        if poc_name and poc_name.strip():
            contact = find_or_create_contact(conn, poc_name.strip())
            _link_contact(conn, row["id"], contact["id"])
            conn.execute(
                "UPDATE opportunities SET primary_contact_id = %(cid)s WHERE id = %(id)s",
                {"cid": contact["id"], "id": row["id"]},
            )
            row["primary_contact_id"] = contact["id"]
    return OpportunityOut(**row, company=CompanyOut(**company) if company else None)


def update_opportunity(opportunity_id: int, payload: OpportunityUpdate) -> OpportunityOut | None:
    """Partial update for inline edits. Returns None if the id is unknown.

    Read the payload with `payload.model_dump(exclude_unset=True)` so an absent
    field is left alone while an explicit `null` clears the column.

    Status logging (PRD §6): if `status` is present AND differs from the stored
    value, append a `status_changes` row (`from_status`=old, `to_status`=new) in
    the SAME transaction as the update. An unchanged status logs nothing.
    `updated_at` is maintained by a DB trigger.
    """
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        return get_opportunity(opportunity_id)

    with transaction() as conn:
        cur = conn.execute(
            "SELECT * FROM opportunities WHERE id = %(id)s FOR UPDATE",
            {"id": opportunity_id},
        )
        existing = cur.fetchone()
        if existing is None:
            return None

        # `company_name` is a convenience field, not a column: resolve it to a
        # `company_id` before building the SET clause. An explicit null clears
        # the employer — which creates and deletes nothing, because an unknown
        # employer is the absence of a row, not a row named "TBD".
        if "company_name" in fields:
            company = find_or_create_company(conn, fields.pop("company_name"))
            fields["company_id"] = company["id"] if company else None

        _apply_jd_side_effects(fields, existing)

        # Enum fields need `.value` for psycopg to bind as TEXT.
        params: dict = {}
        for key, value in fields.items():
            if hasattr(value, "value"):
                params[key] = value.value
            else:
                params[key] = value

        set_clause = ", ".join(f"{col} = %({col})s" for col in fields)
        conn.execute(
            f"UPDATE opportunities SET {set_clause} WHERE id = %(id)s",
            {**params, "id": opportunity_id},
        )

        new_status = fields.get("status")
        if new_status is not None:
            new_status_value = new_status.value if hasattr(new_status, "value") else new_status
            if new_status_value != existing["status"]:
                conn.execute(
                    """
                    INSERT INTO status_changes (opportunity_id, from_status, to_status)
                    VALUES (%(opportunity_id)s, %(from_status)s, %(to_status)s)
                    """,
                    {
                        "opportunity_id": opportunity_id,
                        "from_status": existing["status"],
                        "to_status": new_status_value,
                    },
                )

    # Re-read through the join so the response carries the resolved employer,
    # exactly as a GET would. One extra query on an inline edit is cheap; two
    # code paths that disagree about the payload shape are not.
    return get_opportunity(opportunity_id)


def _apply_jd_side_effects(fields: dict, existing: dict) -> None:
    """Fill in the JD fields a human edit implies. Mutates `fields` in place.

    Two rules, both narrow on purpose — an update should not quietly rewrite
    columns the user did not mention beyond what their edit obviously means.

    1. **Setting JD text fills an empty blurb.** Only when the blurb is empty and
       the caller is not setting one itself. The derived value is a placeholder
       (`jdtext.blurb_from_text`): the first paragraph, not a summary. Real
       summarisation is Phase B.

    2. **A URL-shaped blurb is misfiled data, moved on first JD edit.** Three of
       the four populated blurbs in the real database are bare URLs, put there
       before `jd_url` existed. When one is found and `jd_url` is empty, the URL
       moves to `jd_url` and the blurb clears. If `jd_url` is already set, the
       blurb is only cleared when it duplicates it — a *different* URL is
       information, and discarding it would be a silent loss.
    """
    touches_jd = any(key.startswith("jd_") for key in fields)
    if not touches_jd:
        return

    # Whether the CALLER set a blurb, captured before the repair below can set
    # one itself. A human's words always outrank a derived placeholder.
    blurb_is_the_users = "jd_blurb" in fields

    stored_blurb = existing.get("jd_blurb")
    if looks_like_url(stored_blurb) and not blurb_is_the_users:
        stored_url = (existing.get("jd_url") or "").strip()
        incoming_url = (fields.get("jd_url") or "").strip()
        target_url = incoming_url or stored_url
        blurb_url = (stored_blurb or "").strip()
        if not target_url:
            fields["jd_url"] = blurb_url
            fields["jd_blurb"] = None
        elif target_url == blurb_url:
            fields["jd_blurb"] = None

    # What the blurb will actually be once this update lands — which accounts for
    # the repair above having just cleared a misfiled one.
    blurb_after = fields["jd_blurb"] if "jd_blurb" in fields else existing.get("jd_blurb")
    new_text = fields.get("jd_text")
    if new_text and not blurb_is_the_users and not (blurb_after or "").strip():
        fields["jd_blurb"] = blurb_from_text(new_text)


def delete_opportunity(opportunity_id: int) -> bool:
    """Delete an opportunity. True if a row was removed.

    Contacts, notes, emails and status_changes cascade (schema.sql). Note that
    attached Granola notes are DELETED, not returned to the inbox — deleting an
    opportunity is a real delete.
    """
    row = execute(
        "DELETE FROM opportunities WHERE id = %(id)s RETURNING id", {"id": opportunity_id}
    )
    return row is not None


# ── merge (requirements/018_opportunity_merge.md §3) ────────────────────────────


class MergeRefused(ValueError):
    """The two rows must not be merged: the same row, or different kinds."""


class MergeTargetMissing(LookupError):
    def __init__(self, opportunity_id: int) -> None:
        super().__init__(f"opportunity {opportunity_id} not found")
        self.opportunity_id = opportunity_id


#: Keeper columns filled from the duplicate when the keeper's is empty (NULL or
#: blank) — the ingest fill-when-empty policy: never overwrite what is there.
#: `notes` is appended instead (below); `status`, `kind` and the timestamps are
#: the keeper's by definition.
_MERGE_FILL_COLUMNS = (
    "company_id",
    "job_title",
    "jd_url",
    "jd_text",
    "jd_blurb",
    "salary",
    "location",
    "work_mode",
    "excitement",
    "source",
    "primary_contact_id",
    # Fills the Sync inbox's folder mapping: the next note from the duplicate's
    # Granola folder matches the keeper.
    "external_folder_id",
)

#: Child tables with nothing to reconcile: every row moves as it is.
_REPOINT_TABLES = ("notes", "emails", "chunks", "status_changes", "briefs")

#: `current_value` re-read for each pending opportunity-targeted proposal, as
#: `proposals._current_value` would: the column as text, blank folded to NULL.
#: Built from `FIELD_TARGETS`, so a new extractable field is covered here too.
_PROPOSAL_CURRENT_VALUE = (
    "NULLIF(btrim(CASE p.field "
    + " ".join(
        f"WHEN '{field.value}' THEN o.{column}::text"
        for field, (target, column) in FIELD_TARGETS.items()
        if target is ProposalTarget.OPPORTUNITY
    )
    + " END), '')"
)


def _is_empty(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def merge_opportunity(
    keeper_id: int, duplicate_id: int, *, dry_run: bool = False
) -> OpportunityMergeResult:
    """Fold `duplicate_id` into `keeper_id` and delete the duplicate, atomically.

    Every child row is re-pointed BEFORE the delete, so its ON DELETE CASCADE
    finds nothing left to take. `dry_run` runs exactly this and rolls back, so a
    preview cannot drift from the real thing.

    Raises `MergeTargetMissing` if either row does not exist, `MergeRefused` if
    they are the same row or of different kinds (a `reference` row is not a role).
    """
    if keeper_id == duplicate_id:
        raise MergeRefused("an opportunity cannot be merged into itself")

    ids = {"k": keeper_id, "d": duplicate_id}
    result: OpportunityMergeResult | None = None
    with transaction() as conn:
        # Lock both, in id order so two concurrent merges cannot deadlock. The
        # lock on the duplicate also blocks a mail sync from attaching a new row
        # to it mid-merge (an FK insert needs a lock FOR UPDATE excludes) —
        # mail that would otherwise land after the re-point and be cascaded away.
        rows = {
            r["id"]: r
            for r in conn.execute(
                "SELECT * FROM opportunities WHERE id IN (%(k)s, %(d)s) ORDER BY id FOR UPDATE",
                ids,
            )
        }
        for oid in (keeper_id, duplicate_id):
            if oid not in rows:
                raise MergeTargetMissing(oid)
        keeper, dup = rows[keeper_id], rows[duplicate_id]
        if keeper["kind"] != dup["kind"]:
            raise MergeRefused(
                f"cannot merge a {dup['kind']} opportunity into a {keeper['kind']} one"
            )
        duplicate_before = _read_one(conn, duplicate_id)

        # ── scalar fields: the keeper wins; empty keeper fields are filled ──
        fill = {
            c: dup[c] for c in _MERGE_FILL_COLUMNS if _is_empty(keeper[c]) and not _is_empty(dup[c])
        }
        if not _is_empty(dup["notes"]):
            fill["notes"] = (
                dup["notes"]
                if _is_empty(keeper["notes"])
                else f"{keeper['notes'].rstrip()}\n\nMerged from #{duplicate_id}:\n{dup['notes']}"
            )
        if fill:
            set_clause = ", ".join(f"{col} = %({col})s" for col in fill)
            conn.execute(f"UPDATE opportunities SET {set_clause} WHERE id = %(k)s", {**fill, **ids})

        # ── child tables ──
        moved: dict[str, int] = {}
        for table in _REPOINT_TABLES:
            moved[table] = conn.execute(
                f"UPDATE {table} SET opportunity_id = %(k)s WHERE opportunity_id = %(d)s", ids
            ).rowcount

        moved["contacts"] = conn.execute(
            """
            INSERT INTO opportunity_contacts (opportunity_id, contact_id)
            SELECT %(k)s, contact_id FROM opportunity_contacts WHERE opportunity_id = %(d)s
            ON CONFLICT DO NOTHING
            """,
            ids,
        ).rowcount
        conn.execute("DELETE FROM opportunity_contacts WHERE opportunity_id = %(d)s", ids)

        # `accept` writes to `target_id`, not `opportunity_id`: an
        # opportunity-targeted proposal left pointing at the duplicate would
        # raise ProposalTargetMissing once it is deleted. Company targets stay.
        moved["field_proposals"] = conn.execute(
            """
            UPDATE field_proposals
            SET opportunity_id = %(k)s,
                target_id = CASE WHEN target = %(opp)s AND target_id = %(d)s
                                 THEN %(k)s ELSE target_id END
            WHERE opportunity_id = %(d)s
            """,
            {**ids, "opp": ProposalTarget.OPPORTUNITY.value},
        ).rowcount
        # Every pending proposal now on the keeper — its own included — was
        # priced against fields this merge may have just filled. Refreshed, not
        # dropped: two conflicting job_title proposals are for the human to see.
        conn.execute(
            f"""
            UPDATE field_proposals p
            SET current_value = {_PROPOSAL_CURRENT_VALUE}
            FROM opportunities o
            WHERE o.id = %(k)s AND p.opportunity_id = %(k)s
              AND p.status = %(pending)s AND p.target = %(opp)s
            """,
            {
                **ids,
                "pending": ProposalStatus.PENDING.value,
                "opp": ProposalTarget.OPPORTUNITY.value,
            },
        )

        # One pending suggestion per (opportunity, dedup_key) is a unique index.
        # Where both rows hold the same open suggestion the keeper's stands.
        dismissed = conn.execute(
            """
            UPDATE agent_suggestions s
            SET status = %(dismissed)s, resolved_at = now()
            WHERE s.opportunity_id = %(d)s AND s.status = %(pending)s
              AND EXISTS (
                SELECT 1 FROM agent_suggestions k
                WHERE k.opportunity_id = %(k)s AND k.status = %(pending)s
                  AND k.dedup_key = s.dedup_key
              )
            """,
            {
                **ids,
                "pending": SuggestionStatus.PENDING.value,
                "dismissed": SuggestionStatus.DISMISSED.value,
            },
        ).rowcount
        moved["agent_suggestions"] = conn.execute(
            "UPDATE agent_suggestions SET opportunity_id = %(k)s WHERE opportunity_id = %(d)s",
            ids,
        ).rowcount

        conn.execute("DELETE FROM opportunities WHERE id = %(d)s", ids)

        result = OpportunityMergeResult(
            dry_run=dry_run,
            keeper=_read_one(conn, keeper_id),
            duplicate=duplicate_before,
            moved=MergeCounts(**moved),
            filled_fields=list(fill),
            suggestions_dismissed=dismissed,
        )
        if dry_run:
            # Leaves the `with` cleanly: the transaction rolls back and nothing
            # was written. The result was read inside it, so it shows the merge.
            raise psycopg.Rollback()
    assert result is not None
    return result


def _read_one(conn, opportunity_id: int) -> OpportunityOut:
    """`get_opportunity`'s read, on `conn` — so it sees the uncommitted merge."""
    row = conn.execute(
        f"""
        SELECT o.*, {_COMPANY_COLUMNS}
        FROM opportunities o
        {_COMPANY_JOIN}
        WHERE o.id = %(id)s
        """,
        {"id": opportunity_id},
    ).fetchone()
    return _row_to_out(row)


# ── companies ───────────────────────────────────────────────────────────────


def list_companies() -> list[CompanyListItem]:
    """Every employer, `name ASC`, each with its role count.

    Backs the company typeahead (`GET /api/companies`). The count is what makes
    a rename honest: the UI can say "rename Globex (3 roles)" so the blast radius
    is visible before the click rather than discovered after it.
    """
    rows = query(
        """
        SELECT c.*, COALESCE(o.opportunity_count, 0) AS opportunity_count
        FROM companies c
        LEFT JOIN (
            SELECT company_id, COUNT(*) AS opportunity_count
            FROM opportunities
            WHERE company_id IS NOT NULL
            GROUP BY company_id
        ) o ON o.company_id = c.id
        ORDER BY lower(c.name) ASC, c.id ASC
        """
    )
    return [CompanyListItem(**row) for row in rows]


def get_company(company_id: int) -> CompanyOut | None:
    """One company row, or None."""
    row = query_one("SELECT * FROM companies WHERE id = %(id)s", {"id": company_id})
    if row is None:
        return None
    return CompanyOut(**row)


def update_company(company_id: int, payload: CompanyUpdate) -> CompanyOut | None:
    """Partial update — this is the rename path. None if the id is unknown.

    Renaming here changes ONE row, and every role at that employer follows,
    because they hold a foreign key rather than a copy of the string. That is
    the entire reason `companies` exists as a table: one employer in this
    pipeline changed names mid-conversation, and a find-and-replace over
    duplicated text silently misses rows.

    Repointing a single role at a different employer is a different intent and
    lives elsewhere — `update_opportunity` with `company_name`.
    """
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        return get_company(company_id)

    set_clause = ", ".join(f"{col} = %({col})s" for col in fields)
    row = execute(
        f"UPDATE companies SET {set_clause} WHERE id = %(id)s RETURNING *",
        {**fields, "id": company_id},
    )
    if row is None:
        return None
    return CompanyOut(**row)


#: Names that mean "no employer yet" rather than naming one. The live twin of
#: migration 0005's backfill predicate — that one is frozen history, this one
#: guards every write from here on, so a company named "TBD" can never appear no
#: matter who types it. Anchored, so a real employer whose name merely STARTS
#: with these letters is not swallowed.
_PLACEHOLDER_COMPANY = re.compile(r"^(?:tbd\s*[-—–:].*|tbd|unknown|n/a)$", re.IGNORECASE)


def is_placeholder_company(name: str | None) -> bool:
    """True when this string means "employer unknown" rather than naming one."""
    return name is None or not name.strip() or bool(_PLACEHOLDER_COMPANY.match(name.strip()))


def find_or_create_company(conn, name: str | None) -> dict | None:
    """Resolve an employer by name within an open transaction; return the row.

    Returns **None** for a blank, absent, or PLACEHOLDER name ("TBD", "TBD — via
    a recruiter", "unknown"). An unknown employer is the absence of a company,
    not a company named "TBD" — six separate rows in this pipeline are waiting on
    a recruiter to name their client, and they are six *different* unknowns.
    Merging them behind one placeholder row would mean the first rename silently
    retitles all six (migration 0005).

    Rejecting placeholders HERE, not only in the migration, is what makes that
    permanent: the backfill cleaned up history, this keeps the rule true for
    every write that follows. Typing "TBD" into the company field clears the
    employer; it does not invent one.

    Case-insensitive reuse, mirroring `find_or_create_contact`: an existing
    employer is returned UNCHANGED — never clobbered with details from a bare
    mention — and only an unmatched name inserts. So "change TBD to Globex"
    lands on the existing Globex row if there is one.

    The match predicate is `lower(name)`, which is exactly the expression behind
    the unique index (migration 0005), so "reuse or create" cannot disagree with
    what the database enforces.

    Takes an open `conn` rather than opening its own transaction, so the caller
    can resolve the employer atomically alongside the opportunity write.
    """
    if is_placeholder_company(name):
        return None
    name = name.strip()

    existing = conn.execute(
        "SELECT * FROM companies WHERE lower(name) = lower(%(name)s) LIMIT 1",
        {"name": name},
    ).fetchone()
    if existing is not None:
        return existing

    return conn.execute(
        "INSERT INTO companies (name) VALUES (%(name)s) RETURNING *",
        {"name": name},
    ).fetchone()


# ── contacts ────────────────────────────────────────────────────────────────


def list_contacts(opportunity_id: int) -> list[LinkedContactOut]:
    """All contacts linked to an opportunity (via the join table), `id ASC`,
    each with the number of opportunities that person is linked to."""
    rows = query(
        """
        SELECT c.*,
               (SELECT count(*) FROM opportunity_contacts x WHERE x.contact_id = c.id)
                 AS opportunity_count
        FROM contacts c
        JOIN opportunity_contacts oc ON oc.contact_id = c.id
        WHERE oc.opportunity_id = %(id)s
        ORDER BY c.id ASC
        """,
        {"id": opportunity_id},
    )
    return [LinkedContactOut(**row) for row in rows]


def list_all_contacts() -> list[ContactOut]:
    """Every person in the address book, `name ASC`.

    Backs the POC typeahead (`GET /api/contacts`): the Add-Opportunity and
    contacts UIs fetch this to offer "reuse existing POC" as you type.
    """
    rows = query("SELECT * FROM contacts ORDER BY lower(name) ASC, id ASC")
    return [ContactOut(**row) for row in rows]


def get_contact(contact_id: int) -> ContactOut | None:
    """One contact row, or None."""
    row = query_one("SELECT * FROM contacts WHERE id = %(id)s", {"id": contact_id})
    if row is None:
        return None
    return ContactOut(**row)


def find_or_create_contact(
    conn,
    name: str,
    *,
    title: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    company: str | None = None,
    notes: str | None = None,
) -> dict:
    """Resolve a POC by name within an open transaction; return the contact row.

    Case-insensitive reuse: if a person with this name already exists, return
    them UNCHANGED (we never clobber their details from a bare mention). Only
    when there is no match do we insert a new person with the given fields.

    This is the single seam every ingest path shares — manual create, the future
    Granola note→opportunity flow, and AI extraction — so "associate existing or
    add new" lives in exactly one place. Name-only matching is crude entity
    resolution; a future revision can strengthen it to match on email too.

    Takes an open `conn` (not its own transaction) so the caller can resolve the
    POC atomically alongside the opportunity insert.
    """
    existing = conn.execute(
        "SELECT * FROM contacts WHERE lower(name) = lower(%(name)s) ORDER BY id ASC LIMIT 1",
        {"name": name},
    ).fetchone()
    if existing is not None:
        return existing

    return conn.execute(
        """
        INSERT INTO contacts (name, title, email, phone, company, notes)
        VALUES (%(name)s, %(title)s, %(email)s, %(phone)s, %(company)s, %(notes)s)
        RETURNING *
        """,
        {
            "name": name,
            "title": title,
            "email": email,
            "phone": phone,
            "company": company,
            "notes": notes,
        },
    ).fetchone()


def _link_contact(conn, opportunity_id: int, contact_id: int) -> None:
    """Ensure an opportunity↔contact link exists (idempotent)."""
    conn.execute(
        """
        INSERT INTO opportunity_contacts (opportunity_id, contact_id)
        VALUES (%(oid)s, %(cid)s)
        ON CONFLICT DO NOTHING
        """,
        {"oid": opportunity_id, "cid": contact_id},
    )


def create_contact(opportunity_id: int, payload: ContactCreate) -> ContactOut | None:
    """Add a contact to an opportunity. Returns None if the opportunity is unknown.

    Contacts are shared people now: a person matching `payload.name`
    (case-insensitive) is reused rather than duplicated; otherwise a new person is
    created with the full payload. Either way we ensure the join-table link.

    `payload.is_primary` is NOT a column: when true, also set
    `opportunities.primary_contact_id`. Additionally, if the opportunity has no
    primary yet, the first contact linked becomes primary automatically
    (recruiter-first reality, PRD §3).
    """
    with transaction() as conn:
        cur = conn.execute(
            "SELECT id, primary_contact_id FROM opportunities WHERE id = %(id)s FOR UPDATE",
            {"id": opportunity_id},
        )
        opp = cur.fetchone()
        if opp is None:
            return None

        row = find_or_create_contact(
            conn,
            payload.name,
            title=payload.title,
            email=payload.email,
            phone=payload.phone,
            company=payload.company,
            notes=payload.notes,
        )
        _link_contact(conn, opportunity_id, row["id"])

        should_set_primary = payload.is_primary or opp["primary_contact_id"] is None
        if should_set_primary:
            conn.execute(
                "UPDATE opportunities SET primary_contact_id = %(cid)s WHERE id = %(id)s",
                {"cid": row["id"], "id": opportunity_id},
            )

    return ContactOut(**row)


def unlink_contact(opportunity_id: int, contact_id: int) -> bool:
    """Remove a person from one opportunity. True if they were linked.

    The person stays in the address book and on their other opportunities;
    deleting them everywhere is `delete_contact`. If they were this
    opportunity's primary POC, it is left with none rather than promoting
    someone: who fronts a role is the owner's call. Notes and emails that
    name them keep the reference, since they record who was actually there.
    The mail rules read the link table, so the person's address and name stop
    routing mail here on the next sync.
    """
    with transaction() as conn:
        removed = conn.execute(
            """
            DELETE FROM opportunity_contacts
            WHERE opportunity_id = %(oid)s AND contact_id = %(cid)s
            RETURNING contact_id
            """,
            {"oid": opportunity_id, "cid": contact_id},
        ).fetchone()
        if removed is None:
            return False
        conn.execute(
            """
            UPDATE opportunities SET primary_contact_id = NULL
            WHERE id = %(oid)s AND primary_contact_id = %(cid)s
            """,
            {"oid": opportunity_id, "cid": contact_id},
        )
    return True


def update_contact(contact_id: int, payload: ContactUpdate) -> ContactOut | None:
    """Partial update of a person's details (`exclude_unset=True`). None if unknown.

    Edits the shared person, so it affects every opportunity they front. Setting
    the primary POC is opportunity-scoped and lives on the opportunity now
    (`PATCH /api/opportunities/{id}` with `primary_contact_id`), not here.
    """
    fields = payload.model_dump(exclude_unset=True)

    with transaction() as conn:
        cur = conn.execute(
            "SELECT * FROM contacts WHERE id = %(id)s FOR UPDATE", {"id": contact_id}
        )
        existing = cur.fetchone()
        if existing is None:
            return None

        row = existing
        if fields:
            set_clause = ", ".join(f"{col} = %({col})s" for col in fields)
            cur = conn.execute(
                f"UPDATE contacts SET {set_clause} WHERE id = %(id)s RETURNING *",
                {**fields, "id": contact_id},
            )
            row = cur.fetchone()

    return ContactOut(**row)


def delete_contact(contact_id: int) -> bool:
    """Delete a contact. True if a row was removed.

    The FK is ON DELETE SET NULL, so an opportunity pointing at it and any note
    or email referencing it simply lose the reference.
    """
    row = execute("DELETE FROM contacts WHERE id = %(id)s RETURNING id", {"id": contact_id})
    return row is not None


# ── status history ──────────────────────────────────────────────────────────


def log_status_change(
    opportunity_id: int,
    from_status: Status | None,
    to_status: Status,
) -> StatusChangeOut:
    """Append one status-history row.

    Called by `create_opportunity` and `update_opportunity`. Exposed so future
    writers (LLM extractor, email sync) can log transitions through the same
    service seam instead of writing SQL.
    """
    row = execute(
        """
        INSERT INTO status_changes (opportunity_id, from_status, to_status)
        VALUES (%(opportunity_id)s, %(from_status)s, %(to_status)s)
        RETURNING *
        """,
        {
            "opportunity_id": opportunity_id,
            "from_status": from_status.value if from_status is not None else None,
            "to_status": to_status.value,
        },
    )
    return StatusChangeOut(**row)


def list_status_changes(opportunity_id: int) -> list[StatusChangeOut]:
    """Full status history for an opportunity, `changed_at DESC, id DESC`.

    Consumed by `services.timeline.build_timeline`.
    """
    rows = query(
        """
        SELECT * FROM status_changes
        WHERE opportunity_id = %(id)s
        ORDER BY changed_at DESC, id DESC
        """,
        {"id": opportunity_id},
    )
    return [StatusChangeOut(**row) for row in rows]


# ── funnel ──────────────────────────────────────────────────────────────────


def funnel_counts() -> FunnelOut:
    """Counts per status for `GET /api/funnel` (PRD §5, §7A).

    Both lists are ZERO-FILLED and pre-ordered: `pipeline` follows
    `enums.PIPELINE_STATUSES`, `other` follows `enums.TERMINAL_STATUSES`. The UI
    renders them in the given order without sorting or filling gaps.
    """
    # `kind='reference'` rows (resume, skills, talking points) are not roles and
    # must never appear in a funnel count.
    rows = query(
        "SELECT status, COUNT(*) AS count FROM opportunities "
        "WHERE kind = %(pipeline_kind)s GROUP BY status",
        {"pipeline_kind": OpportunityKind.PIPELINE.value},
    )
    counts = {row["status"]: row["count"] for row in rows}

    pipeline = [FunnelBucket(status=s, count=counts.get(s.value, 0)) for s in PIPELINE_STATUSES]
    other = [FunnelBucket(status=s, count=counts.get(s.value, 0)) for s in TERMINAL_STATUSES]

    pipeline_total = sum(b.count for b in pipeline)
    other_total = sum(b.count for b in other)

    return FunnelOut(
        pipeline=pipeline,
        other=other,
        pipeline_total=pipeline_total,
        other_total=other_total,
        total=pipeline_total + other_total,
    )
