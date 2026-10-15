"""The streamed prep brief.  OWNER: Phase C, Commit 2.

One route, and it is the phase's new mechanism: Server-Sent Events.

WHY SSE. A normal response computes the whole answer and then sends it, and a
brief over ~58K tokens of input takes tens of seconds to compute. SSE is one
ordinary HTTP response whose body does not end: the server writes `event:` /
`data:` / blank-line frames as they become available. Plain HTTP, so it passes
through the existing Vite dev proxy, the existing CORS config and the existing
stack with no new infrastructure.

WebSockets is the rejected alternative — bidirectional, a protocol upgrade, its
own lifecycle and its own reconnect logic, to buy a direction we do not use.
Reach for it when the client needs to INTERRUPT mid-generation; that is not this
phase. Polling is rejected for a more basic reason: the answer does not exist
server-side in pieces to be polled for, it is being generated, so polling would
mean buffering it somewhere and handing out prefixes.

WHY THE FRAMES ARE TYPED. Once the first byte is flushed the response is
committed as a 200, so an exception thirty seconds in CANNOT become a 500. Three
event types — `token`, `done`, `error` — make a failure distinguishable from an
answer that merely stopped early, and a stream that ends without a `done` is a
failure by construction. This is the same distinction `ExtractionUnavailable`
draws in Phase B: "the conversation said nothing" and "we could not read the
reply" are different answers, and conflating them costs a human their trust in
the feature.
"""

import json
from collections.abc import Iterator

from fastapi import APIRouter, HTTPException
from fastapi import status as http_status
from fastapi.responses import StreamingResponse

from app import anthropic_client
from app.config import get_settings
from app.enums import BriefStatus
from app.models import BriefOut
from app.services import brief as brief_service
from app.services import brief_history

router = APIRouter(prefix="/api", tags=["brief"])


def _frame(event: str, payload: dict) -> str:
    """One SSE frame. The blank line is the terminator — without it the client
    buffers forever waiting for a frame that never ends."""
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def _brief_events(opportunity_id: int) -> Iterator[str]:
    ctx = brief_service.assemble(opportunity_id)
    if ctx is None:  # pragma: no cover — the route 404s before it gets here
        yield _frame("error", {"message": f"no opportunity with id {opportunity_id}"})
        return

    rendered = brief_service.render(ctx)
    # Opened before the first frame, so every attempt that could spend money is
    # on record — including one whose tab closes after the first token.
    brief_id = brief_history.open_brief(ctx, rendered.token_estimate)
    text: list[str] = []
    finished = False

    # Surfaced BEFORE the answer, not after: if the oversize guard dropped
    # transcripts, the reader needs to know that while reading, not once they
    # have already believed it.
    yield _frame(
        "start",
        {
            "brief_id": brief_id,
            "notes": len(ctx.notes),
            "profile_documents": len(ctx.profile),
            "dropped_transcripts": ctx.dropped_transcripts,
            "estimated_tokens": rendered.token_estimate,
        },
    )

    try:
        for chunk in anthropic_client.stream_text(
            instructions=rendered.instructions,
            stable=rendered.profile,
            volatile=rendered.opportunity,
        ):
            if isinstance(chunk, anthropic_client.StreamedText):
                usage = chunk._asdict()
                # Stored before the frame goes out: by the time the client
                # refetches on `done`, the row already reads completed.
                brief_history.finish_brief(brief_id, BriefStatus.COMPLETED, "".join(text), usage)
                finished = True
                yield _frame("done", usage)
            else:
                text.append(chunk)
                yield _frame("token", {"text": chunk})
    except Exception as exc:  # noqa: BLE001 — see below
        # Deliberately broad, and deliberately not re-raised. The status line is
        # already sent, so raising here would drop the connection and be
        # indistinguishable to the client from a completed short answer. An
        # `error` frame is the only way to say "this failed" once a 200 is
        # committed.
        message = f"{type(exc).__name__}: {exc}"
        brief_history.finish_brief(brief_id, BriefStatus.ERROR, "".join(text), error=message)
        finished = True
        yield _frame("error", {"message": message})
    finally:
        # Reached unfinished only when the consumer stopped reading — a closed
        # tab or the stop button. Closed as an error so it never reads
        # `running` forever, and never counts as the latest brief.
        if not finished:
            brief_history.finish_brief(
                brief_id, BriefStatus.ERROR, "".join(text), error="consumer went away"
            )


@router.get("/opportunities/{opportunity_id}/briefs", response_model=list[BriefOut])
def list_briefs(opportunity_id: int) -> list[BriefOut]:
    """Every brief written for this opportunity, newest first, each with what
    has changed on the opportunity since. Reading one back spends nothing."""
    return brief_history.list_briefs(opportunity_id)


@router.post("/opportunities/{opportunity_id}/brief")
def stream_brief(opportunity_id: int) -> StreamingResponse:
    """Assemble this opportunity and stream a prep brief over SSE.

    404s on an unknown id BEFORE opening the stream — the one failure that can
    still be an honest status code, and worth keeping as one.
    """
    if not get_settings().anthropic_configured:
        raise HTTPException(
            status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ANTHROPIC_API_KEY not configured — add an sk-ant- key to backend/.env",
        )
    if brief_service.assemble(opportunity_id) is None:
        raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="opportunity")

    return StreamingResponse(
        _brief_events(opportunity_id),
        media_type="text/event-stream",
        headers={
            # Without this, a buffering proxy holds every token and delivers
            # them in one lump at the end — which looks exactly like a backend
            # that is not streaming at all. First thing to check when tokens
            # arrive all at once.
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-cache",
        },
    )
