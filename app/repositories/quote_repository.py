from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import QuoteProcessed


class QuoteRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, draft_id: str) -> QuoteProcessed | None:
        return self.session.get(QuoteProcessed, draft_id)

    def add(self, quote: QuoteProcessed) -> None:
        self.session.add(quote)
        self.session.flush()

    def find_duplicate(self, rfq_id: str, fingerprint: str, since: str, until: str):
        return self.session.scalar(
            select(QuoteProcessed)
            .where(
                QuoteProcessed.rfq_id == rfq_id,
                QuoteProcessed.fingerprint == fingerprint,
                QuoteProcessed.duplicate_of.is_(None),
                QuoteProcessed.source_created_at >= since,
                QuoteProcessed.source_created_at <= until,
            )
            .order_by(QuoteProcessed.source_created_at, QuoteProcessed.draft_id)
            .limit(1)
        )

    def list(self, workflow_status: str | None, approver_id: str | None, limit: int, offset: int):
        query = select(QuoteProcessed)
        if workflow_status:
            query = query.where(QuoteProcessed.workflow_status == workflow_status)
        if approver_id:
            query = query.where(QuoteProcessed.approver_id == approver_id)
        return list(
            self.session.scalars(
                query.order_by(QuoteProcessed.processed_at, QuoteProcessed.draft_id)
                .offset(offset)
                .limit(limit)
            )
        )
