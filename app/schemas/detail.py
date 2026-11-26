from typing import Any

from app.schemas.approval import ApprovalView
from app.schemas.quote import DraftQuote, ProcessedLine, RoutingResult, Schema


class QuoteDetail(Schema):
    routing: RoutingResult
    workflow_status: str
    version: int
    original_draft: DraftQuote
    lines: list[ProcessedLine]
    rules_snapshot: dict[str, Any]
    reporting_exported_at: str
    approvals: list[ApprovalView]
    processed_at: str
    updated_at: str
    approved_at: str | None


class QuoteSummary(Schema):
    routing: RoutingResult
    workflow_status: str
    version: int
    processed_at: str
