import time
from collections.abc import Callable

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import ApprovalRules
from app.schemas.quote import StockEvidence, StockReading


class StockBatch(BaseModel):
    items: list[StockReading]
    not_found: list[str]


class StockClient:
    def __init__(
        self,
        client: httpx.Client,
        rules: ApprovalRules,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.client, self.rules, self.sleep = client, rules, sleep

    def fetch(self, part_numbers: list[str]) -> dict[str, StockEvidence]:
        unique = list(dict.fromkeys(part_numbers))
        result = {}
        for offset in range(0, len(unique), 50):
            result.update(self._fetch_batch(unique[offset : offset + 50]))
        return result

    def _fetch_batch(self, parts: list[str]) -> dict[str, StockEvidence]:
        for attempt in range(1, self.rules.stock_max_attempts + 1):
            retry_after = 0.0
            try:
                response = self.client.get(
                    "/v1/stock",
                    params={"part_numbers": ",".join(parts)},
                    timeout=self.rules.stock_timeout_seconds,
                )
                if response.status_code == 200:
                    batch = StockBatch.model_validate(response.json())
                    readings = {item.part_number: item for item in batch.items}
                    if (
                        len(readings) != len(batch.items)
                        or set(readings) & set(batch.not_found)
                        or set(readings) | set(batch.not_found) != set(parts)
                    ):
                        raise ValueError("Incomplete or inconsistent stock response")
                    return {
                        pn: StockEvidence(
                            status="available" if pn in readings else "not_found",
                            reading=readings.get(pn),
                            attempts=attempt,
                        )
                        for pn in parts
                    }
                if response.status_code not in (408, 429) and response.status_code < 500:
                    break
                try:
                    retry_after = float(response.json().get("retry_after_seconds", 0))
                except (ValueError, TypeError, AttributeError):
                    retry_after = 0.0
            except (httpx.RequestError, ValidationError, ValueError):
                pass
            if attempt < self.rules.stock_max_attempts:
                delay = max(retry_after, self.rules.stock_backoff_seconds * 2 ** (attempt - 1))
                self.sleep(min(delay, self.rules.stock_max_backoff_seconds))
        return {pn: StockEvidence(status="unavailable", attempts=attempt) for pn in parts}
