"""Notes, meetings, attach/dismiss.  OWNER: WP1.2.

Paths and response models are FROZEN (PRD §6). Replace the 501 bodies with
calls to `app.services.notes`.
"""

from fastapi import APIRouter, HTTPException
from fastapi import status as http_status

from app.models import (
    DeleteResult,
    NoteAttachRequest,
    NoteAttachResult,
    NoteCreate,
    NoteOut,
    NoteUpdate,
)
from app.services import notes as notes_service

router = APIRouter(prefix="/api", tags=["notes"])


@router.post(
    "/opportunities/{opportunity_id}/notes",
    response_model=NoteOut,
    status_code=http_status.HTTP_201_CREATED,
)
def create_note(opportunity_id: int, payload: NoteCreate) -> NoteOut:
    """Add a manual note or meeting to an opportunity. → `services.notes.create_note`"""
    try:
        return notes_service.create_note(opportunity_id, payload)
    except ValueError as exc:
        raise HTTPException(http_status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc


@router.patch("/notes/{note_id}", response_model=NoteOut)
def update_note(note_id: int, payload: NoteUpdate) -> NoteOut:
    """Edit, or attach/detach by setting `opportunity_id`. → `services.notes.update_note`"""
    note = notes_service.update_note(note_id, payload)
    if note is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "note not found")
    return note


@router.delete("/notes/{note_id}", response_model=DeleteResult)
def delete_note(note_id: int) -> DeleteResult:
    """→ `services.notes.delete_note`"""
    deleted = notes_service.delete_note(note_id)
    if not deleted:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "note not found")
    return DeleteResult(deleted=True, id=note_id)


@router.post("/notes/{note_id}/attach", response_model=NoteAttachResult)
def attach_note(note_id: int, payload: NoteAttachRequest) -> NoteAttachResult:
    """Attach an inbox item to an existing or brand-new opportunity.
    → `services.notes.attach_note`"""
    result = notes_service.attach_note(note_id, payload)
    if result is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "note or opportunity not found")
    return result


@router.post("/notes/{note_id}/dismiss", response_model=NoteOut)
def dismiss_note(note_id: int) -> NoteOut:
    """Hide an inbox item without deleting it. → `services.notes.dismiss_note`"""
    note = notes_service.dismiss_note(note_id)
    if note is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "note not found")
    return note
