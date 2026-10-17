"""Agent suggestions and their gate.  OWNER: Phase E, Commit 2.

Three routes, each a call into `services.suggestions`. The agent files
suggestions through its `suggest_action` tool; these are the human's side:
list them, mark one done, dismiss one.
"""

from fastapi import APIRouter, HTTPException
from fastapi import status as http_status

from app.models import SuggestionOut
from app.services import suggestions as suggestions_service

router = APIRouter(prefix="/api", tags=["suggestions"])


@router.get("/suggestions", response_model=list[SuggestionOut])
def list_suggestions(
    opportunity_id: int | None = None, include_resolved: bool = False
) -> list[SuggestionOut]:
    """Pending suggestions across the pipeline, or for one opportunity, oldest
    first. `include_resolved=true` adds done and dismissed rows — the memory
    that stops a repeat. → `services.suggestions.list_suggestions`"""
    return suggestions_service.list_suggestions(opportunity_id, include_resolved)


@router.post("/suggestions/{suggestion_id}/accept", response_model=SuggestionOut)
def accept_suggestion(suggestion_id: int) -> SuggestionOut:
    """Mark it done; a status change is written first, through the same service
    call the form uses. → `services.suggestions.accept`"""
    try:
        suggestion = suggestions_service.accept(suggestion_id)
    except (
        suggestions_service.SuggestionNotPending,
        suggestions_service.SuggestionTargetMissing,
    ) as exc:
        raise HTTPException(http_status.HTTP_409_CONFLICT, str(exc)) from exc
    if suggestion is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "suggestion not found")
    return suggestion


@router.post("/suggestions/{suggestion_id}/dismiss", response_model=SuggestionOut)
def dismiss_suggestion(suggestion_id: int) -> SuggestionOut:
    """Refuse it. The row left behind suppresses a repeat until something new
    happens on the opportunity. → `services.suggestions.dismiss`"""
    try:
        suggestion = suggestions_service.dismiss(suggestion_id)
    except suggestions_service.SuggestionNotPending as exc:
        raise HTTPException(http_status.HTTP_409_CONFLICT, str(exc)) from exc
    if suggestion is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "suggestion not found")
    return suggestion
