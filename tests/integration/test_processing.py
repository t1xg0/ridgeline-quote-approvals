import json
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app.cli import SAMPLE_TIME
from app.core.clock import Clock
from app.database.models import Approval, AuditTransaction, QuoteProcessed
from app.main import create_app


def test_all_sample_outputs_and_three_tables(client, processed):
    expected = [
        ("specialist_only", 435.23, 8, None),
        ("approver_required", 132.46, 18, "U01"),
        ("approver_required", 728.8, 26.22, "U05"),
        ("approver_required", 2191, 30, "U05"),
        ("specialist_only", 471.2, 5, None),
        ("approver_required", 47652, 5, "U04"),
        ("approver_required", 456.54, 15.38, "U01"),
        ("specialist_only", 1517.4, 10, None),
        ("approver_required", 1409.86, 18.36, "U04"),
        ("duplicate", 132.46, 18, None),
    ]
    assert len(processed) == 10
    for i, (actual, wanted) in enumerate(zip(processed, expected, strict=True), start=1):
        assert actual["draft_id"] == f"DQ-{24100 + i}"
        assert (
            actual["status"],
            actual["net_total"],
            actual["effective_discount_pct"],
            actual["approver_id"],
        ) == wanted
        assert set(actual) == {
            "draft_id",
            "status",
            "net_total",
            "effective_discount_pct",
            "approver_id",
            "specialist_review_flags",
            "duplicate_of",
        }
    assert processed[-1]["duplicate_of"] == "DQ-24102"
    assert [len(row["specialist_review_flags"]) for row in processed] == [
        0,
        0,
        1,
        1,
        1,
        0,
        1,
        1,
        2,
        0,
    ]
    with client.app.state.sessions() as session:
        assert set(inspect(session.bind).get_table_names()) == {
            "quote_processed",
            "approvals",
            "audit_transactions",
        }
        assert len(list(session.scalars(select(QuoteProcessed)))) == 10
        assert len(list(session.scalars(select(Approval)))) == 9
        assert len(list(session.scalars(select(AuditTransaction)))) == 10


def test_same_draft_replay_is_idempotent(client, processed, drafts):
    response = client.post("/drafts/process", json={"drafts": [drafts[1].model_dump(mode="json")]})
    assert response.json()[0] == processed[1]
    detail = client.get("/quotes/DQ-24102").json()
    assert len(detail["approvals"]) == 1
    events = client.get("/quotes/DQ-24102/audit").json()
    assert [e["action"] for e in events] == ["draft_processed", "draft_replayed"]


def test_changed_payload_with_existing_id_conflicts(client, processed, drafts):
    payload = drafts[0].model_dump(mode="json")
    payload["proposed_discount_pct"] = 1
    assert client.post("/drafts/process", json={"drafts": [payload]}).status_code == 409


@pytest.mark.parametrize(
    "change,is_duplicate", [("reorder", True), ("quantity", False), ("rfq", False)]
)
def test_duplicate_identity(client, processed, drafts, change, is_duplicate):
    payload = drafts[0].model_dump(mode="json")
    payload["draft_id"] = "NEW"
    if change == "reorder":
        payload["lines"].reverse()
    elif change == "quantity":
        payload["lines"][0]["quantity"] += 1
    else:
        payload["rfq_id"] = "OTHER"
    result = client.post("/drafts/process", json={"drafts": [payload]}).json()[0]
    assert (result["status"] == "duplicate") == is_duplicate


def test_duplicate_outside_window_creates_new_request(client, processed, drafts):
    client.app.state.clock = Clock("2026-10-13T09:30:01-05:00")
    payload = drafts[0].model_dump(mode="json")
    payload["draft_id"] = "NEW"
    payload["created_at"] = "2026-10-13T09:00:00-05:00"
    result = client.post("/drafts/process", json={"drafts": [payload]}).json()[0]
    assert result["duplicate_of"] is None


@pytest.mark.parametrize("age,stale", [(24, False), (24.001, True)])
def test_stock_freshness_boundary(settings, stock_fixture, drafts, age, stale):
    reading = stock_fixture["RL104165"]
    reading["as_of"] = (Clock(SAMPLE_TIME).now() - timedelta(hours=age)).isoformat()

    def respond(request):
        parts = request.url.params["part_numbers"].split(",")
        return httpx.Response(
            200, json={"items": [stock_fixture[pn] for pn in parts], "not_found": []}
        )

    with TestClient(create_app(settings, stock_transport=httpx.MockTransport(respond))) as api:
        result = api.post(
            "/drafts/process",
            headers={"X-User-ID": "S01"},
            json={"drafts": [drafts[0].model_dump(mode="json")]},
        ).json()[0]
    assert (
        any("Stock reading older" in flag["reason"] for flag in result["specialist_review_flags"])
        == stale
    )


def test_total_stock_outage_still_persists_reviewable_quotes(settings, drafts):
    rule_data = json.loads(settings.rules_path.read_text())
    rule_data["stock_backoff_seconds"] = 0
    settings.rules_path.write_text(json.dumps(rule_data))
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(503, json={"error": "down"})

    with TestClient(create_app(settings, stock_transport=httpx.MockTransport(respond))) as api:
        result = api.post(
            "/drafts/process",
            headers={"X-User-ID": "S01"},
            json={"drafts": [drafts[0].model_dump(mode="json")]},
        )
        assert result.status_code == 200
        assert result.json()[0]["specialist_review_flags"] == [
            {"line": None, "reason": "Stock unavailable after retries"}
        ]
        assert (
            api.get("/quotes/DQ-24101", headers={"X-User-ID": "S01"}).json()["workflow_status"]
            == "awaiting_specialist_review"
        )
    assert len(calls) == 3


def test_rules_reload_without_code_release(client, processed, drafts, settings):
    rules = json.loads(settings.rules_path.read_text())
    rules["specialist_discount_max_pct"] = 5
    rules["version"] = "new-policy"
    settings.rules_path.write_text(json.dumps(rules))
    payload = drafts[0].model_dump(mode="json")
    payload.update(draft_id="NEW", rfq_id="NEW-RFQ")
    result = client.post("/drafts/process", json={"drafts": [payload]}).json()[0]
    assert result["approver_id"] == "U01"
    assert client.get("/quotes/NEW").json()["rules_snapshot"]["version"] == "new-policy"
    assert client.get("/quotes/DQ-24101").json()["rules_snapshot"]["version"] == "2026-10-12"


def test_bad_later_draft_does_not_partially_persist_batch(client, drafts):
    good = drafts[0].model_dump(mode="json")
    bad = drafts[1].model_dump(mode="json")
    bad["lines"][0]["part_number"] = "UNKNOWN"
    assert client.post("/drafts/process", json={"drafts": [good, bad]}).status_code == 422
    assert client.get("/quotes").json() == []
