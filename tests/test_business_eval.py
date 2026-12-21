from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from agentapp.service import CustomerServiceAgent
from eval.run_business_eval import CASES, run_case
from eval.run_eval import make_router

P2_CASES = CASES.with_name("business_p2_cases.jsonl")


@pytest.mark.parametrize(
    "case", [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()],
    ids=lambda case: case["id"],
)
def test_business_conversation(case):
    result = run_case(case, make_router("triage", ""))
    assert result["passed"], [turn for turn in result["turns"] if not turn["passed"]]


@pytest.mark.parametrize(
    "case", [json.loads(line) for line in P2_CASES.read_text(encoding="utf-8").splitlines()],
    ids=lambda case: case["id"],
)
def test_p2_conversation(case):
    result = run_case(case, make_router("triage", ""))
    assert result["passed"], [turn for turn in result["turns"] if not turn["passed"]]


def test_after_sales_write_has_one_owner_and_survives_restart(agent, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test")
    completion = Mock(side_effect=AssertionError("after-sales writes are handled by the service"))
    monkeypatch.setattr("agentapp.service.chat_completion", completion)
    agent.handle("c1", "系统有异常，请建个工单")
    assert not agent.tickets
    agent.handle("c1", "登录时页面一直白屏")
    assert len(agent.tickets) == 1

    restarted = CustomerServiceAgent(data_dir=agent.data_dir)
    restarted.handle("c1", "登录时页面一直白屏。")
    assert restarted.tickets == agent.tickets
    assert restarted.tickets[0]["ticket_no"] in restarted.session("c1")["messages"][-1]["text"]
    restarted.handle("c2", "登录时页面一直白屏。")
    assert [ticket["customer_id"] for ticket in restarted.tickets] == ["c1", "c2"]
    completion.assert_not_called()
