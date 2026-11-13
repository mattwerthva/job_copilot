"""Opportunities, contacts and the funnel.

Paths and response models are FROZEN (PRD §6). Handlers delegate to
`app.services.opportunities` (and `app.services.timeline` for detail).
"""

from fastapi import APIRouter, HTTPException, Query
from fastapi import status as http_status

from app.enums import Status
from app.models import (
    CompanyListItem,
    CompanyOut,
    CompanyUpdate,
    ContactCreate,
    ContactOut,
    ContactUpdate,
    DeleteResult,
    FunnelOut,
    JdFetchResult,
    JdSuggestion,
    OpportunityCreate,
    OpportunityDetail,
    OpportunityListItem,
    OpportunityMergeRequest,
    OpportunityMergeResult,
    OpportunityOut,
    OpportunityUpdate,
)
from app.services import jd as jd_service
from app.services import opportunities as opportunities_service
from app.services import timeline as timeline_service

router = APIRouter(prefix="/api", tags=["opportunities"])


# ── opportunities ───────────────────────────────────────────────────────────


@router.get("/opportunities", response_model=list[OpportunityListItem])
def list_opportunities(
    status: Status | None = Query(default=None, description="filter to one status"),
    include_terminal: bool = Query(
        default=False, description="include terminal/parked statuses (hidden by default)"
    ),
    include_reference: bool = Query(
        default=False,
        description="include kind='reference' rows (resume/skills containers, not roles)",
    ),
) -> list[OpportunityListItem]:
    """Grid rows, newest-updated first. → `services.opportunities.list_opportunities`"""
    return opportunities_service.list_opportunities(
        status=status, include_terminal=include_terminal, include_reference=include_reference
    )


@router.post(
    "/opportunities",
    response_model=OpportunityOut,
    status_code=http_status.HTTP_201_CREATED,
)
def create_opportunity(payload: OpportunityCreate) -> OpportunityOut:
    """Create with only `company` if that is all we know.
    → `services.opportunities.create_opportunity`"""
    return opportunities_service.create_opportunity(payload)


@router.get("/opportunities/{opportunity_id}", response_model=OpportunityDetail)
def get_opportunity(opportunity_id: int) -> OpportunityDetail:
    """The tracker page: opportunity + contacts + merged timeline. 404 if unknown.
    → `services.timeline.get_opportunity_detail`
    """
    detail = timeline_service.get_opportunity_detail(opportunity_id)
    if detail is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "opportunity not found")
    return detail


@router.patch("/opportunities/{opportunity_id}", response_model=OpportunityOut)
def update_opportunity(opportunity_id: int, payload: OpportunityUpdate) -> OpportunityOut:
    """Partial inline edit; a changed `status` auto-logs to `status_changes`.
    → `services.opportunities.update_opportunity`"""
    opp = opportunities_service.update_opportunity(opportunity_id, payload)
    if opp is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "opportunity not found")
    return opp


@router.delete("/opportunities/{opportunity_id}", response_model=DeleteResult)
def delete_opportunity(opportunity_id: int) -> DeleteResult:
    """Cascade-delete. → `services.opportunities.delete_opportunity`"""
    deleted = opportunities_service.delete_opportunity(opportunity_id)
    if not deleted:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "opportunity not found")
    return DeleteResult(deleted=True, id=opportunity_id)


@router.post("/opportunities/{keeper_id}/merge", response_model=OpportunityMergeResult)
def merge_opportunity(keeper_id: int, payload: OpportunityMergeRequest) -> OpportunityMergeResult:
    """Fold `duplicate_id` into this one, then delete it. `dry_run` previews the
    counts and writes nothing. → `services.opportunities.merge_opportunity`"""
    try:
        return opportunities_service.merge_opportunity(
            keeper_id, payload.duplicate_id, dry_run=payload.dry_run
        )
    except opportunities_service.MergeTargetMissing as exc:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except opportunities_service.MergeRefused as exc:
        raise HTTPException(http_status.HTTP_409_CONFLICT, str(exc)) from exc


# ── job descriptions ────────────────────────────────────────────────────────


