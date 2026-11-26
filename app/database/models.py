from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class QuoteProcessed(Base):
    __tablename__ = "quote_processed"

    draft_id: Mapped[str] = mapped_column(String, primary_key=True)
    rfq_id: Mapped[str] = mapped_column(String, index=True)
    customer_id: Mapped[str] = mapped_column(String)
    fingerprint: Mapped[str] = mapped_column(String, index=True)
    payload_hash: Mapped[str] = mapped_column(String)
    source_created_at: Mapped[str] = mapped_column(String, index=True)
    original_draft: Mapped[dict[str, Any]] = mapped_column(JSON)
    processed_lines: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    review_flags: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    net_total_cents: Mapped[int] = mapped_column(Integer)
    effective_discount_pct: Mapped[str] = mapped_column(String)
    routing_status: Mapped[str] = mapped_column(String, index=True)
    workflow_status: Mapped[str] = mapped_column(String, index=True)
    approver_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    duplicate_of: Mapped[str | None] = mapped_column(
        ForeignKey("quote_processed.draft_id"),
        nullable=True,
    )
    rules_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    reporting_exported_at: Mapped[str] = mapped_column(String)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    processed_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)
    approved_at: Mapped[str | None] = mapped_column(String, nullable=True)
    __mapper_args__ = {"version_id_col": version}


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (UniqueConstraint("quote_id", "quote_version", "stage"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    quote_id: Mapped[str] = mapped_column(ForeignKey("quote_processed.draft_id"), index=True)
    quote_version: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String)
    assigned_approver_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="pending")
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    comment: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_at: Mapped[str] = mapped_column(String)
    decided_at: Mapped[str | None] = mapped_column(String, nullable=True)


class AuditTransaction(Base):
    __tablename__ = "audit_transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    quote_id: Mapped[str] = mapped_column(ForeignKey("quote_processed.draft_id"), index=True)
    actor_id: Mapped[str] = mapped_column(String)
    action: Mapped[str] = mapped_column(String)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict[str, Any]] = mapped_column(JSON)
    occurred_at: Mapped[str] = mapped_column(String)
