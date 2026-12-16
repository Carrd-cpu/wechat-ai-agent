from __future__ import annotations

import json


def test_cross_customer_order_is_rejected(agent):
    result = agent.tools.query_order("ZW20261110002", customer_id="c2")
    assert result["found"] is True  # owner can see it

    forged = agent.tools.call(
        "query_order",
        {"order_no": "ZW20261110002", "customer_id": "c2"},
        customer_id="c1",
    )
    assert forged["found"] is False
    assert forged["reason"] == "order_not_belong_to_customer"
    assert "order" not in forged


def test_tools_require_trusted_customer_id(agent):
    assert agent.tools.query_order("ZW20261115001", customer_id="")["reason"] == "customer_required"
    assert agent.tools.query_order("ZW20261115001", customer_id="c999")["reason"] == "customer_required"
    assert agent.tools.call("query_order", {"order_no": "ZW20261115001"})["reason"] == "customer_required"
    assert agent.tools.call("create_ticket", {"issue": "测试"})["error"] == "customer_required"


def test_model_forged_customer_id_is_ignored_for_create_ticket_and_handoff(agent):
    ticket = agent.tools.call(
        "create_ticket",
        {"customer_id": "c2", "issue": "系统报错"},
        customer_id="c1",
    )
    assert ticket["created"] is True
    assert agent.tickets[-1]["customer_id"] == "c1"

    agent.tools.call("transfer_human", {"customer_id": "c2", "reason": "测试"}, customer_id="c1")
    assert agent.session("c1")["status"] == "human"
    assert "c2" not in agent.sessions


def test_llm_tool_loop_cannot_query_another_customer(agent, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    calls = []

    def fake_chat_completion(config, messages, api_key):
        calls.append(messages)
        if len(calls) == 1:
            return {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "query_order",
                                "arguments": json.dumps(
                                    {"order_no": "ZW20261110002", "customer_id": "c2"},
                                    ensure_ascii=False,
                                ),
                            },
                        }],
                    }
                }]
            }
        return {"choices": [{"message": {"role": "assistant", "content": "稍后为您核实。"}}]}

    monkeypatch.setattr("agentapp.service.chat_completion", fake_chat_completion)
    agent.handle("c1", "查一下订单 ZW20261110002")

    assert len(calls) == 2
    tool_messages = [m for m in calls[1] if m.get("role") == "tool"]
    assert tool_messages, "the tool result must be fed back to the model"
    tool_payload = json.loads(tool_messages[0]["content"])
    assert tool_payload["found"] is False
    assert tool_payload["reason"] == "order_not_belong_to_customer"
    # c2's private order details must not leak into the prompt.
    prompt_text = json.dumps(calls[1], ensure_ascii=False)
    assert "7 天 POC 试用" not in prompt_text
    assert agent.session("c1")["messages"][-1]["text"] == "稍后为您核实。"
