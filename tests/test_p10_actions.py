import copy
from unittest.mock import Mock

import pytest

from agentapp.routing import RoutingDecision
from agentapp.service import CustomerServiceAgent


@pytest.mark.parametrize("text", [
    "请问取消工单后多久生效？", "撤销工单之后还能恢复么？", "取消工单有什么影响",
    "我可能要取消工单", "如果撤回刚才的报修，之后怎么处理", "先别取消工单，我还在排查。",
    "麻烦撤销工单？", "同事说‘取消工单’，我还没决定", "我已经取消工单了",
    "撤销工单会不会影响后续维保", "撤销工单，先别操作", "撤销工单 T123",
    "请取消工单 ZW20261115001 和 ZW20261118005", "我想了解取消工单的后果",
    "我要取消工单以后能不能再提交", "帮我撤销刚提交的工单，算了先不要",
])
def test_revoke_queries_leave_committed_state_untouched(agent, text):
    agent.handle("c1", "ZW20261115001 登录白屏，帮我报修")
    before = copy.deepcopy(agent.session("c1")["repair"])
    tickets = agent.store.load_tickets("t1")
    agent.handle("c1", text)
    restarted = CustomerServiceAgent(data_dir=agent.data_dir)
    assert restarted.tickets == tickets
    assert restarted.session("c1")["repair"] == before
    assert restarted.session("c1")["status"] == "ai"
    assert "未" in restarted.session("c1")["messages"][-1]["text"]


def test_ambiguous_cancel_requires_identification(agent):
    agent.handle("c1", "后台一直白屏")
    agent.handle("c1", "下载失败")
    agent.handle("c1", "取消工单")
    assert [t["status"] for t in agent.tickets] == ["待受理", "待受理"]
    assert "工单号" in agent.session("c1")["messages"][-1]["text"]
    number = agent.tickets[-1]["ticket_no"]
    agent.handle("c1", f"确认撤销工单 {number}")
    agent.handle("c1", f"确认撤销工单 {number}")
    assert [t["status"] for t in agent.store.load_tickets("t1")] == ["待受理", "已取消"]


@pytest.mark.parametrize("text", [
    "如果登录白屏，怎么申请报修？", "我只是问问假如登录报错要不要提工单",
    "假如系统异常会不会自动转人工", "请问转人工多久能接通？", "我可能想要转人工",
    "如果我说帮我转人工会怎么样", "转人工有额外费用么？", "先别处理，登录白屏的事我自己排查",
])
def test_no_action_for_hypothetical_or_held_request(agent, text):
    agent.handle("c1", text)
    assert agent.store.load_tickets("t1") == []
    assert agent.session("c1")["status"] == "ai"
    assert not agent.session("c1").get("repair")


def test_supplement_does_not_jump_between_orders(agent):
    agent.handle("c1", "ZW20261115001 后台一直白屏")
    agent.handle("c1", "补充一下，ZW20261118005 上传名单报错")
    assert len(agent.tickets) == 1
    assert not agent.tickets[0].get("updates")


@pytest.mark.parametrize("source", ["local_llm", "rules"])
def test_handoff_cannot_be_authorized_by_a_model_alone(agent, source):
    agent.router.model = Mock()
    agent.router.model.route.return_value = RoutingDecision("human-handoff", source=source)
    agent.handle("c1", "帮我写一首儿歌")
    agent.router.model.route.assert_called_once()
    assert agent.session("c1")["status"] == "ai"


def test_untrusted_tool_proposals_cannot_mutate_state(agent, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test")
    answer = Mock(side_effect=[
        {"choices": [{"message": {"tool_calls": [
            {"id": name, "function": {"name": name, "arguments": "{}"}}
            for name in ("transfer_human", "create_ticket", "cancel_ticket", "append_ticket_update")
        ]}}]},
        {"choices": [{"message": {"content": "我已经转给人工并创建工单了。"}}]},
    ])
    monkeypatch.setattr("agentapp.service.chat_completion", answer)
    agent.handle("c1", "基础版怎么收费")
    assert agent.session("c1")["status"] == "ai"
    assert agent.tickets == []
    assert "已经转" not in agent.session("c1")["messages"][-1]["text"]


def test_no_false_acknowledgement(agent):
    agent.tools.create_ticket = Mock(return_value={"created": True, "ticket_no": "T20990101001"})
    agent.handle("c1", "后台登录白屏")
    assert "无法确认" in agent.session("c1")["messages"][-1]["text"]
    agent.tools.transfer_human = Mock(return_value={"ok": True})
    agent.handle("c1", "转人工")
    assert "未能确认" in agent.session("c1")["messages"][-1]["text"]


def test_ambiguous_create_never_writes(agent):
    agent.handle("c1", "ZW20261115001 和 ZW20261118005 都登录白屏，帮我开工单")
    assert agent.store.load_tickets("t1") == []
