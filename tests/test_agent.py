from __future__ import annotations

import json

from agent import CustomerServiceAgent


def test_rule_routing_baseline(agent):
    router = agent.router

    decision = router.route("我的订单 ZW20261115001 到哪一步了")
    assert decision.skill == "order-query"
    assert decision.order_no == "ZW20261115001"
    assert decision.source == "rules"

    assert router.route("系统一直报错，打不开").skill == "after-sales"
    assert router.route("你们怎么收费？").skill == "product-consult"
    assert router.route("我要转人工").skill == "human-handoff"
    assert router.route("你好").skill is None


def test_followup_uses_last_order_context(agent):
    agent.handle("c1", "我的订单 ZW20261115001 到哪一步了")
    session = agent.session("c1")
    assert session["last_order_no"] == "ZW20261115001"

    result = agent.handle("c1", "那大概什么时候能上线？")
    assert result == {"ok": True}
    last = session["messages"][-1]
    assert last["role"] == "agent"
    assert "进度 60%" in last["text"]
    trace_text = json.dumps(last["trace"], ensure_ascii=False)
    assert "结合上文" in trace_text


def test_handoff_keyword_pauses_ai(agent):
    agent.handle("c1", "我要投诉")
    session = agent.session("c1")
    assert session["status"] == "human"
    assert any(m["role"] == "system" and "已转人工" in m["text"] for m in session["messages"])

    result = agent.handle("c1", "在吗")
    assert result.get("reason") == "human_takeover"
    # AI must not add another agent reply while a human owns the session.
    assert session["messages"][-1]["role"] == "customer"


def test_state_and_messages_persist_across_restart(agent, tmp_path):
    agent.handle("c1", "你们怎么收费？")
    restarted = CustomerServiceAgent(data_dir=tmp_path / "data")
    session = restarted.session("c1")
    assert len(session["messages"]) >= 2
    assert session["messages"][-1]["role"] == "agent"


def test_ticket_is_persisted(agent, tmp_path):
    result = agent.tools.create_ticket("c1", issue="机器人答错价格", priority="normal")
    assert result["created"] is True
    restarted = CustomerServiceAgent(data_dir=tmp_path / "data")
    assert restarted.tickets[0]["ticket_no"] == result["ticket_no"]
    assert restarted.tickets[0]["customer_id"] == "c1"


def test_rate_limit(agent):
    # config.json allows 20 messages per minute; the 21st should be throttled.
    for _ in range(20):
        agent.handle("c1", "你好")
    before = len(agent.session("c1")["messages"])
    result = agent.handle("c1", "你好")
    assert result == {"ok": True}
    after = len(agent.session("c1")["messages"])
    # customer message + throttled reply = 2 new messages
    assert after == before + 2
    assert "消息发得有点快" in agent.session("c1")["messages"][-1]["text"]


def test_offline_after_sales_creates_ticket_for_current_customer(agent):
    agent.handle("c1", "系统一直报错，打不开")
    assert len(agent.tickets) == 1
    assert agent.tickets[0]["customer_id"] == "c1"
    assert "工单" in agent.session("c1")["messages"][-1]["text"]
