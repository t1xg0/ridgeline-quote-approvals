from fastapi import APIRouter, Depends

from app.api.dependencies import current_actor, get_session
from app.core.exceptions import AppError
from app.repositories.audit_repository import AuditRepository
from app.repositories.quote_repository import QuoteRepository
from app.schemas.audit import AuditView

router = APIRouter(tags=["audit"])


@router.get("/quotes/{quote_id}/audit", response_model=list[AuditView])
def quote_audit(quote_id: str, _actor=Depends(current_actor), session=Depends(get_session)):
    if not QuoteRepository(session).get(quote_id):
        raise AppError("Quote not found", 404)
    return AuditRepository(session).list(quote_id)