@router.post("/opportunities/{opportunity_id}/jd/fetch", response_model=JdFetchResult, tags=["jd"])
def fetch_jd(opportunity_id: int) -> JdFetchResult:
    """Best-effort read of this opportunity's `jd_url`. Stores NOTHING.

    Returns the extracted text for the human to look at and accept. A blocked or
    JS-rendered board comes back as `ok=false` with a readable reason — the
    normal outcome for most job boards, not an error.
    → `services.jd.fetch_jd_text`
    """
    opportunity = opportunities_service.get_opportunity(opportunity_id)
    if opportunity is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND, detail="opportunity not found"
        )
    return jd_service.fetch_jd_text(opportunity.jd_url or "")


@router.get(
    "/opportunities/{opportunity_id}/jd/suggestions",
    response_model=list[JdSuggestion],
    tags=["jd"],
)
def suggest_jd(opportunity_id: int) -> list[JdSuggestion]:
    """Synced notes on this row whose title looks like a job description.
    Proposals only — the UI offers them, the human accepts.
    → `services.jd.suggest_jd_notes`"""
    return jd_service.suggest_jd_notes(opportunity_id)


# ── companies ───────────────────────────────────────────────────────────────


@router.get("/companies", response_model=list[CompanyListItem], tags=["companies"])
def list_companies() -> list[CompanyListItem]:
    """Every employer, with role counts (for the company typeahead).
    → `services.opportunities.list_companies`"""
    return opportunities_service.list_companies()


@router.patch("/companies/{company_id}", response_model=CompanyOut, tags=["companies"])
def update_company(company_id: int, payload: CompanyUpdate) -> CompanyOut:
    """Rename an employer, or set its url/blurb — every role at it follows.

    Repointing ONE role at a different employer is `PATCH /opportunities/{id}`
    with `company_name`. → `services.opportunities.update_company`
    """
    company = opportunities_service.update_company(company_id, payload)
    if company is None:
        raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="company not found")
    return company


# ── contacts ────────────────────────────────────────────────────────────────


@router.get("/contacts", response_model=list[ContactOut], tags=["contacts"])
def list_contacts() -> list[ContactOut]:
    """Every person in the address book (for the POC typeahead).
    → `services.opportunities.list_all_contacts`"""
    return opportunities_service.list_all_contacts()


@router.post(
    "/opportunities/{opportunity_id}/contacts",
    response_model=ContactOut,
    status_code=http_status.HTTP_201_CREATED,
    tags=["contacts"],
)
def create_contact(opportunity_id: int, payload: ContactCreate) -> ContactOut:
    """→ `services.opportunities.create_contact`"""
    contact = opportunities_service.create_contact(opportunity_id, payload)
    if contact is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "opportunity not found")
    return contact


@router.delete(
    "/opportunities/{opportunity_id}/contacts/{contact_id}",
    response_model=DeleteResult,
    tags=["contacts"],
)
def unlink_contact(opportunity_id: int, contact_id: int) -> DeleteResult:
    """Remove a contact from this opportunity only; the person is kept.
    → `services.opportunities.unlink_contact`"""
    if not opportunities_service.unlink_contact(opportunity_id, contact_id):
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "contact not linked to opportunity")
    return DeleteResult(deleted=True, id=contact_id)


@router.patch("/contacts/{contact_id}", response_model=ContactOut, tags=["contacts"])
def update_contact(contact_id: int, payload: ContactUpdate) -> ContactOut:
    """→ `services.opportunities.update_contact`"""
    contact = opportunities_service.update_contact(contact_id, payload)
    if contact is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "contact not found")
    return contact


@router.delete("/contacts/{contact_id}", response_model=DeleteResult, tags=["contacts"])
def delete_contact(contact_id: int) -> DeleteResult:
    """→ `services.opportunities.delete_contact`"""
    deleted = opportunities_service.delete_contact(contact_id)
    if not deleted:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "contact not found")
    return DeleteResult(deleted=True, id=contact_id)


# ── funnel ──────────────────────────────────────────────────────────────────


@router.get("/funnel", response_model=FunnelOut, tags=["funnel"])
def funnel() -> FunnelOut:
    """Zero-filled counts per status. → `services.opportunities.funnel_counts`"""
    return opportunities_service.funnel_counts()
