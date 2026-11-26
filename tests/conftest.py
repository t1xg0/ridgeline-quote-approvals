import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.cli import SAMPLE_TIME
from app.core.clock import Clock
from app.core.config import ROOT, Settings, load_rules
from app.integrations.reporting_reader import ReportingReader
from app.main import create_app
from app.schemas.quote import DraftBatch


@pytest.fixture
def settings(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text((ROOT / "config/approval_rules.json").read_text())
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'quotes.db'}",
        rules_path=path,
        current_time=SAMPLE_TIME,
    )


@pytest.fixture
def rules(settings):
    return load_rules(settings.rules_path)


@pytest.fixture
def reporting(settings):
    return ReportingReader(settings.reporting_dir)


@pytest.fixture
def drafts():
    return DraftBatch.model_validate_json(
        (ROOT / "data-pack_platform/draft_quotes.json").read_text()
    ).drafts


@pytest.fixture
def stock_fixture():
    return json.loads((ROOT / "data-pack_platform/stock_fixture.json").read_text())


@pytest.fixture
def transport(stock_fixture):
    def respond(request):
        parts = request.url.params["part_numbers"].split(",")
        return httpx.Response(
            200,
            json={
                "items": [stock_fixture[pn] for pn in parts if pn in stock_fixture],
                "not_found": [pn for pn in parts if pn not in stock_fixture],
            },
        )

    return httpx.MockTransport(respond)


@pytest.fixture
def client(settings, transport):
    app = create_app(settings, stock_transport=transport, clock=Clock(SAMPLE_TIME))
    with TestClient(app, headers={"X-User-ID": "S01"}) as api:
        yield api


@pytest.fixture
def processed(client, drafts):
    response = client.post(
        "/drafts/process", json={"drafts": [d.model_dump(mode="json") for d in drafts]}
    )
    assert response.status_code == 200, response.text
    return response.json()
