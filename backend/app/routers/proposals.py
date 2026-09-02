"""Field proposals and the human gate.  OWNER: Phase B, Commit 2.

Four routes, and every one of them is a call into `services.proposals` —
no SQL here, same rule as every other router.

The extract route lives here rather than in `notes.py` because it is the head
of the proposal pipeline, not a note operation: it makes a paid API call and
its whole result is a set of proposals.
"""

from fastapi import APIRouter, HTTPException
from fastapi import status as http_status

from app import anthropic_client
from app.models import NoteExtractRun, ProposalOut
from app.services import proposals as proposals_service

router = APIRouter(prefix="/api", tags=["proposals"])


@router.get("/opportunities/{opportunity_id}/proposals", response_model=list[ProposalOut])
def list_proposals(opportunity_id: int, include_decided: bool = False) -> list[ProposalOut]:
    """This opportunity's proposals, oldest conversation first, pending only.

    `include_decided=true` adds the accepted and rejected rows. The rejected
    ones are the memory, so reading them back is how "why is it not proposing
    X?" gets answered. → `services.proposals.list_for_opportunity`
    """
    return proposals_service.list_for_opportunity(opportunity_id, include_decided)


@router.post("/proposals/{proposal_id}/accept", response_model=ProposalOut)
def accept_proposal(proposal_id: int) -> ProposalOut:
    """Write the value through the service layer and mark it accepted.

    → `services.proposals.accept`
    """
    try:
        proposal = proposals_service.accept(proposal_id)
    except proposals_service.ProposalNotPending as exc:
        raise HTTPException(http_status.HTTP_409_CONFLICT, str(exc)) from exc
    except proposals_service.ProposalTargetMissing as exc:
        raise HTTPException(http_status.HTTP_409_CONFLICT, str(exc)) from exc
    if proposal is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "proposal not found")
    return proposal


@router.post("/proposals/{proposal_id}/reject", response_model=ProposalOut)
def reject_proposal(proposal_id: int) -> ProposalOut:
    """Refuse the value, permanently. → `services.proposals.reject`

    The row this leaves behind is what stops the value being proposed again —
    there is no other mechanism, and no second table.
    """
    try:
        proposal = proposals_service.reject(proposal_id)
    except proposals_service.ProposalNotPending as exc:
        raise HTTPException(http_status.HTTP_409_CONFLICT, str(exc)) from exc
    if proposal is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "proposal not found")
    return proposal


@router.post("/notes/{note_id}/extract", response_model=NoteExtractRun)
def extract_note(note_id: int) -> NoteExtractRun:
    """Read one note with the LLM and turn the result into proposals.

    MAKES A PAID API CALL, so it is a button a human presses and never an
    effect that fires on render — the same reasoning that made the JD fetch a
    button. → `services.proposals.extract_note`

    A missing key is a 503, not a 500: the app is fine, this one capability is
    not configured, and the frontend gates the button on
    `health.anthropic_configured` for exactly this reason.
    """
    try:
        run = proposals_service.extract_note(note_id)
    except anthropic_client.AnthropicNotConfigured as exc:
        raise HTTPException(http_status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except anthropic_client.ExtractionUnavailable as exc:
        # The call was made and billed but produced nothing readable. A 502
        # rather than a 200-with-nothing: "the model said nothing" is a correct
        # answer with a real meaning, and this is not it.
        raise HTTPException(http_status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    if run is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "note not found")
    return run
