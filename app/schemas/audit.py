from typing import Any

from app.schemas.quote import Schema


class AuditView(Schema):
    id: int
    quote_id: str
    actor_id: str
    action: str
    before: dict[str, Any] | None
    after: dict[str, Any]
    occurred_at: str
