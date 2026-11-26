from fastapi import APIRouter, Depends, Query

from app.api.dependencies import current_actor, get_session, quote_service
from app.repositories.quote_repository import QuoteRepository
from app.schemas.detail import QuoteDetail, QuoteSummary
from app.schemas.quote import DraftBatch, RoutingResult
from app.services.quote_service import routing_result

router = APIRouter(tags=["quotes"])


@router.post("/drafts/process", response_model=list[RoutingResult])
def process_drafts(batch: DraftBatch, actor=Depends(current_actor), service=Depends(quote_service)):
    return service.process(batch.drafts, actor)


@router.get("/quotes", response_model=list[QuoteSummary])
def list_quotes(
    workflow_status: str | None = None,
    approver_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _actor=Depends(current_actor),
    session=Depends(get_session),
):
    return [
        QuoteSummary(
            routing=routing_result(quote),
            workflow_status=quote.workflow_status,
            version=quote.version,
            processed_at=quote.processed_at,
        )
        for quote in QuoteRepository(session).list(workflow_status, approver_id, limit, offset)
    ]


@router.get("/quotes/{quote_id}", response_model=QuoteDetail)
def get_quote(quote_id: str, _actor=Depends(current_actor), service=Depends(quote_service)):
    return service.detail(quote_id)
