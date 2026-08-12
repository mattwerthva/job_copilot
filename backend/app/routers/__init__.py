"""HTTP routers. One file per Wave-1 work package so agents never collide.

    health.py         WP0.1  (done)
    opportunities.py  WP1.1  opportunities + contacts + funnel
    notes.py          WP1.2  notes/meetings + attach/dismiss
    emails.py         WP1.3  manual emails
    granola.py        WP1.4  sync + inbox

Routers do NOT contain business logic or SQL: they validate, call one service
function, and translate `None`/`False` into 404. The whole point of the service
seam (PRD §2.3) is that a future agent/tool can call the same functions.
"""
