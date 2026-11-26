from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import AuditTransaction


class AuditRepository:
    """Append and read only; business events have no update/delete operation."""

    def __init__(self, session: Session):
        self.session = session

    def append(
        self,
        quote_id: str,
        actor: str,
        action: str,
        before: dict | None,
        after: dict[str, Any],
        now: str,
    ) -> None:
        self.session.add(
            AuditTransaction(
                quote_id=quote_id,
                actor_id=actor,
                action=action,
                before=before,
                after=after,
                occurred_at=now,
            )
        )

    def list(self, quote_id: str) -> list[AuditTransaction]:
        return list(
            self.session.scalars(
                select(AuditTransaction)
                .where(AuditTransaction.quote_id == quote_id)
                .order_by(AuditTransaction.id)
            )
        )
