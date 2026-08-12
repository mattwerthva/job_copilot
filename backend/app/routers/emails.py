"""Manually-logged emails.  OWNER: WP1.3.

Paths and response models are FROZEN (PRD §6). Replace the 501 bodies with
calls to `app.services.emails`.
"""

import psycopg
from fastapi import APIRouter, HTTPException
from fastapi import status as http_status

from app.models import DeleteResult, EmailCreate, EmailOut, EmailUpdate
from app.services import emails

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
