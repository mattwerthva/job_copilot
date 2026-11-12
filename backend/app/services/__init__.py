"""Service layer — the ONE place SQL lives.

Architecture principle (PRD §2.3): the UI is the baseline writer and every
ingest tool (Granola, Gmail, the LLM and the agent) is a progressive writer, and they
ALL go through these functions. Routers never touch SQL. Ingesters never touch
SQL. One logic layer, N callers.

Split per domain:

    opportunities.py  opportunities, contacts, status_changes, funnel
    notes.py          notes + meetings (single-table inheritance), inbox,
                      attach / detach / dismiss
    emails.py         manual emails
    timeline.py       the merged activity timeline + opportunity detail
    granola.py        read-only Granola sync (uses app/granola_client.py)
    extract.py        LLM extraction; NO SQL, no writes, pure (note -> fields)
    proposals.py      field_proposals + the accept/reject gate
    ledger.py         pipeline rows + the activity rule (chat, agent tools)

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
