"""Behavioral boundaries adjacent to the fourth offline trial."""
from unittest.mock import Mock

import pytest

from agentapp.service import CustomerServiceAgent


@pytest.mark.parametrize("utterance", [
    "给这张工单追加一条，报错的时间在下午四点。",
    "请给刚才的工单补一句，只有夜间值班的同事遇到了。",
    "工单追加说明：登录页面报错，时间是14点。",
])
def test_append_is_not_a_create_permission(agent, utterance):
    agent.handle("c1", utterance)
    assert not agent.tickets
    agent.handle("c1", "ZW20261118005 后台登录报错")
    agent.tools.create_ticket = Mock(side_effect=AssertionError("unexpected second create"))
    agent.handle("c1", utterance)
    saved = agent.store.load_tickets("t1")
    assert len(saved) == 1 and saved[0]["updates"][0]["text"] == utterance
    restarted = CustomerServiceAgent(data_dir=agent.data_dir)
    restarted.handle("c1", utterance)
    assert restarted.store.load_tickets("t1") == saved


@pytest.mark.parametrize("utterance", [
    "不要给这张工单追加，登录报错的问题还在查", "给这张工单追加一下，登录失败？",
    "请追加到工单，报错又出现了，算了。", "工单追加说明，登录又失败，另开个工单",
    "追加到工单，ZW20261110002 也登录失败", "给工单追加一条，T002x 登录白屏",
    "撤销工单，订单 ZW2026", "请撤销工单，ZW20261115001x", "工单追加一条，ZW2026 报错",
    "帮我撤销工单，给工单追加一条，昨天还有报错", "工单追加一条，" + "很长" * 101,
    "这张工单先不要撤了", "能给工单追加一下吗？后台报错了",
])
def test_update_refusals_and_conflicts_preserve_context(agent, utterance):
    agent.handle("c1", "ZW20261115001 进后台白屏")
    before = agent.store.load_tickets("t1")
    repair = agent.session("c1")["repair"].copy()
    agent.handle("c1", utterance)
    assert agent.store.load_tickets("t1") == before
    assert agent.session("c1")["repair"] == repair


def test_order_bound_update_and_cancel_require_unique_match(agent):
    agent.handle("c1", "ZW20261115001 进后台白屏")
    agent.handle("c1", "ZW20261118005 打开报告报错")
    agent.handle("c1", "给 ZW20261118005 的工单追加说明，晚上十点以后才能复现。")
    assert [len(t.get("updates", [])) for t in agent.tickets] == [0, 1]
    agent.handle("c1", "请撤销 ZW20261118005 的报修工单。")
    assert [t["status"] for t in agent.tickets] == ["待受理", "已取消"]
    agent.handle("c1", "请撤销 ZW20261118005 的报修工单。")
    assert agent.tickets[0]["status"] == "待受理"


def test_ambiguous_update_same_order(agent):
    agent.handle("c1", "ZW20261115001 后台白屏")
    agent.handle("c1", "ZW20261115001 导出乱码，单独创建工单")
    agent.handle("c1", "给 ZW20261115001 的工单追加一下，晚上才能复现报错")
    agent.handle("c1", "请撤销 ZW20261115001 的报修工单")
    assert len(agent.tickets) == 2
    assert all(t["status"] == "待受理" and not t.get("updates") for t in agent.tickets)


@pytest.mark.parametrize("msg", ["平台好像有点不对劲", "系统哪里不对劲，报个修", "页面有点不对，请帮忙看一下"])
def test_vague_is_not_write_authority(agent, msg):
    agent.handle("c1", msg)
    assert not agent.tickets
    assert agent.session("c1")["repair"]["state"] == "pending"


def test_abandon_draft_does_not_revoke_live_ticket(agent):
    agent.handle("c1", "页面登录白屏")
    agent.handle("c1", "另外一个问题，帮我开工单")
    agent.handle("c1", "等等，先取消这次报修，别提交。")
    assert agent.session("c1")["repair"]["state"] == "cancelled"
    agent.handle("c1", "现在可以提交工单吗？下载报错")
    assert len(agent.tickets) == 1
    agent.handle("c1", "下载报错，现在可以提交工单了。")
    assert [t["status"] for t in agent.tickets] == ["待受理", "待受理"]


