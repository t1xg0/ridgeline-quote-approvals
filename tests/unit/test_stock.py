import httpx
import pytest

from app.integrations.stock_client import StockClient


def test_transient_failure_retries_with_bounded_backoff(rules, stock_fixture):
    calls, delays = [], []

    def respond(request):
        calls.append(request)
        assert request.extensions["timeout"]["read"] == rules.stock_timeout_seconds
        if len(calls) < 3:
            return httpx.Response(503, json={"retry_after_seconds": 2})
        return httpx.Response(200, json={"items": [stock_fixture["RL104165"]], "not_found": []})

    with httpx.Client(base_url="http://stock", transport=httpx.MockTransport(respond)) as http:
        result = StockClient(http, rules, sleep=delays.append).fetch(["RL104165"])
    assert result["RL104165"].status == "available"
    assert result["RL104165"].attempts == 3
    assert delays == [2, 2]


@pytest.mark.parametrize("failure", ["503", "timeout", "malformed", "incomplete"])
def test_exhausted_failures_return_unavailable(rules, failure):
    attempts = []

    def respond(request):
        attempts.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("slow upstream", request=request)
        if failure == "503":
            return httpx.Response(503, json={"error": "unavailable"})
        if failure == "malformed":
            return httpx.Response(200, text="not json")
        return httpx.Response(200, json={"items": [], "not_found": []})

    with httpx.Client(base_url="http://stock", transport=httpx.MockTransport(respond)) as http:
        result = StockClient(http, rules, sleep=lambda _: None).fetch(["RL104165"])
    assert len(attempts) == rules.stock_max_attempts
    assert result["RL104165"].status == "unavailable"


def test_missing_part_is_distinct_from_outage(rules):
    def respond(_request):
        return httpx.Response(200, json={"items": [], "not_found": ["MISSING"]})

    with httpx.Client(base_url="http://stock", transport=httpx.MockTransport(respond)) as http:
        evidence = StockClient(http, rules).fetch(["MISSING"])["MISSING"]
    assert evidence.status == "not_found"
    assert evidence.attempts == 1


def test_batches_at_most_50_unique_parts(rules):
    sizes = []

    def respond(request):
        parts = request.url.params["part_numbers"].split(",")
        sizes.append(len(parts))
        return httpx.Response(200, json={"items": [], "not_found": parts})

    with httpx.Client(base_url="http://stock", transport=httpx.MockTransport(respond)) as http:
        results = StockClient(http, rules).fetch([f"P{i}" for i in range(120)] + ["P0"])
    assert sizes == [50, 50, 20]
    assert len(results) == 120
