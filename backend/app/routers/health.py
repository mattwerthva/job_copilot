"""Liveness + DB connectivity + ingest/LLM configuration (PRD §6)."""

from fastapi import APIRouter

from app.config import get_settings
from app.db import db_healthy
from app.models import HealthOut

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health", response_model=HealthOut)
def health() -> HealthOut:
    """Always 200 — the payload reports what is degraded, so the frontend can
    show "DB down" instead of a network error."""
    settings = get_settings()
    connected, detail = db_healthy()
    return HealthOut(
        status="ok" if connected else "degraded",
        app_name=settings.app_name,
        environment=settings.environment,
        db_connected=connected,
        db=detail,
        granola_configured=settings.granola_configured,
        anthropic_configured=settings.anthropic_configured,
    )
