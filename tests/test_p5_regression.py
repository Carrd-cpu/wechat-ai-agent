import pytest

from agentapp.tools import issues_similar, repeated_answer_issue


@pytest.mark.parametrize("detail", ["把标准版的价格答成了基础版", "提示 503"])
def test_pending_repair_accepts_specific_followup(agent, detail):
    agent.handle("c1", "订单 ZW20261115001 有问题，帮我开个工单")
    assert agent.session("c1")["repair"]["state"] == "pending"
    agent.handle("c1", detail)
    assert [t["order_no"] for t in agent.tickets] == ["ZW20261115001"]


@pytest.mark.parametrize("question", [
    "机器人回答成功", "机器人没有把标准版答成基础版", "如果机器人把价格答成别的数字怎么办",
])
def test_non_incidents_do_not_write(agent, question):
    agent.handle("c1", question)
    assert not agent.tickets


def test_repeating_same_subject_requires_positive_evidence():
    old = "回答总是不准，问学费多少的时候答得乱七八糟"
    assert repeated_answer_issue(old, "还是回答学费的问题不对，再登记一下")
    assert not repeated_answer_issue(old, "还是回答住宿费的问题不对，再登记一下")
    assert not repeated_answer_issue(old, "回答学费的问题不对")
    assert not repeated_answer_issue(old, "还是回答学费的问题不对，显示300元")
    assert not issues_similar("后台登录超时错误码502", "后台登录超时错误码503")


def test_supplements_keep_new_information(agent):
    agent.handle("c1", "登录后台一直报错")
    for code in (502, 502, 504):
        agent.handle("c1", f"补充一个情况，错误码是{code}")
    assert len(agent.tickets) == 1
    assert len(agent.tickets[0]["updates"]) == 2
    agent.handle("c1", "另一个问题，后台登录一直报错，请单独开工单")
    assert len(agent.tickets) == 2


def test_cancel_pending_or_decline_new_keeps_previous_ticket(agent):
    agent.handle("c1", "登录后台一直报错")
    agent.handle("c1", "另一个问题，请帮我开工单")
    assert agent.session("c1")["repair"]["state"] == "pending"
    agent.handle("c1", "取消刚才的报修")
    agent.handle("c1", "先不建工单")
    assert agent.session("c1")["repair"]["state"] == "cancelled"
    assert [t["status"] for t in agent.store.load_tickets(agent.tenant_id)] == ["待受理"]


def test_order_switch_repeats_number(agent):
    agent.handle("c1", "查订单 ZW20261115001")
    agent.handle("c1", "改查 ZW20261118005")
    assert "ZW20261118005" in agent.session("c1")["messages"][-1]["text"]
