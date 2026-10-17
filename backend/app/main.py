"""FastAPI entrypoint for job_copilot.

Run in dev:       cd backend && uv run fastapi dev app/main.py --port 8002
Interactive docs: http://localhost:8002/docs
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routers import (
    agent,
    brief,
    chat,
    emails,
    granola,
    health,
    notes,
    opportunities,
    proposals,
    suggestions,
)

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    description="Job-search pipeline tracker with read-only Granola ingest.",
    version="0.1.0",
)

# The Vite dev server proxies /api → :8002, so CORS is mostly belt-and-braces.
# It matters when the frontend is opened directly against the backend origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(opportunities.router)
app.include_router(notes.router)
app.include_router(emails.router)
app.include_router(granola.router)
app.include_router(proposals.router)
app.include_router(brief.router)
app.include_router(chat.router)
app.include_router(agent.router)
app.include_router(suggestions.router)


@app.get("/")
def root() -> dict[str, str]:
    return {"service": settings.app_name, "docs": "/docs", "health": "/api/health"}
