"""Acceptance evidence across HTTP, persistence, source data, and generated output."""

import csv
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import timedelta
from http.server import ThreadingHTTPServer
from threading import Thread

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.cli import SAMPLE_TIME
from app.core.clock import Clock
from app.core.config import ROOT
from app.database.models import Approval, QuoteProcessed
from app.main import create_app


def copy_reporting(settings, tmp_path):
    destination = tmp_path / "reporting"
    shutil.copytree(settings.reporting_dir, destination)
    settings.reporting_dir = destination
    return destination


def rewrite_csv(path, change):
    with path.open(newline="") as source:
        reader = csv.DictReader(source)
        fields = reader.fieldnames
        rows = list(reader)
    for row in rows:
        change(row)
    with path.open("w", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_uses_configured_reporting_prices_without_modifying_sources(
    settings, transport, drafts, tmp_path
):
    directory = copy_reporting(settings, tmp_path)

    def change_price(row):
        if row["part_number"] == drafts[0].lines[0].part_number:
            row["list_price"] = "100.00"

    rewrite_csv(directory / "products.csv", change_price)
    original = {path.name: path.read_bytes() for path in directory.iterdir()}
    requests = []

    def record_request(request):
        requests.append((request.method, request.url.path))
        return transport.handle_request(request)

    with TestClient(
        create_app(settings, stock_transport=httpx.MockTransport(record_request)),
        headers={"X-User-ID": "S01"},
    ) as api:
        response = api.post("/drafts/process", json={"drafts": [drafts[0].model_dump(mode="json")]})
        assert response.status_code == 200
        detail = api.get("/quotes/DQ-24101").json()
        assert detail["lines"][0]["selected_unit_price"] == "100.00"
        assert detail["routing"]["net_total"] != 435.23
        decision = api.post(
            "/quotes/DQ-24101/decisions",
            json={"decision": "approve", "expected_version": detail["version"]},
        )
        assert decision.status_code == 200
    assert requests and all(method == "GET" and path == "/v1/stock" for method, path in requests)
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == original


def test_stale_pricing_is_visible_and_requires_specialist_confirmation(
    settings, transport, drafts, tmp_path
):
    directory = copy_reporting(settings, tmp_path)
    metadata_path = directory / "export_metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["exported_at"] = (Clock(SAMPLE_TIME).now() - timedelta(hours=37)).isoformat()
    metadata_path.write_text(json.dumps(metadata))
    with TestClient(
        create_app(settings, stock_transport=transport), headers={"X-User-ID": "S01"}
    ) as api:
        response = api.post("/drafts/process", json={"drafts": [drafts[0].model_dump(mode="json")]})
        assert response.status_code == 200
        flags = response.json()[0]["specialist_review_flags"]
        assert any(flag["line"] is None and "confirm pricing" in flag["reason"] for flag in flags)
        detail = api.get("/quotes/DQ-24101").json()
        assert detail["workflow_status"] == "awaiting_specialist_review"
        assert detail["reporting_exported_at"] == metadata["exported_at"]
        decision = {"decision": "approve", "expected_version": detail["version"]}
        assert api.post("/quotes/DQ-24101/decisions", json=decision).status_code == 422
        decision.update(
            confirmed_flags=True, comment="Confirmed current prices with pricing specialist"
        )
        approved = api.post("/quotes/DQ-24101/decisions", json=decision)
        assert approved.status_code == 200
        assert approved.json()["workflow_status"] == "approved"
        assert approved.json()["routing"]["specialist_review_flags"] == flags
        audit = api.get("/quotes/DQ-24101/audit").json()[-1]
        assert audit["after"]["confirmed_flags"] is True
        assert audit["after"]["comment"] == decision["comment"]


@pytest.mark.parametrize("failure", ["missing_products", "invalid_metadata"])
def test_unavailable_reporting_never_invents_prices_or_persists_quotes(
    settings, transport, drafts, tmp_path, failure
):
    directory = copy_reporting(settings, tmp_path)
    if failure == "missing_products":
        (directory / "products.csv").unlink()
    else:
        (directory / "export_metadata.json").write_text("invalid JSON")
    with TestClient(
        create_app(settings, stock_transport=transport), headers={"X-User-ID": "S01"}
    ) as api:
        response = api.post("/drafts/process", json={"drafts": [drafts[0].model_dump(mode="json")]})
        assert response.status_code == 503
        assert "Reporting snapshot" in response.json()["detail"]
        with api.app.state.sessions() as session:
            assert session.scalar(select(func.count()).select_from(QuoteProcessed)) == 0


@pytest.mark.parametrize("elapsed,duplicate", [(24, True), (24 + 1 / 3600, False)])
def test_duplicate_window_exact_boundary(client, processed, drafts, elapsed, duplicate):
    now = drafts[0].created_at + timedelta(hours=elapsed)
    client.app.state.clock = Clock(now)
    payload = drafts[0].model_dump(mode="json")
    payload.update(draft_id="BOUNDARY", created_at=now.isoformat())
    response = client.post("/drafts/process", json={"drafts": [payload]})
    assert response.status_code == 200
    result = response.json()[0]
    assert result["duplicate_of"] == ("DQ-24101" if duplicate else None)
    assert (result["status"] == "duplicate") == duplicate
    detail = client.get("/quotes/BOUNDARY").json()
    assert len(detail["approvals"]) == (0 if duplicate else 1)


def test_quotes_decisions_and_audit_survive_application_restart(settings, transport, drafts):
    with TestClient(
        create_app(settings, stock_transport=transport), headers={"X-User-ID": "S01"}
    ) as api:
        assert (
            api.post(
                "/drafts/process", json={"drafts": [drafts[0].model_dump(mode="json")]}
            ).status_code
            == 200
        )
        assert (
            api.post(
                "/quotes/DQ-24101/decisions", json={"decision": "approve", "expected_version": 1}
            ).status_code
            == 200
        )
        before = api.get("/quotes/DQ-24101").json()
        audit_before = api.get("/quotes/DQ-24101/audit").json()
    with TestClient(
        create_app(settings, stock_transport=transport), headers={"X-User-ID": "U01"}
    ) as restarted:
        assert restarted.get("/quotes/DQ-24101").json() == before
        assert restarted.get("/quotes/DQ-24101/audit").json() == audit_before
        assert before["workflow_status"] == "approved"
        assert before["approvals"][0]["decided_by"] == "S01"
        assert all(event["occurred_at"] for event in audit_before)


def test_unauthorized_decision_cannot_change_quote_approvals_or_audit(client, processed):
    before = client.get("/quotes/DQ-24101").json()
    events = client.get("/quotes/DQ-24101/audit").json()
    response = client.post(
        "/quotes/DQ-24101/decisions",
        headers={"X-User-ID": "U01"},
        json={"decision": "approve", "expected_version": before["version"]},
    )
    assert response.status_code == 403
    assert client.get("/quotes/DQ-24101").json() == before
    assert client.get("/quotes/DQ-24101/audit").json() == events


def test_vp_authorization_still_requires_human_specialist_final_signoff(client, processed):
    quote_id = "DQ-24104"
    review = client.post(
        f"/quotes/{quote_id}/decisions",
        json={
            "decision": "approve",
            "expected_version": 1,
            "confirmed_flags": True,
            "comment": "Warehouse confirmed current hydraulic oil stock",
        },
    )
    assert review.status_code == 200
    authorized = client.post(
        f"/quotes/{quote_id}/decisions",
        headers={"X-User-ID": "U05"},
        json={"decision": "approve", "expected_version": review.json()["version"]},
    )
    assert authorized.status_code == 200
    assert authorized.json()["workflow_status"] == "awaiting_specialist_final"
    assert authorized.json()["approved_at"] is None
    decision = {
        "decision": "approve",
        "expected_version": authorized.json()["version"],
        "confirmed_flags": True,
        "comment": "Final quote checked against confirmed stock",
    }
    assert (
        client.post(
            f"/quotes/{quote_id}/decisions",
            headers={"X-User-ID": "U05"},
            json=decision,
        ).status_code
        == 403
    )
    final = client.post(
        f"/quotes/{quote_id}/decisions",
        headers={"X-User-ID": "S02"},
        json=decision,
    )
    assert final.status_code == 200
    assert final.json()["workflow_status"] == "approved"
    assert [row["decided_by"] for row in final.json()["approvals"]] == ["S01", "U05", "S02"]


def test_cli_generates_required_file_using_http_and_preserves_replays(
    settings, tmp_path, monkeypatch
):
    # Exercise the supplied mock over a real socket, with no fixed-port dependency.
    monkeypatch.setenv("MOCK_FAILURE_RATE", "0")
    monkeypatch.setenv("MOCK_LATENCY_MS", "0")
    spec = importlib.util.spec_from_file_location(
        "sample_stock_mock", ROOT / "data-pack_platform/mock_stock_api.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    server = ThreadingHTTPServer(("127.0.0.1", 0), module.H)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    output = tmp_path / "outputs/routing_results.json"
    environment = os.environ | {
        "DATABASE_URL": settings.database_url,
        "REPORTING_DIR": str(settings.reporting_dir),
        "RULES_PATH": str(settings.rules_path),
        "STOCK_API_URL": f"http://127.0.0.1:{server.server_port}",
    }
    try:
        for _ in range(2):
            result = subprocess.run(
                [sys.executable, "-m", "app.cli", "--as-of", SAMPLE_TIME, "--output", str(output)],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert result.returncode == 0, result.stderr
            assert json.loads(output.read_text()) == json.loads(
                (ROOT / "outputs/routing_results.json").read_text()
            )
        with TestClient(create_app(settings), headers={"X-User-ID": "S01"}) as api:
            with api.app.state.sessions() as session:
                assert session.scalar(select(func.count()).select_from(QuoteProcessed)) == 10
                assert session.scalar(select(func.count()).select_from(Approval)) == 9
            events = api.get("/quotes/DQ-24102/audit").json()
            assert [event["action"] for event in events] == ["draft_processed", "draft_replayed"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
