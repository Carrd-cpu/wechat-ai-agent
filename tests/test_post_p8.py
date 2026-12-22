from unittest.mock import Mock

import pytest

from agentapp.knowledge import KnowledgeBase
from agentapp.routing import RoutingDecision
from agentapp.service import CustomerServiceAgent


@pytest.mark.parametrize("instruction", [
    "麻烦撤销刚提交的工单", "刚登记的报修先撤回来", "请取消刚刚提交过的工单",
])
def test_cancel_only_current_ticket_and_remember_on_restart(agent, instruction):
    agent.handle("c1", "登录时白屏")
    agent.handle("c1", "附件上传失败")
    agent.handle("c1", instruction)
    second = CustomerServiceAgent(data_dir=agent.data_dir)
    second.handle("c1", "补充一下，昨天也上传失败")
    assert second.session("c1")["repair"]["state"] == "cancelled"
    assert [t["status"] for t in second.tickets] == ["待受理", "已取消"]
    assert not any(t.get("updates") for t in second.tickets)
    second.handle("c1", "重新报修，附件上传失败")
    assert len(second.tickets) == 3


@pytest.mark.parametrize("text", [
    "先别取消刚提交的工单", "怎么撤销刚才的工单", "取消工单的话会不会影响订单",
    "撤销刚提交的工单 T20990101001", "请取消工单，订单 ZW20261110002",
])
def test_uncertain_or_conflicting_revoke_never_changes_ticket(agent, text):
    agent.handle("c1", "ZW20261115001 登录时白屏")
    agent.handle("c1", text)
    assert agent.session("c1")["repair"]["state"] == "submitted"
    assert [t["status"] for t in agent.tickets] == ["待受理"]


def test_model_classification_alone_cannot_authorize_ticket(agent):
    agent.router.model = Mock()
    agent.router.model.route.return_value = RoutingDecision("after-sales", source="local_llm")
    agent.handle("c1", "能请位同事来聊聊么")
    agent.router.model.route.assert_called_once()
    assert not agent.tickets
    assert agent.session("c1")["repair"]["state"] == "pending"


def test_order_summary_includes_identifier_and_verified_fields(agent):
    agent.handle("c1", "查 ZW20261118005")
    agent.handle("c1", "到哪一步了")
    assert "ZW20261118005" in agent.session("c1")["messages"][-1]["text"]
    agent.handle("c4", "查 ZW20261020004")
    reply = agent.session("c4")["messages"][-1]["text"]
    assert all(v in reply for v in ("已交付", "100%", "王工", "2027-10-27"))


def test_topic_and_anchor_needed_for_long_query():
    doc = {"title": "试用说明", "keywords": ["试用"], "content": "请提供历史问答",
           "evidence_terms": {"历史问答": ["语料"]}}
    query = "我们打算先试用一段时间，请问还得提前收集语料吗"
    assert KnowledgeBase([doc]).search(query)
    assert not KnowledgeBase([dict(doc, content="暂时还在整理")]).search(query)
    assert not KnowledgeBase([doc]).search("为了对比不同厂商在方言上的表现，得提前收集语料吗")


def test_no_unsupported_guarantees(agent):
    assert not agent.kb.search("试用结束时能保证准确率有多少呢")
    assert not agent.kb.search("管理员培训之后的考试有证书吗")
