import hashlib
import json
from datetime import UTC, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.clock import Clock
from app.core.config import ApprovalRules
from app.core.exceptions import AppError
from app.database.models import QuoteProcessed
from app.integrations.reporting_reader import Approver, ReportingReader
from app.integrations.stock_client import StockClient
from app.repositories.approval_repository import ApprovalRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.quote_repository import QuoteRepository
from app.schemas.approval import ApprovalView
from app.schemas.detail import QuoteDetail
from app.schemas.quote import DraftQuote, ReviewFlag, RoutingResult
from app.services.pricing_service import CENTRAL, PricingService, money
from app.services.routing_service import RoutingService


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def line_fingerprint(draft: DraftQuote) -> str:
    # Order of the array is immaterial; every line field, including its number, matters.
    return digest(
        sorted((line.model_dump(mode="json") for line in draft.lines), key=lambda x: x["line"])
    )


def routing_result(quote: QuoteProcessed) -> RoutingResult:
    return RoutingResult(
        draft_id=quote.draft_id,
        status=quote.routing_status,
        net_total=Decimal(quote.net_total_cents) / 100,
        effective_discount_pct=Decimal(quote.effective_discount_pct),
        approver_id=quote.approver_id,
        specialist_review_flags=quote.review_flags,
        duplicate_of=quote.duplicate_of,
    )


def require_specialist(actor: Approver) -> None:
    if actor.role != "quote_specialist":
        raise AppError("This action requires a quote specialist", 403)


class QuoteService:
    def __init__(
        self,
        session: Session,
        reporting: ReportingReader,
        rules: ApprovalRules,
        stock: StockClient,
        clock: Clock,
    ):
        self.session, self.reporting, self.rules = session, reporting, rules
        self.stock, self.clock = stock, clock
        self.quotes, self.approvals = QuoteRepository(session), ApprovalRepository(session)
        self.audit = AuditRepository(session)

    def process(self, drafts: list[DraftQuote], actor: Approver) -> list[RoutingResult]:
        require_specialist(actor)
        now = self.clock.now()
        today = now.astimezone(CENTRAL).date()
        if actor.is_out(today):
            raise AppError("Specialist is out of office", 403)
        prepared = []
        # Validate and contact upstreams before opening the write transaction.
        for draft in drafts:
            if draft.created_at > now:
                raise AppError(f"{draft.draft_id}: source timestamp is in the future")
            customer = self.reporting.customer(draft.customer_id)
            price = PricingService(self.reporting, self.rules).calculate(draft, now)
            approver = RoutingService(self.rules, self.reporting.approvers).resolve(
                price.net_total,
                price.effective_discount,
                customer.region,
                today,
            )
            prepared.append((draft, price, approver))
        part_numbers = [
            line.original.part_number for _, price, _ in prepared for line in price.lines
        ]
        stock = self.stock.fetch(part_numbers)
        results = []
        with self.session.begin():
            for draft, price, approver in prepared:
                payload = draft.model_dump(mode="json")
                payload_hash = digest(payload)
                existing = self.quotes.get(draft.draft_id)
                if existing:
                    if existing.payload_hash != payload_hash:
                        raise AppError("Draft ID already exists with a different payload", 409)
                    self.audit.append(
                        existing.draft_id,
                        actor.approver_id,
                        "draft_replayed",
                        None,
                        {"workflow_status": existing.workflow_status},
                        now.isoformat(),
                    )
                    results.append(routing_result(existing))
                    continue
                fingerprint = line_fingerprint(draft)
                since = (
                    (now - timedelta(hours=self.rules.duplicate_window_hours))
                    .astimezone(UTC)
                    .isoformat()
                )
                duplicate = self.quotes.find_duplicate(
                    draft.rfq_id,
                    fingerprint,
                    since,
                    now.astimezone(UTC).isoformat(),
                )
                if duplicate and duplicate.customer_id != draft.customer_id:
                    raise AppError("Duplicate RFQ/lines conflict with a different customer", 409)
                flags = list(price.flags)
                unavailable = False
                for line in price.lines:
                    evidence = stock[line.original.part_number]
                    line.stock = evidence
                    if evidence.status == "unavailable":
                        unavailable = True
                    elif evidence.status == "not_found":
                        flags.append(
                            ReviewFlag(
                                line=line.original.line, reason="Part not found in stock API"
                            )
                        )
                    else:
                        reading = evidence.reading
                        if sum(reading.warehouses.values()) == 0:
                            flags.append(
                                ReviewFlag(
                                    line=line.original.line, reason="Out of stock in all warehouses"
                                )
                            )
                        if now - reading.as_of > timedelta(hours=self.rules.stock_max_age_hours):
                            flags.append(
                                ReviewFlag(
                                    line=line.original.line,
                                    reason="Stock reading older than freshness limit",
                                )
                            )
                        if reading.as_of > now:
                            flags.append(
                                ReviewFlag(
                                    line=line.original.line,
                                    reason="Stock timestamp is in the future",
                                )
                            )
                if unavailable:
                    flags.append(ReviewFlag(line=None, reason="Stock unavailable after retries"))
                timestamp = now.isoformat()
                quote = QuoteProcessed(
                    draft_id=draft.draft_id,
                    rfq_id=draft.rfq_id,
                    customer_id=draft.customer_id,
                    fingerprint=fingerprint,
                    payload_hash=payload_hash,
                    source_created_at=draft.created_at.astimezone(UTC).isoformat(),
                    original_draft=payload,
                    processed_lines=[line.model_dump(mode="json") for line in price.lines],
                    review_flags=[flag.model_dump() for flag in flags],
                    net_total_cents=int(price.net_total * 100),
                    effective_discount_pct=str(money(price.effective_discount)),
                    routing_status="duplicate"
                    if duplicate
                    else "approver_required"
                    if approver
                    else "specialist_only",
                    workflow_status="duplicate" if duplicate else "awaiting_specialist_review",
                    approver_id=None if duplicate else approver,
                    duplicate_of=duplicate.draft_id if duplicate else None,
                    rules_snapshot=self.rules.model_dump(mode="json"),
                    reporting_exported_at=self.reporting.exported_at.isoformat(),
                    processed_at=timestamp,
                    updated_at=timestamp,
                )
                self.quotes.add(quote)
                if not duplicate:
                    self.approvals.add(quote.draft_id, "specialist_review", None, timestamp)
                self.audit.append(
                    quote.draft_id,
                    actor.approver_id,
                    "duplicate_detected" if duplicate else "draft_processed",
                    None,
                    {
                        "workflow_status": quote.workflow_status,
                        "routing": routing_result(quote).model_dump(mode="json"),
                        "stock_attempts": {
                            pn: stock[pn].attempts
                            for pn in dict.fromkeys(
                                line.original.part_number for line in price.lines
                            )
                        },
                    },
                    timestamp,
                )
                results.append(routing_result(quote))
        return results

    def detail(self, quote_id: str) -> QuoteDetail:
        quote = self.quotes.get(quote_id)
        if not quote:
            raise AppError("Quote not found", 404)
        return QuoteDetail(
            routing=routing_result(quote),
            workflow_status=quote.workflow_status,
            version=quote.version,
            original_draft=quote.original_draft,
            lines=quote.processed_lines,
            rules_snapshot=quote.rules_snapshot,
            reporting_exported_at=quote.reporting_exported_at,
            approvals=[ApprovalView.model_validate(row) for row in self.approvals.list(quote_id)],
            processed_at=quote.processed_at,
            updated_at=quote.updated_at,
            approved_at=quote.approved_at,
        )
