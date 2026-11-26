from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.cli import SAMPLE_TIME
from app.core.clock import Clock
from app.integrations.reporting_reader import Contract
from app.services.pricing_service import PricingService


def test_contract_discount_escalates_to_vp(reporting, rules, drafts):
    priced = PricingService(reporting, rules).calculate(drafts[2], Clock(SAMPLE_TIME).now())
    assert priced.net_total == Decimal("728.80")
    assert priced.effective_discount > 25
    assert priced.lines[0].price_source == "contract"


def test_expired_contract_falls_back_to_list_and_flags(reporting, rules, drafts):
    priced = PricingService(reporting, rules).calculate(drafts[6], Clock(SAMPLE_TIME).now())
    assert priced.lines[0].price_source == "list"
    assert any(flag.line == 1 and "Expired contract" in flag.reason for flag in priced.flags)
    assert priced.effective_discount > 15


@pytest.mark.parametrize("today", [date(2026, 10, 1), date(2026, 10, 12)])
def test_contract_validity_endpoints_inclusive(reporting, rules, drafts, today):
    draft = drafts[0].model_copy(deep=True)
    draft.lines = draft.lines[:1]
    reporting.contracts = [
        Contract(
            customer_id=draft.customer_id,
            part_number=draft.lines[0].part_number,
            contract_price="5.00",
            valid_from=date(2026, 10, 1),
            valid_to=date(2026, 10, 12),
        )
    ]
    now = Clock(f"{today}T09:30:00-05:00").now()
    assert PricingService(reporting, rules).calculate(draft, now).lines[0].selected_unit_price == 5


@pytest.mark.parametrize("age,stale", [(24, False), (31.5, False), (36, False), (36.001, True)])
def test_reporting_freshness(reporting, rules, drafts, age, stale):
    now = Clock(SAMPLE_TIME).now()
    reporting.exported_at = now - timedelta(hours=age)
    priced = PricingService(reporting, rules).calculate(drafts[0], now)
    assert (
        any(flag.line is None and "Reporting export older" in flag.reason for flag in priced.flags)
        == stale
    )


@pytest.mark.parametrize("confidence,flagged", [("0.8499", True), ("0.85", False)])
def test_confidence_boundary(reporting, rules, drafts, confidence, flagged):
    draft = drafts[0].model_copy(deep=True)
    draft.lines[0].extraction_confidence = Decimal(confidence)
    priced = PricingService(reporting, rules).calculate(draft, Clock(SAMPLE_TIME).now())
    assert any("confidence" in flag.reason for flag in priced.flags) == flagged


def test_round_half_up_per_line(reporting, rules, drafts):
    draft = drafts[0].model_copy(deep=True)
    draft.lines = draft.lines[:1]
    draft.lines[0].quantity = 1
    draft.proposed_discount_pct = Decimal(50)
    reporting.products[draft.lines[0].part_number].list_price = Decimal("0.05")
    assert PricingService(reporting, rules).calculate(
        draft, Clock(SAMPLE_TIME).now()
    ).net_total == Decimal("0.03")
