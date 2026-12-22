"""Extra checks for nearby failures after inspecting the sealed P13 results."""
from copy import deepcopy

import pytest

from agentapp.service import CustomerServiceAgent


@pytest.mark.parametrize("text", [
    "确认撤销工单，还是算了。", "请取消工单，不用了。", "请取消工单，T001X。",
    "我在文档里看见了，\"撤销工单\"，请解释。", "撤销刚才那张工单，我还不确定",
    "补充到工单里吧。", "给工单补充说明，后台白屏可以吗？", "给工单补充一条，T1234 登录白屏",
    "不要把登录失败写进工单", "现在别给工单补充，系统闪退已经解决了。",
    "我能否补充一下，已经出现白屏的时间？",
    "补充到工单里，订单 ZW20261118005 的网页也很慢。", "不用给 ZW20261115001 提工单，昨天导出报错",
    "给工单补充说明，ZW 20261118005 网页出错", "撤销工单，T 20261115001",
    "工单补充说明的格式是什么", "这张工单补充说明需要收费么", "工单补充说明不会发给别人吧",
    "请给刚才的工单补充一条，我还没想好", "确认取消工单，还是保留吧", "撤销工单，等一等",
    "不打算给订单 ZW20261115001 重新报修，网络又报错了",
    "你们能转人工吗？", "能不能转人工，我问问", "你们能帮我转人工吗？现在先别接", "帮我转人工，算了不用了",
])
def test_ambiguous_updates_do_not_change_current_ticket(agent, text):
    agent.handle("c1", "ZW20261115001 页面打开白屏")
    saved = deepcopy(agent.session("c1")["repair"])
    before = agent.store.load_tickets("t1")
    agent.handle("c1", text)
    assert agent.store.load_tickets("t1") == before
    assert agent.session("c1")["repair"] == saved
    assert agent.session("c1")["status"] == "ai"


def test_supplement_requires_live_ticket_and_cannot_create_one(agent):
    note = "请给工单补充情况，只有在老电脑上才白屏。"
    agent.handle("c1", note)
    assert not agent.tickets
    agent.handle("c1", "报个修，点击刷新后白屏")
    number = agent.tickets[0]["ticket_no"]
    another = CustomerServiceAgent(data_dir=agent.data_dir)
    assert another.tools.cancel_ticket("c1", number)["cancelled"]
    agent.handle("c1", note)
    tickets = agent.store.load_tickets("t1")
    assert len(tickets) == 1 and tickets[0]["status"] == "已取消"
    assert not tickets[0].get("updates")
    assert "已把" not in agent.session("c1")["messages"][-1]["text"]


def test_only_current_ticket_can_be_updated_or_referred_to_as_recent(agent):
    agent.handle("c1", "上传名单一直失败")
    agent.handle("c1", "控制台登录白屏")
    first, last = agent.store.load_tickets("t1")
    agent.handle("c1", "确定撤销那张工单")
    agent.handle("c1", "给那张工单补充一条，出问题的都是旧手机")
    agent.handle("c1", f"给工单 {first['ticket_no']} 补充一条，出现问题的是老手机")
    assert agent.store.load_tickets("t1") == [first, last]
    for _ in range(2):
        agent = CustomerServiceAgent(data_dir=agent.data_dir)
        agent.handle("c1", "给刚刚的工单补充情况，只在无线网络下出现。")
    agent.handle("c1", "确定撤销刚才那张工单")
    saved = agent.store.load_tickets("t1")
    assert saved[0] == first
    assert len(saved[1]["updates"]) == 1 and saved[1]["status"] == "已取消"


def test_tentative_handoff_then_real_request(agent):
    agent.handle("c2", "我能转人工吗？暂时先别转")
    agent.handle("c2", "你是 AI 助手吗？")
    assert agent.session("c2")["status"] == "ai"
    assert "AI" in agent.session("c2")["messages"][-1]["text"]
    agent.handle("c2", "改主意了，麻烦接人工客服")
    assert agent.session("c2")["status"] == "human"


def test_trial_followup_is_scoped_and_pricing_is_separate(agent):
    agent.handle("c2", "查一下 ZW20261110002")
    agent.handle("c2", "试用期哪天截止？")
    assert "2026-11-22" in agent.session("c2")["messages"][-1]["text"]
    agent.handle("c2", "想了解一下你们的 POC 试用是不是要付费？")
    assert "POC 免费" in agent.session("c2")["messages"][-1]["text"]
    agent.handle("c1", "查一下 ZW20261115001")
    agent.handle("c1", "POC 试用一般什么时候结束？")
    assert "ZW20261115001" not in agent.session("c1")["messages"][-1]["text"]
