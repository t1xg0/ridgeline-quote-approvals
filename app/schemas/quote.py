from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    model_validator,
)

PositiveInt = Annotated[int, Field(gt=0, strict=True)]
Identifier = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class DraftLine(Schema):
    line: PositiveInt
    part_number: Identifier
    description: str = Field(default="", max_length=1000)
    quantity: PositiveInt
    unit: str = Field(min_length=1, max_length=20)
    extraction_confidence: Decimal = Field(ge=0, le=1)


class DraftQuote(Schema):
    draft_id: Identifier
    rfq_id: Identifier
    customer_id: Identifier
    created_at: AwareDatetime
    prepared_by: Identifier
    proposed_discount_pct: Decimal = Field(ge=0, le=100)
    lines: list[DraftLine] = Field(min_length=1, max_length=500)
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def unique_lines(self) -> "DraftQuote":
        if len({line.line for line in self.lines}) != len(self.lines):
            raise ValueError("Line numbers must be unique")
        return self


class DraftBatch(Schema):
    drafts: list[DraftQuote] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_ids(self) -> "DraftBatch":
        if len({draft.draft_id for draft in self.drafts}) != len(self.drafts):
            raise ValueError("Draft IDs must be unique within a batch")
        return self


class ReviewFlag(Schema):
    line: int | None
    reason: str


class StockReading(Schema):
    part_number: Identifier
    warehouses: dict[str, Annotated[int, Field(ge=0, strict=True)]] = Field(min_length=1)
    as_of: AwareDatetime


class StockEvidence(Schema):
    status: Literal["available", "not_found", "unavailable"]
    reading: StockReading | None = None
    attempts: int = Field(ge=1)


class ProcessedLine(Schema):
    original: DraftLine
    list_unit_price: Decimal
    selected_unit_price: Decimal
    price_source: Literal["list", "contract"]
    net_line_total: Decimal
    stock: StockEvidence | None = None


class RoutingResult(Schema):
    draft_id: str
    status: Literal["specialist_only", "approver_required", "duplicate"]
    net_total: Decimal
    effective_discount_pct: Decimal
    approver_id: str | None
    specialist_review_flags: list[ReviewFlag]
    duplicate_of: str | None

    @field_serializer("net_total", "effective_discount_pct", when_used="json")
    def numeric_output(self, value: Decimal) -> float:
        return float(value)
