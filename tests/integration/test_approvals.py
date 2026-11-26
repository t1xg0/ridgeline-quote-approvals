import pytest
from sqlalchemy import func, select

from app.database.models import Approval, AuditTransaction
from app.repositories.audit_repository import AuditRepository


def decide(client, quote_id, user="S01", **changes):
    detail = client.get(f"/quotes/{quote_id}").json()
    body = {"decision": "approve", "expected_version": detail["version"], **changes}
    return client.post(f"/quotes/{quote_id}/decisions", headers={"X-User-ID": user}, json=body)


def test_specialist_only_needs_human_approval(client, processed):
    assert client.get("/quotes/DQ-24101").json()["approved_at"] is None
    result = decide(client, "DQ-24101")
    assert result.status_code == 200
    assert result.json()["workflow_status"] == "approved"
    assert result.json()["approved_at"] is not None
    assert decide(client, "DQ-24101").status_code == 409


def test_manager_requires_review_then_authorization_then_final_signoff(client, processed):
    assert decide(client, "DQ-24106", "U04").status_code == 403
    review = decide(client, "DQ-24106")
    assert review.status_code == 200
    assert review.json()["workflow_status"] == "awaiting_approver"
    assert decide(client, "DQ-24106", "S02").status_code == 403
    assert decide(client, "DQ-24106", "U01").status_code == 403
    authorization = decide(client, "DQ-24106", "U04")
    assert authorization.json()["workflow_status"] == "awaiting_specialist_final"
    final = decide(client, "DQ-24106", "S03")
    assert final.json()["workflow_status"] == "approved"
    assert [a["decided_by"] for a in final.json()["approvals"]] == ["S01", "U04", "S03"]
    events = client.get("/quotes/DQ-24106/audit").json()
    assert len(events) == 4
    assert events[-1]["before"]["workflow_status"] == "awaiting_specialist_final"
    assert events[-1]["after"]["workflow_status"] == "approved"


def test_vp_stage_can_only_be_authorized_by_routed_vp(client, processed):
    assert (
        decide(
            client, "DQ-24104", confirmed_flags=True, comment="Confirmed stock with warehouse"
        ).status_code
        == 200
    )
    assert decide(client, "DQ-24104", "U03").status_code == 403
    assert (
        decide(client, "DQ-24104", "U05").json()["workflow_status"] == "awaiting_specialist_final"
    )


def test_flagged_quote_requires_explicit_confirmation_and_resolution_comment(client, processed):
    assert decide(client, "DQ-24105").status_code == 422
    assert decide(client, "DQ-24105", confirmed_flags=True).status_code == 422
    response = decide(
        client,
        "DQ-24105",
        confirmed_flags=True,
        comment="Confirmed grease case quantity against RFQ",
    )
    assert response.json()["workflow_status"] == "approved"


@pytest.mark.parametrize("quote_id", ["DQ-24101", "DQ-24102"])
def test_specialist_rejection_is_terminal_and_audited(client, processed, quote_id):
    result = decide(client, quote_id, decision="reject", comment="Customer requested withdrawal")
    assert result.json()["workflow_status"] == "rejected"
    assert decide(client, quote_id).status_code == 409
    event = client.get(f"/quotes/{quote_id}/audit").json()[-1]
    assert event["actor_id"] == "S01"
    assert event["after"]["comment"] == "Customer requested withdrawal"


def test_manager_can_reject_after_specialist_review(client, processed):
    decide(client, "DQ-24102")
    assert (
        decide(
            client, "DQ-24102", "U01", decision="reject", comment="Discount exceeds margin"
        ).json()["workflow_status"]
        == "rejected"
    )


def test_stale_version_cannot_double_approve(client, processed):
    assert decide(client, "DQ-24102").status_code == 200
    response = client.post(
        "/quotes/DQ-24102/decisions",
        headers={"X-User-ID": "U01"},
        json={"decision": "approve", "expected_version": 1},
    )
    assert response.status_code == 409


def test_duplicate_has_no_approval_request(client, processed):
    assert client.get("/quotes/DQ-24110").json()["approvals"] == []
    assert decide(client, "DQ-24110").status_code == 409


def test_failed_audit_rolls_back_quote_and_approval(client, processed, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("Simulated audit persistence failure")

    monkeypatch.setattr(AuditRepository, "append", fail)
    with pytest.raises(RuntimeError):
        decide(client, "DQ-24101")
    detail = client.get("/quotes/DQ-24101").json()
    assert detail["workflow_status"] == "awaiting_specialist_review"
    assert detail["version"] == 1
    assert detail["approvals"][0]["status"] == "pending"
    with client.app.state.sessions() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditTransaction)
                .where(AuditTransaction.quote_id == "DQ-24101")
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.count()).select_from(Approval).where(Approval.quote_id == "DQ-24101")
            )
            == 1
        )
