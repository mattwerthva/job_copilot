"""Chat over the corpus.  OWNER: Phase C, Commit 3.

Reuses Commit 2's SSE framing verbatim — `token` / `done` / `error`, and a
stream that ends without a `done` is a failure by construction. If this file had
needed a different frame vocabulary, Commit 2's seam was in the wrong place.
"""

from collections.abc import Iterator

from fastapi import APIRouter, HTTPException
from fastapi import status as http_status
from fastapi.responses import StreamingResponse

from app import anthropic_client
from app.config import get_settings
from app.models import (
    ChatAskRequest,
    ChatEstimateOut,
    ChatMessageOut,
    ChatThreadCreate,
    ChatThreadOut,
)
from app.routers.brief import _frame
from app.services import chat as chat_service

router = APIRouter(prefix="/api/chat", tags=["chat"])


def _scope(opportunity_ids: list[int], note_ids: list[int]) -> chat_service.ChatScope:
    return chat_service.ChatScope(opportunity_ids=tuple(opportunity_ids), note_ids=tuple(note_ids))


@router.get("/threads", response_model=list[ChatThreadOut])
def list_threads() -> list[ChatThreadOut]:
    return [ChatThreadOut(**row) for row in chat_service.list_threads()]


@router.post("/threads", response_model=ChatThreadOut, status_code=http_status.HTTP_201_CREATED)
def create_thread(payload: ChatThreadCreate) -> ChatThreadOut:
    """Scope is fixed here and never changes — see migration 0008.

    Widening mid-thread would invalidate the cached prefix exactly when the
    conversation is longest and the cache is worth most. "Ask about something
    else" starts a new thread, which costs one row.
    """
    row = chat_service.create_thread(
        payload.title, _scope(payload.scope_opportunity_ids, payload.scope_note_ids)
    )
    return ChatThreadOut(**row, message_count=0)


@router.post("/estimate", response_model=ChatEstimateOut)
def estimate(payload: ChatThreadCreate) -> ChatEstimateOut:
    """What a thread would cost before committing to it.

    A global thread is ~494K tokens and about $2.47 on its first turn.
    Discovering that on a bill rather than in the interface is how a cost
    decision gets made by accident.
    """
    return ChatEstimateOut(
        **chat_service.estimate(
            _scope(payload.scope_opportunity_ids, payload.scope_note_ids)
        )._asdict()
    )


@router.get("/threads/{thread_id}/messages", response_model=list[ChatMessageOut])
def list_messages(thread_id: int) -> list[ChatMessageOut]:
    if chat_service.get_thread(thread_id) is None:
        raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="thread")
    return [ChatMessageOut(**row) for row in chat_service.list_messages(thread_id)]


def _events(thread_id: int, question: str, retrieve: bool) -> Iterator[str]:
    try:
        for chunk in chat_service.ask(thread_id, question, retrieve=retrieve):
            if isinstance(chunk, anthropic_client.StreamedText):
                yield _frame("done", chunk._asdict())
            else:
                yield _frame("token", {"text": chunk})
    except Exception as exc:  # noqa: BLE001 — the 200 is already committed
        yield _frame("error", {"message": f"{type(exc).__name__}: {exc}"})


@router.post("/threads/{thread_id}/messages")
def ask(thread_id: int, payload: ChatAskRequest) -> StreamingResponse:
    if not get_settings().anthropic_configured:
        raise HTTPException(
            status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ANTHROPIC_API_KEY not configured — add an sk-ant- key to backend/.env",
        )
    thread = chat_service.get_thread(thread_id)
    if thread is None:
        raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="thread")

    scope = chat_service.scope_of(thread)
    resolved = chat_service.resolve(scope)
    missing = resolved.missing_opportunity_ids + resolved.missing_note_ids

    def stream() -> Iterator[str]:
        # Reported before the answer: a scope that has lost rows since the
        # thread was created is answering a narrower question than it was asked,
        # and the reader needs that while reading rather than afterwards.
        yield _frame(
            "start",
            {
                "notes": len(resolved.notes),
                "missing_scope_ids": missing,
                "retrieval": payload.retrieve,
            },
        )
        yield from _events(thread_id, payload.question, payload.retrieve)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )
