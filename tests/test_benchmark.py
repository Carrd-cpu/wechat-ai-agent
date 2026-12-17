from __future__ import annotations

import io
import json
from unittest.mock import Mock

import pytest

from agentapp.routing import RoutingDecision
from eval.api_router import ApiRouter, token_counts
from eval.benchmark import ROOT, main
from eval.benchmark_report import request_cost, summarize, validate_pricing
from eval.measure import load_cases, predict


@pytest.fixture
def rates():
    p = json.loads((ROOT / "eval/pricing.json").read_bytes())
    p["deepseek"].update(input_per_million=2, cached_input_per_million=0.5, output_per_million=6)
    p["qwen"].update(input_per_million=None, output_per_million=None)
    return p


def null_case():
    return {"id": "m1", "input": "你好", "expected_skill": None, "expected_need_clarify": False}


def test_local_cost_latency_and_errors(rates):
    router = Mock(usage=None)
    router.route.return_value = RoutingDecision(skill=None)
    ok = predict(router, null_case())
    rows = [dict(ok, latency_ms=i) for i in range(1, 21)]
    rows[0].update(predicted_skill="product-consult", skill_ok=False)
    rows[-1].update(error="timeout", skill_ok=False)
    r = summarize("v5", "sample", rows, rates)
    assert r["p50_ms"] == 10 and r["p95_ms"] == 19
    assert r["accuracy"] == 0.9 and r["errors"] == 1
    assert r["false_activation_rate"] == 1 / 20
    assert r["product_precision"] == 0 and r["product_recall"] is None
    assert r["cost_cny_per_1k"] == pytest.approx(10.5 / 3600 * 0.1 * 0.60)
    rates["local"]["hardware_per_hour"] = 2
    assert request_cost("base", {"latency_ms": 3_600_000}, rates) == pytest.approx(2.06)


@pytest.mark.parametrize("detail", [
    {"prompt_cache_hit_tokens": 10},
    {"prompt_tokens_details": {"cached_tokens": 10}},
])
def test_discount_and_unknown_cost(detail, rates):
    usage = token_counts(dict(prompt_tokens=30, completion_tokens=3, **detail))
    row = {"usage": usage}
    assert request_cost("deepseek", row, rates) == pytest.approx((20 * 2 + 10 * .5 + 3 * 6) / 1e6)
    assert request_cost("qwen", row, rates) is None
    rates["qwen"].update(input_per_million=0.8, output_per_million=2, input_token_limit=29)
    assert request_cost("qwen", row, rates) is None
    usage["cached"] = None
    assert request_cost("deepseek", row, rates) is None
    rates["deepseek"]["cached_input_per_million"] = None
    assert request_cost("deepseek", row, rates) == pytest.approx(78e-6)
    rates["local"]["electricity_per_kwh"] = -1
    with pytest.raises(ValueError):
        validate_pricing(rates, ["rules"])


def response(content, usage=None):
    return io.BytesIO(json.dumps({
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": usage,
    }).encode())


def test_api_prompt_error_scoring_and_missing_usage(monkeypatch, rates):
    call = Mock(side_effect=[
        response('{"skill":null,"order_no":null,"need_clarify":false}',
                 {"prompt_tokens": 15, "completion_tokens": 10, "prompt_cache_hit_tokens": 0}),
        TimeoutError("secret not to expose"), response("invalid"), response("{}"),
    ])
    monkeypatch.setattr("urllib.request.urlopen", call)
    router = ApiRouter("deepseek", "deepseek-flash", "test-only")
    case = dict(null_case(), last_order_no="ZW20261220123")
    rows = [predict(router, case) for _ in range(4)]
    sent = json.loads(call.call_args.args[0].data)
    assert "ZW20261220123" in sent["messages"][0]["content"]
    assert "expected_skill" not in str(sent)
    assert "tools" not in sent
    assert sent["thinking"] == {"type": "disabled"}
    assert rows[0]["skill_ok"] and rows[0]["usage"]["prompt"] == 15
    assert all(not row["skill_ok"] and not row["need_clarify_ok"] for row in rows[1:])
    assert all(row["usage"] is None for row in rows[1:])
    assert "secret" not in str(rows)
    summary = summarize("deepseek", "sample", rows, rates)
    assert summary["priced_calls"] == 1 and summary["cost_cny_per_1k"] is None


def test_manifest_and_repeated_ids(tmp_path):
    data = tmp_path / "items.jsonl"
    data.write_text(json.dumps(null_case()) + "\n", encoding="utf-8")
    _, digest = load_cases(data)
    data.write_bytes(data.read_bytes() * 2)
    with pytest.raises(ValueError, match="repeated IDs"):
        load_cases(data)
    data.with_suffix(".manifest.json").write_text(json.dumps({"sha256": digest}), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA256"):
        load_cases(data)


def test_rules_cli_and_offline_repricing(tmp_path, rates, monkeypatch):
    directory = tmp_path / "initial"
    args = ["--backends", "rules", "--limit", "2", "--warmup", "1"]
    assert main(args + ["--output", str(directory)]) == 0
    summary = json.loads((directory / "summary.json").read_bytes())
    assert len(summary["results"]) == 3 and summary["results"][0]["n"] == 2
    assert len(summary["run"]["warmup_ms"]["rules"]) == 1
    rates["local"]["electricity_per_kwh"] *= 2
    pricing = tmp_path / "new.json"
    pricing.write_text(json.dumps(rates), encoding="utf8")
    dest = tmp_path / "repriced"
    assert main(args + ["--reuse", str(directory), "--pricing", str(pricing), "--output", str(dest)]) == 0
    replay = json.loads((dest / "summary.json").read_bytes())
    assert replay["results"][0]["cost_cny_per_1k"] == pytest.approx(
        2 * summary["results"][0]["cost_cny_per_1k"], abs=1e-16)
    assert (dest / "report.md").is_file() and (dest / "summary.csv").is_file()
    assert main(args + ["--reuse", str(directory), "--limit", "3"]) == 1
    assert main(args + ["--output", str(directory)]) == 1


def test_remote_is_opt_in_and_reusable_without_key(tmp_path, monkeypatch, rates):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    dest = tmp_path / "qwen"
    args = ["--backends", "qwen", "--limit", "1", "--cases", str(ROOT / "eval/oos-set-v1.jsonl")]
    assert main(args + ["--output", str(dest)]) == 1
    assert not dest.exists()
    call = Mock(return_value=response('{"skill":null}', {"prompt_tokens": 9, "completion_tokens": 5}))
    monkeypatch.setattr("urllib.request.urlopen", call)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "dummy-secret")
    assert main(args + ["--output", str(dest)]) == 0
    assert call.call_count == 1
    assert not json.loads(call.call_args.args[0].data)["enable_thinking"]
    assert all(b"dummy-secret" not in p.read_bytes() for p in dest.iterdir())
    monkeypatch.delenv("DASHSCOPE_API_KEY")
    prices = tmp_path / "prices.json"
    rates["qwen"].update(input_per_million=1, output_per_million=3)
    prices.write_text(json.dumps(rates), encoding="utf-8")
    replay = tmp_path / "replay"
    assert main(args + ["--reuse", str(dest), "--pricing", str(prices), "--output", str(replay)]) == 0
    assert json.loads((replay / "summary.json").read_bytes())["results"][0]["cost_cny_per_1k"] == pytest.approx(.024)
    assert call.call_count == 1
