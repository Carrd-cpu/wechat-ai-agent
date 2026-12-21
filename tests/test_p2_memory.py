from __future__ import annotations

from threading import Barrier, Thread

from agent import CustomerServiceAgent
from agentapp.tools import issues_similar


def _parallel_create(agent, workers, issue):
    barrier = Barrier(workers)
    results = [None] * workers

    def run(index):
        barrier.wait()
        results[index] = agent.tools.create_ticket("c1", issue=issue)

    threads = [Thread(target=run, args=(i,)) for i in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_issue_similarity_is_conservative():
    assert issues_similar("登录后台一直报错，提示加载失败", "后台登录一直报错，提示加载失败")
    assert issues_similar("另外一个问题，导出的附件打不开，麻烦再开个工单", "导出的附件打不开")
    assert not issues_similar("登录后台一直报错，提示加载失败", "后台上传名单一直报错")
    assert not issues_similar("登录报错", "上传报错")
    assert not issues_similar("登录后台一直报错", "导出的附件打不开")


def test_pending_state_survives_interlude_and_restart(agent):
    agent.handle("c1", "订单 ZW20261115001 的系统有问题，帮我提个工单")
    session = agent.session("c1")
    assert session["repair"]["state"] == "pending"
    assert session["repair"]["order_no"] == "ZW20261115001"
    assert agent.tickets == []

    agent.handle("c1", "先查一下订单 ZW20261118005 的进度")
    assert agent.session("c1")["last_order_no"] == "ZW20261118005"
    assert agent.session("c1")["repair"]["order_no"] == "ZW20261115001"

    restarted = CustomerServiceAgent(data_dir=agent.data_dir)
    restarted.handle("c1", "刚才那个报修，登录后台一直报错，提示加载失败")
    assert len(restarted.tickets) == 1
    assert restarted.tickets[0]["order_no"] == "ZW20261115001"
    assert "登录后台" in restarted.tickets[0]["issue"]
    repair = restarted.session("c1")["repair"]
    assert repair["state"] == "submitted"
    assert repair["ticket_no"] == restarted.tickets[0]["ticket_no"]


def test_explicit_order_switch_updates_pending_repair(agent):
    agent.handle("c1", "订单 ZW20261115001 的系统有问题，帮我提个工单")
    agent.handle("c1", "换一个订单 ZW20261118005，后台登录一直报错，提示加载失败")
    assert len(agent.tickets) == 1
    assert agent.tickets[0]["order_no"] == "ZW20261118005"
    assert agent.session("c1")["repair"]["order_no"] == "ZW20261118005"


def test_supplement_appends_updates_and_survives_restart(agent):
    agent.handle("c1", "登录后台一直报错，提示加载失败")
    ticket_no = agent.tickets[0]["ticket_no"]
    agent.handle("c1", "补充一下，报错代码是 502，而且上传名单也失败")
    assert len(agent.tickets) == 1
    assert len(agent.tickets[0]["updates"]) == 1
    assert "502" in agent.tickets[0]["updates"][0]["text"]

    restarted = CustomerServiceAgent(data_dir=agent.data_dir)
    restarted.handle("c1", "补充一下，刚才还看到页面报错码 504")
    assert len(restarted.tickets) == 1
    assert restarted.tickets[0]["ticket_no"] == ticket_no
    assert len(restarted.tickets[0]["updates"]) == 2
    assert "504" in restarted.tickets[0]["updates"][1]["text"]
    assert restarted.store.load_tickets(restarted.tenant_id) == restarted.tickets
    assert restarted.session("c1")["repair"]["state"] == "submitted"


def test_synonym_merges_but_distinct_faults_do_not(agent):
    agent.handle("c1", "登录后台一直报错，提示加载失败")
    first_no = agent.tickets[0]["ticket_no"]

    agent.handle("c1", "后台登录一直报错，提示加载失败")
    assert [ticket["ticket_no"] for ticket in agent.tickets] == [first_no]

    agent.handle("c1", "后台上传名单一直报错")
    assert len(agent.tickets) == 2
    assert agent.tickets[1]["issue"] == "后台上传名单一直报错"

    agent.handle("c1", "登录后台还是报错，一直提示加载失败")
    assert len(agent.tickets) == 2
    assert "已有工单" in agent.session("c1")["messages"][-1]["text"]


def test_cross_turn_revoke_and_restart(agent):
    agent.handle("c1", "登录后台一直报错，提示加载失败")
    first_no = agent.tickets[0]["ticket_no"]

    agent.handle("c1", "把刚才的工单撤销吧")
    assert agent.tickets[0]["status"] == "已取消"
    assert agent.session("c1")["repair"]["state"] == "cancelled"

    restarted = CustomerServiceAgent(data_dir=agent.data_dir)
    restarted.handle("c1", "只是补充一下，刚才是登录一直报错")
    assert len(restarted.tickets) == 1
    assert "不创建工单" in restarted.session("c1")["messages"][-1]["text"]

    restarted.handle("c1", "现在重新报修，登录后台一直报错，提示加载失败")
    assert len(restarted.tickets) == 2
    assert restarted.tickets[0]["ticket_no"] == first_no
    assert restarted.tickets[0]["status"] == "已取消"
    assert restarted.tickets[1]["status"] == "待受理"

    restarted.handle("c1", "补充一下，报错代码是 500")
    stored = restarted.store.load_tickets(restarted.tenant_id)
    assert stored[0].get("updates") is None
    assert len(stored[1]["updates"]) == 1
    assert "500" in stored[1]["updates"][0]["text"]


def test_concurrent_duplicate_submissions_create_one_ticket(agent):
    results = _parallel_create(agent, 8, "后台上传名单一直报错，提示任务失败")
    created = [item for item in results if item.get("created")]
    existing = [item for item in results if item.get("existing")]
    assert len(created) == 1
    assert len(existing) == 7
    assert not any(item.get("error") for item in results)
    assert len({item["ticket_no"] for item in results}) == 1
    tickets = agent.store.load_tickets(agent.tenant_id)
    assert len(tickets) == 1
    assert agent.tickets == tickets


def test_concurrent_duplicate_across_agents_sharing_database(agent):
    second = CustomerServiceAgent(data_dir=agent.data_dir)
    barrier = Barrier(2)
    results = {}

    def run(name, instance):
        barrier.wait()
        results[name] = instance.tools.create_ticket("c1", issue="登录时页面一直白屏")

    threads = [
        Thread(target=run, args=("first", agent)),
        Thread(target=run, args=("second", second)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(bool(item.get("created")) for item in results.values()) == [False, True]
    assert len({item["ticket_no"] for item in results.values()}) == 1
    assert len(agent.store.load_tickets(agent.tenant_id)) == 1


def test_supplement_and_revoke_reject_other_customers(agent):
    agent.handle("c1", "登录后台一直报错，提示加载失败")
    ticket_no = agent.tickets[0]["ticket_no"]
    assert agent.tools.append_ticket_update("c2", ticket_no, "补充一下，报错代码是 502")["ok"] is False
    assert agent.tools.cancel_ticket("c2", ticket_no)["cancelled"] is False
    stored = agent.store.load_tickets(agent.tenant_id)[0]
    assert stored["status"] == "待受理"
    assert "updates" not in stored


def test_repair_state_is_scoped_by_tenant_and_customer(agent):
    agent.handle("c1", "麻烦给我建个工单")
    assert agent.store.load_sessions("t1")["c1"]["repair"]["state"] == "pending"
    assert agent.store.load_sessions("t2") == {}

    agent.handle("c2", "登录后台一直报错，提示加载失败")
    assert agent.session("c1")["repair"]["state"] == "pending"
    assert agent.session("c2")["repair"]["state"] == "submitted"
