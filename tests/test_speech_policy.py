import pytest
from unittest.mock import Mock

from agentapp.routing import RoutingDecision
from eval.run_eval import make_router


@pytest.mark.parametrize("query,expected", [
    ("请接一位专员跟我沟通一下", "human-handoff"),
    ("能帮我叫个工作人员来处理吗", "human-handoff"),
    ("我们同事还在开会", None),
    ("请安排同事跟我去开会", None),
    ("不需要叫工作人员来", None),
    ("我采购的服务到什么阶段啦", "order-query"),
    ("我的笔记本弄好没", None),
    ("你家有桌面端吗", "product-consult"),
    ("你家的程序能发传真吗", "product-consult"),
    ("按完保存之后卡着不动", "after-sales"),
    ("每次上传照片就退到桌面", "after-sales"),
])
def test_conversational_requests(query, expected):
    assert make_router("triage", "").route(query).skill == expected


@pytest.mark.parametrize("query", [
    "能不能设置成点击后自动退出", "如果登录一直转圈怎么办", "保存之后没有一直转圈",
])
def test_stall_questions_not_incidents(agent, query):
    agent.handle("c1", query)
    assert not agent.tickets


def test_declined_staff_cannot_reach_model(agent):
    agent.router.model = Mock()
    agent.router.model.route.return_value = RoutingDecision("human-handoff")
    agent.handle("c1", "先别帮我叫工作人员来")
    agent.router.model.route.assert_not_called()
    assert agent.session("c1")["status"] == "ai"