def test_draft_refusal_is_not_authority_to_revoke_submitted(agent):
    agent.handle("c1", "页面登录白屏")
    agent.handle("c1", "等等，先取消这次报修，别提交。")
    assert agent.tickets[0]["status"] == "待受理"
    assert agent.session("c1")["repair"]["state"] == "submitted"


@pytest.mark.parametrize("phrase", ["先不转", "还是别转接", "不用转接了", "暂时不要帮我转人工"])
def test_refusal_survives_a_kb_miss(agent, phrase):
    agent.tools.search_knowledge = Mock(return_value={"found": False})
    agent.tools.transfer_human = Mock(side_effect=AssertionError("unwanted transfer"))
    agent.handle("c1", f"{phrase}。你们支持火星语插件吗？")
    agent.tools.search_knowledge.assert_called_once()
    assert agent.session("c1")["status"] == "ai"
    assert "不转人工" in agent.session("c1")["messages"][-1]["text"]


def test_quotation_does_not_authorize_escalation_or_block_a_separate_question(agent):
    agent.handle("c1", "同事说“转人工”，我自己先不转，请查下标准版报价。")
    assert "3.98 万" in agent.session("c1")["messages"][-1]["text"]
    agent.handle("c1", "报价的事先不问了，我要找真人客服。")
    assert agent.session("c1")["status"] == "human"


def test_unrelated_ticket_refused_without_corrupting_session(agent):
    agent.handle("c1", "ZW20261115001 页面一直白屏")
    saved = agent.session("c1")["repair"].copy()
    agent.handle("c1", "替别人提交 ZW20261110002 的文件损坏问题，麻烦开工单")
    assert "未创建" in agent.session("c1")["messages"][-1]["text"]
    assert agent.session("c1")["repair"] == saved
    agent.handle("c1", "给刚才的工单追加一条，错误码是502。")
    assert len(agent.tickets) == len(agent.tickets[0]["updates"]) == 1


@pytest.mark.parametrize("phrase", [
    "帮我转人工，还是先别转人工，查下发票快递费。",
    "同事只是说“转人工”，请查发票快递费。",
    "先转人工，不用转接了，请查询发票快递费。",
])
def test_withdrawn_or_reported_request_does_not_authorize_fallback(agent, phrase):
    agent.tools.search_knowledge = Mock(return_value={"found": False})
    agent.tools.transfer_human = Mock(side_effect=AssertionError("unwanted transfer"))
    agent.handle("c1", phrase)
    agent.tools.search_knowledge.assert_called_once()
    assert agent.session("c1")["status"] == "ai"


@pytest.mark.parametrize("msg", [
    "并没有掉线", "假如掉线可以恢复吗？", "你们的系统不会掉线吗？",
    "同事说“补充一下，页面报错了”", "如果可以给工单追加，今天又报错了",
    "没让你给这张工单追加，今天又报错了", "给工单追加一条，刚才又报错了",
])
def test_no_write_for_unclear_target_or_unconfirmed_symptoms(agent, msg):
    agent.handle("c1", "ZW20261115001 后台一直白屏")
    agent.handle("c1", "ZW20261118005 下载失败")
    before = agent.store.load_tickets("t1")
    agent.handle("c1", msg)
    assert agent.store.load_tickets("t1") == before


def test_update_payload_cannot_select_another_tool(agent):
    agent.handle("c1", "登录白屏")
    agent.handle("c1", "请给工单追加说明，点击转人工按钮后出现白屏。")
    assert agent.session("c1")["status"] == "ai"
    assert len(agent.tickets) == len(agent.tickets[0]["updates"]) == 1


def test_request_for_refund_is_still_escalated(agent):
    agent.handle("c1", "我要求办理退款并终止合同。")
    assert agent.session("c1")["status"] == "human"


def test_refund_quantity_still_requires_numerical_evidence(agent):
    assert not agent.tools.search_knowledge("年付中途解约能退几个月？")["found"]
    assert agent.tools.search_knowledge("年付中途解约，已用那几个月的费用退吗？")["found"]


def test_duplicate_receipt_requires_matching_saved_text(agent):
    agent.handle("c1", "登录失败")
    agent.handle("c1", "给工单追加一条，昨晚开始报错")
    number = agent.tickets[0]["ticket_no"]
    agent.tools.append_ticket_update = Mock(return_value=dict(ok=True, added=False, ticket_no=number, updates=1))
    agent.handle("c1", "给工单追加一条，今天错误码是504")
    assert "无法确认" in agent.session("c1")["messages"][-1]["text"]
