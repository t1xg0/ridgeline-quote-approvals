import os
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.exceptions import DataUnavailable

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseModel):
    database_url: str = "sqlite:///./var/quotes.db"
    reporting_dir: Path = ROOT / "data-pack_platform/reporting_db"
    rules_path: Path = ROOT / "config/approval_rules.json"
    stock_api_url: str = "http://127.0.0.1:8080"
    current_time: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        names = {
            "database_url": "DATABASE_URL",
            "reporting_dir": "REPORTING_DIR",
            "rules_path": "RULES_PATH",
            "stock_api_url": "STOCK_API_URL",
            "current_time": "CURRENT_TIME",
        }
        return cls(**{key: os.environ[name] for key, name in names.items() if os.getenv(name)})


class ApprovalRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = Field(min_length=1)
    specialist_discount_max_pct: Decimal = Field(ge=0, le=100)
    regional_discount_max_pct: Decimal = Field(ge=0, le=100)
    manager_net_total_threshold: Decimal = Field(gt=0)
    confidence_min: Decimal = Field(ge=0, le=1)
    stock_max_age_hours: float = Field(gt=0)
    reporting_max_age_hours: float = Field(gt=0)
    duplicate_window_hours: float = Field(gt=0)
    regional_approvers: dict[str, str]
    vp_approver_id: str = Field(min_length=1)
    stock_timeout_seconds: float = Field(gt=0, le=30)
    stock_max_attempts: int = Field(ge=1, le=6)
    stock_backoff_seconds: float = Field(ge=0, le=10)
    stock_max_backoff_seconds: float = Field(ge=0, le=10)

    @model_validator(mode="after")
    def validate_thresholds(self) -> "ApprovalRules":
        if self.specialist_discount_max_pct >= self.regional_discount_max_pct:
            raise ValueError("Specialist threshold must be below regional threshold")
        if not self.regional_approvers:
            raise ValueError("At least one region must be configured")
        return self


def load_rules(path: Path) -> ApprovalRules:
    try:
        return ApprovalRules.model_validate_json(path.read_text())
    except (OSError, ValueError) as exc:
        raise DataUnavailable("Approval rules are unavailable or invalid") from exc
