from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Approval


class ApprovalRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, quote_id: str, stage: str, assigned: str | None, now: str) -> Approval:
        row = Approval(
            quote_id=quote_id,
            quote_version=1,
            stage=stage,
            assigned_approver_id=assigned,
            status="pending",
            requested_at=now,
        )
        self.session.add(row)
        return row

    def pending(self, quote_id: str) -> Approval | None:
        return self.session.scalar(
            select(Approval).where(
                Approval.quote_id == quote_id,
                Approval.status == "pending",
            )
        )

    def list(self, quote_id: str) -> list[Approval]:
        return list(
            self.session.scalars(
                select(Approval).where(Approval.quote_id == quote_id).order_by(Approval.id)
            )
        )
