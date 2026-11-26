from typing import Literal

from pydantic import Field, model_validator

from app.schemas.quote import Schema


class DecisionRequest(Schema):
    decision: Literal["approve", "reject"]
    expected_version: int = Field(ge=1)
    comment: str = Field(default="", max_length=2000)
    confirmed_flags: bool = False

    @model_validator(mode="after")
    def rejection_reason(self) -> "DecisionRequest":
        if self.decision == "reject" and not self.comment.strip():
            raise ValueError("A rejection requires a comment")
        return self


class ApprovalView(Schema):
    id: int
    quote_id: str
    quote_version: int
    stage: str
    assigned_approver_id: str | None
    status: str
    decided_by: str | None
    comment: str | None
    requested_at: str
    decided_at: str | None
