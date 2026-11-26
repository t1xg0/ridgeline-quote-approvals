from datetime import UTC, datetime

from pydantic import AwareDatetime, TypeAdapter


class Clock:
    def __init__(self, fixed: str | datetime | None = None):
        self.fixed = TypeAdapter(AwareDatetime).validate_python(fixed) if fixed else None

    def now(self) -> datetime:
        return self.fixed or datetime.now(UTC)
