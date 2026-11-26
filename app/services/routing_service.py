from datetime import date
from decimal import Decimal

from app.core.config import ApprovalRules
from app.core.exceptions import DataUnavailable
from app.integrations.reporting_reader import Approver


class RoutingService:
    def __init__(self, rules: ApprovalRules, approvers: dict[str, Approver]):
        self.rules, self.approvers = rules, approvers

    def resolve(
        self, net_total: Decimal, effective_discount: Decimal, region: str, today: date
    ) -> str | None:
        if effective_discount > self.rules.regional_discount_max_pct:
            primary = self.rules.vp_approver_id
        elif (
            effective_discount > self.rules.specialist_discount_max_pct
            or net_total >= self.rules.manager_net_total_threshold
        ):
            primary = self.rules.regional_approvers.get(region)
            if not primary:
                raise DataUnavailable(f"No regional approver configured for {region}")
        else:
            return None
        return self.available_approver(primary, today)

    def available_approver(self, primary: str, today: date) -> str:
        seen = set()
        candidate = primary
        while candidate:
            if candidate in seen:
                raise DataUnavailable("Approver backup cycle detected; manual routing required")
            seen.add(candidate)
            approver = self.approvers.get(candidate)
            if not approver:
                raise DataUnavailable(f"Configured approver {candidate} not found")
            if not approver.is_out(today):
                return candidate
            candidate = approver.backup_approver_id
        raise DataUnavailable("No available approver or backup; manual routing required")
