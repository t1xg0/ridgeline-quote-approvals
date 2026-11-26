from datetime import date
from decimal import Decimal

import pytest

from app.core.exceptions import DataUnavailable
from app.services.routing_service import RoutingService


@pytest.mark.parametrize(
    "discount,total,expected",
    [
        ("0", "100", None),
        ("15", "24999.99", None),
        ("15.0001", "100", "U01"),
        ("25", "100", "U01"),
        ("25.0001", "100", "U05"),
        ("5", "25000", "U01"),
        ("30", "50000", "U05"),
    ],
)
def test_tiers_and_exact_boundaries(rules, reporting, discount, total, expected):
    assert (
        RoutingService(rules, reporting.approvers).resolve(
            Decimal(total),
            Decimal(discount),
            "West",
            date(2026, 10, 12),
        )
        == expected
    )


@pytest.mark.parametrize("day,expected", [(11, "U02"), (12, "U04"), (16, "U04"), (17, "U02")])
def test_backup_and_inclusive_absence_dates(rules, reporting, day, expected):
    assert (
        RoutingService(rules, reporting.approvers).resolve(
            Decimal(30000),
            Decimal(5),
            "Central",
            date(2026, 10, day),
        )
        == expected
    )


def test_backup_chain(rules, reporting):
    reporting.approvers["U04"] = reporting.approvers["U04"].model_copy(
        update={
            "out_of_office_from": date(2026, 10, 12),
            "out_of_office_to": date(2026, 10, 12),
        }
    )
    assert (
        RoutingService(rules, reporting.approvers).available_approver("U02", date(2026, 10, 12))
        == "U05"
    )


def test_backup_cycle_is_visible_failure(rules, reporting):
    reporting.approvers["U04"] = reporting.approvers["U04"].model_copy(
        update={
            "backup_approver_id": "U02",
            "out_of_office_from": date(2026, 10, 12),
            "out_of_office_to": date(2026, 10, 12),
        }
    )
    with pytest.raises(DataUnavailable, match="cycle"):
        RoutingService(rules, reporting.approvers).available_approver("U02", date(2026, 10, 12))


def test_unavailable_vp_without_backup(rules, reporting):
    reporting.approvers["U05"] = reporting.approvers["U05"].model_copy(
        update={
            "out_of_office_from": date(2026, 10, 12),
            "out_of_office_to": date(2026, 10, 12),
        }
    )
    with pytest.raises(DataUnavailable, match="No available"):
        RoutingService(rules, reporting.approvers).available_approver("U05", date(2026, 10, 12))
