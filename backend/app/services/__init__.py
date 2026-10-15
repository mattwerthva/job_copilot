"""Service layer — the ONE place SQL lives.

Architecture principle (PRD §2.3): the UI is the baseline writer and every
ingest tool (Granola now; email + LLM later) is a progressive writer, and they
ALL go through these functions. Routers never touch SQL. Ingesters never touch
SQL. One logic layer, N callers.

Split per domain so parallel agents never edit the same file:

    opportunities.py  WP1.1  opportunities, contacts, status_changes, funnel
    notes.py          WP1.2  notes + meetings (single-table inheritance), inbox,
                             attach / detach / dismiss
    emails.py         WP1.3  manual emails
    timeline.py       WP1.2  the merged activity timeline + opportunity detail
    granola.py        WP1.4  read-only Granola sync (uses app/granola_client.py)
    extract.py        PhB.1  LLM extraction; NO SQL, no writes, pure (note -> fields)
    proposals.py      PhB.2  field_proposals + the accept/reject gate
    ledger.py         PhE.1  pipeline rows + the activity rule (chat, agent tools)

Import DAG (keep it acyclic — do not add an edge that reverses one of these):

    opportunities ─┐
    notes ─────────┼─→ timeline
    emails ────────┘
    notes ←──────────── granola
    opportunities ←──── notes        (attach → create-new-opportunity)
    extract ──────────┐
    notes ────────────┼─→ proposals  (accept writes THROUGH opportunities;
    opportunities ────┘               proposals never UPDATEs those tables)
    ledger ───────────→ chat         (ledger imports no sibling service)

i.e. `opportunities.py` and `emails.py` import NO sibling service module.
"""
