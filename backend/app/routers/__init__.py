"""HTTP routers, one file per resource.

Routers do NOT contain business logic or SQL: they validate, call one service
function, and translate `None`/`False` into 404. The whole point of the service
seam (PRD §2.3) is that a future agent/tool can call the same functions.
"""
