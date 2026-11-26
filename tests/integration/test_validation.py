import pytest


def test_identity_required(client):
    client.headers.pop("X-User-ID")
    assert client.get("/quotes").status_code == 401
    assert client.get("/quotes", headers={"X-User-ID": "unknown"}).status_code == 401


def test_manager_cannot_ingest(client, drafts):
    assert (
        client.post(
            "/drafts/process",
            headers={"X-User-ID": "U01"},
            json={"drafts": [drafts[0].model_dump(mode="json")]},
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "change",
    [
        "zero_quantity",
        "fractional_quantity",
        "discount",
        "confidence",
        "naive_timestamp",
        "duplicate_line",
        "unknown_customer",
        "unknown_product",
        "future_timestamp",
        "unit",
    ],
)
def test_invalid_draft_does_not_persist(client, drafts, change):
    payload = drafts[0].model_dump(mode="json")
    if change == "zero_quantity":
        payload["lines"][0]["quantity"] = 0
    elif change == "fractional_quantity":
        payload["lines"][0]["quantity"] = 1.5
    elif change == "discount":
        payload["proposed_discount_pct"] = 101
    elif change == "confidence":
        payload["lines"][0]["extraction_confidence"] = -1
    elif change == "naive_timestamp":
        payload["created_at"] = "2026-10-12T08:00:00"
    elif change == "duplicate_line":
        payload["lines"][1]["line"] = 1
    elif change == "unknown_customer":
        payload["customer_id"] = "MISSING"
    elif change == "unknown_product":
        payload["lines"][0]["part_number"] = "MISSING"
    elif change == "future_timestamp":
        payload["created_at"] = "2026-10-13T08:00:00-05:00"
    else:
        payload["lines"][0]["unit"] = "BX"
    assert client.post("/drafts/process", json={"drafts": [payload]}).status_code == 422
    assert client.get("/quotes").json() == []


def test_missing_quote_and_audit(client):
    assert client.get("/quotes/MISSING").status_code == 404
    assert client.get("/quotes/MISSING/audit").status_code == 404


def test_queue_filters(client, processed):
    queue = client.get(
        "/quotes", params={"approver_id": "U04", "workflow_status": "awaiting_specialist_review"}
    ).json()
    assert [quote["routing"]["draft_id"] for quote in queue] == ["DQ-24106", "DQ-24109"]


def test_invalid_rules_fail_closed(client, settings, drafts):
    settings.rules_path.write_text('{"version":"bad"}')
    assert (
        client.post(
            "/drafts/process", json={"drafts": [drafts[0].model_dump(mode="json")]}
        ).status_code
        == 503
    )
