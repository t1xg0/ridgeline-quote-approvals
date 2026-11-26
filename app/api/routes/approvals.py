from fastapi import APIRouter, Depends, Request

from app.api.dependencies import current_actor, get_session, quote_service
from app.schemas.approval import DecisionRequest
from app.schemas.detail import QuoteDetail
from app.services.approval_service import ApprovalService

router = APIRouter(tags=["approvals"])


@router.post("/quotes/{quote_id}/decisions", response_model=QuoteDetail)
def decide_quote(
    quote_id: str,
    decision: DecisionRequest,
    request: Request,
    actor=Depends(current_actor),
    session=Depends(get_session),
    service=Depends(quote_service),
):
    ApprovalService(session, request.app.state.clock).decide(quote_id, decision, actor)
    return service.detail(quote_id)
