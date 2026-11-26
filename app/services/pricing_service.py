from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from app.core.config import ApprovalRules
from app.core.exceptions import AppError
from app.integrations.reporting_reader import ReportingReader
from app.schemas.quote import DraftQuote, ProcessedLine, ReviewFlag

CENT = Decimal("0.01")
CENTRAL = ZoneInfo("America/Chicago")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class PricedQuote:
    lines: list[ProcessedLine]
    flags: list[ReviewFlag]
    net_total: Decimal
    effective_discount: Decimal


class PricingService:
    def __init__(self, reporting: ReportingReader, rules: ApprovalRules):
        self.reporting, self.rules = reporting, rules

    def calculate(self, draft: DraftQuote, now: datetime) -> PricedQuote:
        today = now.astimezone(CENTRAL).date()
        lines, flags = [], []
        list_total = Decimal(0)
        for line in draft.lines:
            product = self.reporting.product(line.part_number)
            if product.unit != line.unit:
                raise AppError(f"Line {line.line}: unit does not match reporting product")
            contracts = [
                c
                for c in self.reporting.contracts
                if c.customer_id == draft.customer_id and c.part_number == line.part_number
            ]
            valid = [c for c in contracts if c.valid_from <= today <= c.valid_to]
            if len(valid) > 1:
                raise AppError(f"Line {line.line}: overlapping contracts require manual resolution")
            price = valid[0].contract_price if valid else product.list_price
            if not valid and any(c.valid_to < today for c in contracts):
                flags.append(ReviewFlag(line=line.line, reason="Expired contract; list price used"))
            if product.status != "active":
                flags.append(
                    ReviewFlag(
                        line=line.line,
                        reason=f"Product {product.status}; replacement {product.replaced_by or 'unspecified'} requires review",
                    )
                )
            if line.extraction_confidence < self.rules.confidence_min:
                flags.append(
                    ReviewFlag(
                        line=line.line,
                        reason=f"Extraction confidence {line.extraction_confidence}",
                    )
                )
            list_total += line.quantity * product.list_price
            lines.append(
                ProcessedLine(
                    original=line,
                    list_unit_price=product.list_price,
                    selected_unit_price=price,
                    price_source="contract" if valid else "list",
                    net_line_total=money(
                        line.quantity * price * (1 - draft.proposed_discount_pct / 100)
                    ),
                )
            )
        if now - self.reporting.exported_at > timedelta(hours=self.rules.reporting_max_age_hours):
            flags.append(
                ReviewFlag(
                    line=None, reason="Reporting export older than freshness limit; confirm pricing"
                )
            )
        if self.reporting.exported_at > now:
            flags.append(
                ReviewFlag(
                    line=None, reason="Reporting export timestamp is in the future; confirm pricing"
                )
            )
        net = sum((line.net_line_total for line in lines), Decimal(0))
        return PricedQuote(lines, flags, net, 100 * (1 - net / list_total))
