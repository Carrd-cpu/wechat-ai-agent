import json
from pathlib import Path

import pytest

from agentapp.routing import RoutingDecision
from eval.run_eval import make_router
from eval.run_p7 import Meter, SUITES, load_suite, measure_suite


class MockBackend:
    usage = {"prompt": 100, "cached": 30, "completion": 10}

    def route(self, text, context):
        return RoutingDecision("human-handoff", raw="PRIVATE_RESPONSE")


def _measure(backend):
    router = make_router("triage", "")
    router.model = Meter(backend)
    case = load_suite(*SUITES["fallback"])[0]
    case["turns"][0]["text"] = "后面还有人接手么"
    prices = json.loads((Path(__file__).parents[1] / "eval/pricing.json").read_bytes())
    return measure_suite(router, [case], "deepseek", prices)


def test_remote_cost_and_no_model_state_in_results():
    result = _measure(MockBackend())
    assert "PRIVATE_RESPONSE" not in json.dumps(result)
    summary = result["summary"]
    assert summary["fallback_model_calls"] == summary["tasks_passed"] == 1
    assert summary["local_model_calls"] == 0
    assert summary["api_cny_per_1000_turns"] == pytest.approx(0.2212)


def test_no_charge_estimate_if_usage_missing():
    backend = MockBackend()
    backend.usage = None
    backend.route = lambda text, context: RoutingDecision(None, error="http_503")
    summary = _measure(backend)["summary"]
    assert summary["fallback_model_errors"] == 1
    assert summary["estimated_cny_per_1000_turns"] is None


def test_reject_modified_fixture_and_invalid_access():
    with pytest.raises(ValueError):
        load_suite(SUITES["fallback"][0], "bad")
    backend = MockBackend()
    backend.route = lambda text, context: RoutingDecision(None, error="http_401")
    with pytest.raises(RuntimeError, match="access rejected"):
        _measure(backend)
