from __future__ import annotations

import pytest

from agentapp.local_router import LocalModelRouter, build_routing_prompt


def test_parse_valid_json_output():
    decision = LocalModelRouter._parse('{"skill": "order-query", "order_no": "zw20261115001", "need_clarify": false}')
    assert decision.skill == "order-query"
    assert decision.order_no == "ZW20261115001"
    assert decision.need_clarify is False
    assert decision.source == "local_llm"


def test_parse_markdown_fenced_output():
    raw = '```json\n{"skill": "product-consult", "order_no": null, "need_clarify": false}\n```'
    decision = LocalModelRouter._parse(raw)
    assert decision.skill == "product-consult"
    assert decision.order_no is None


def test_parse_null_skill():
    decision = LocalModelRouter._parse('{"skill": null, "order_no": null, "need_clarify": true}')
    assert decision.skill is None
    assert decision.need_clarify is True


def test_parse_rejects_unknown_skill():
    with pytest.raises(ValueError, match="unknown skill"):
        LocalModelRouter._parse('{"skill": "refund", "order_no": null, "need_clarify": false}')


def test_parse_rejects_non_json():
    with pytest.raises(ValueError, match="no JSON object"):
        LocalModelRouter._parse("我觉得应该选 order-query")


def test_parse_ignores_malformed_order_no():
    decision = LocalModelRouter._parse('{"skill": "order-query", "order_no": "not-an-order", "need_clarify": false}')
    assert decision.skill == "order-query"
    assert decision.order_no is None


def test_prompt_contains_context_and_skill_names():
    prompt = build_routing_prompt("那大概什么时候能上线？", {"last_order_no": "ZW20261115001"})
    assert "ZW20261115001" in prompt
    assert "order-query" in prompt
    assert "human-handoff" in prompt
    assert "不要选择 human-handoff" in prompt
