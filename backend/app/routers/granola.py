"""Read-only Granola sync + inbox.  OWNER: WP1.4.

Paths and response models are FROZEN (PRD §6). Replace the 501 bodies with
calls to `app.services.granola` / `app.services.notes`.

There is deliberately NO write-back endpoint — Granola's public API is read-only
and writing back is an explicit non-goal (PRD §1).
"""

from fastapi import APIRouter, Query

from app.enums import Source
from app.models import GranolaSyncResult, InboxItem
from app.services import granola as granola_service
from app.services import notes as notes_service

router = APIRouter(prefix="/api/granola", tags=["granola"])


@router.post("/sync", response_model=GranolaSyncResult)
def sync(
    force_full: bool = Query(default=False, description="ignore the cursor and re-scan"),
) -> GranolaSyncResult:
    """Pull recent meetings into the unassigned inbox.

    Returns 200 even with no `grn_` key — the result carries `skipped_reason`.
    → `services.granola.sync`
    """
    return granola_service.sync(force_full=force_full)


@router.get("/inbox", response_model=list[InboxItem])
def inbox(
    include_dismissed: bool = Query(default=False),
) -> list[InboxItem]:
    """Unassigned Granola notes with their New / Update-available / Up-to-date badge.
    → `services.notes.list_inbox`
    """
    return notes_service.list_inbox(source=Source.GRANOLA, include_dismissed=include_dismissed)
