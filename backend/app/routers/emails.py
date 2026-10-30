"""Emails: manual CRUD (WP1.3) and Gmail triage (ingest I3).

The CRUD paths and response models are FROZEN (PRD §6). The triage routes are
the human side of `email_calendar_plan.md` D3; the sync itself runs on the
worker, so `POST /gmail/sync` only marks one owed.
"""

import psycopg
from fastapi import APIRouter, HTTPException
from fastapi import status as http_status

from app.enums import TriageStatus
from app.models import (
    DeleteResult,
    EmailAssign,
    EmailAssignResult,
    EmailCreate,
    EmailOut,
    EmailUpdate,
    GmailSyncStatus,
    IgnoreSender,
    IgnoreSenderResult,
)
from app.services import emails, gmail_sync, opportunities

router = APIRouter(prefix="/api", tags=["emails"])


@router.post(
    "/opportunities/{opportunity_id}/emails",
    response_model=EmailOut,
    status_code=http_status.HTTP_201_CREATED,
)
def create_email(opportunity_id: int, payload: EmailCreate) -> EmailOut:
    """→ `services.emails.create_email`"""
    try:
        return emails.create_email(opportunity_id, payload)
    except psycopg.errors.ForeignKeyViolation as exc:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "opportunity not found") from exc


@router.patch("/emails/{email_id}", response_model=EmailOut)
def update_email(email_id: int, payload: EmailUpdate) -> EmailOut:
    """→ `services.emails.update_email`"""
    try:
        email = emails.update_email(email_id, payload)
    except psycopg.errors.ForeignKeyViolation as exc:
        raise HTTPException(
            http_status.HTTP_404_NOT_FOUND, "opportunity or contact not found"
        ) from exc
    if email is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "email not found")
    return email


@router.delete("/emails/{email_id}", response_model=DeleteResult)
def delete_email(email_id: int) -> DeleteResult:
    """→ `services.emails.delete_email`"""
    deleted = emails.delete_email(email_id)
    if not deleted:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "email not found")
    return DeleteResult(deleted=deleted, id=email_id)


# ── triage (ingest I3) ────────────────────────────────────────────────────────


@router.get("/emails/triage", response_model=list[EmailOut])
def list_triage() -> list[EmailOut]:
    """Mail the sync admitted but could not place, newest first."""
    return emails.list_emails(None)


@router.post("/emails/{email_id}/assign", response_model=EmailAssignResult)
def assign_email(email_id: int, payload: EmailAssign) -> EmailAssignResult:
    """→ `services.emails.assign_email`. The thread follows. With
    `new_opportunity`, the opportunity is created first; then the sender's
    address is saved on a contact whose name it carries (usually the POC the
    form was prefilled with)."""
    target = payload.opportunity_id
    if payload.new_opportunity is not None:
        # Checked before creating, so a refused assign leaves no orphan row.
        current = emails.get_email(email_id)
        if current is None:
            raise HTTPException(http_status.HTTP_404_NOT_FOUND, "email not found")
        if current.triage_status in (TriageStatus.PERSONAL, TriageStatus.FILTERED):
            raise HTTPException(
                http_status.HTTP_409_CONFLICT, "email was marked personal; nothing left to assign"
            )
        target = opportunities.create_opportunity(payload.new_opportunity).id
    try:
        result = emails.assign_email(email_id, target)
    except psycopg.errors.ForeignKeyViolation as exc:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "opportunity not found") from exc
    except emails.Tombstoned as exc:
        raise HTTPException(
            http_status.HTTP_409_CONFLICT, "email was marked personal; nothing left to assign"
        ) from exc
    if result is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "email not found")
    email, moved = result
    return EmailAssignResult(
        email=email,
        thread_moved=moved,
        created_opportunity=payload.new_opportunity is not None,
        contacts_learned=gmail_sync.learn_contact_emails([email.id]),
    )


@router.post("/emails/{email_id}/personal", response_model=EmailOut)
def mark_personal(email_id: int) -> EmailOut:
    """→ `services.emails.mark_personal`. Erases it; the sync skips it for good."""
    email = emails.mark_personal(email_id)
    if email is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "email not found")
    return email


@router.post("/ignored-senders", response_model=IgnoreSenderResult)
def ignore_sender(payload: IgnoreSender) -> IgnoreSenderResult:
    """→ `services.emails.ignore_sender`."""
    address = payload.address.strip().lower()
    if "@" not in address:
        raise HTTPException(http_status.HTTP_422_UNPROCESSABLE_CONTENT, "not an email address")
    return IgnoreSenderResult(address=address, tombstoned=emails.ignore_sender(address))


@router.get("/gmail/sync", response_model=GmailSyncStatus)
def gmail_sync_status() -> GmailSyncStatus:
    return gmail_sync.status()


@router.post("/gmail/sync", response_model=GmailSyncStatus)
def request_gmail_sync() -> GmailSyncStatus:
    """Make a sync owed now; the worker runs it on its next pass."""
    return gmail_sync.request_sync()
