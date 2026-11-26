from sqlalchemy.orm import Session

from app.core.clock import Clock
from app.core.exceptions import AppError
from app.integrations.reporting_reader import Approver
from app.repositories.approval_repository import ApprovalRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.quote_repository import QuoteRepository
from app.schemas.approval import DecisionRequest
from app.services.pricing_service import CENTRAL
from app.services.quote_service import require_specialist


class ApprovalService:
    def __init__(self, session: Session, clock: Clock):
        self.session, self.clock = session, clock
        self.quotes, self.approvals = QuoteRepository(session), ApprovalRepository(session)
        self.audit = AuditRepository(session)

    def decide(self, quote_id: str, request: DecisionRequest, actor: Approver) -> None:
        with self.session.begin():
            quote = self.quotes.get(quote_id)
            if not quote:
                raise AppError("Quote not found", 404)
            if quote.version != request.expected_version:
                raise AppError("Quote version changed; reload before deciding", 409)
            pending = self.approvals.pending(quote_id)
            if not pending:
                raise AppError("Quote has no pending approval", 409)
            now = self.clock.now()
            if actor.is_out(now.astimezone(CENTRAL).date()):
                raise AppError("Approver is out of office", 403)
            if pending.stage.startswith("specialist"):
                require_specialist(actor)
                if request.decision == "approve" and quote.review_flags:
                    if not request.confirmed_flags or not request.comment.strip():
                        raise AppError(
                            "Confirm review flags and document their resolution before approval"
                        )
            elif pending.assigned_approver_id != actor.approver_id:
                raise AppError("Only the routed approver can decide this stage", 403)
            before = {
                "workflow_status": quote.workflow_status,
                "version": quote.version,
                "approval_status": pending.status,
            }
            timestamp = now.isoformat()
            pending.status = "approved" if request.decision == "approve" else "rejected"
            pending.decided_by, pending.comment, pending.decided_at = (
                actor.approver_id,
                request.comment,
                timestamp,
            )
            if request.decision == "reject":
                quote.workflow_status = "rejected"
            elif pending.stage == "specialist_review" and quote.approver_id:
                quote.workflow_status = "awaiting_approver"
                self.approvals.add(quote_id, "authorization", quote.approver_id, timestamp)
            elif pending.stage == "authorization":
                quote.workflow_status = "awaiting_specialist_final"
                self.approvals.add(quote_id, "specialist_final", None, timestamp)
            else:
                quote.workflow_status = "approved"
                quote.approved_at = timestamp
            quote.updated_at = timestamp
            # Flush the versioned quote update before committing any decision or audit event.
            self.session.flush()
            self.audit.append(
                quote_id,
                actor.approver_id,
                f"{pending.stage}_{pending.status}",
                before,
                {
                    "workflow_status": quote.workflow_status,
                    "version": quote.version,
                    "approval_id": pending.id,
                    "approval_status": pending.status,
                    "comment": request.comment,
                    "confirmed_flags": request.confirmed_flags,
                },
                timestamp,
            )
