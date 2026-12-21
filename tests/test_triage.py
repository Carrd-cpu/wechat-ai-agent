"""Business policy checks independent of the frozen routing datasets."""
from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from agentapp.paths import DEFAULT_SKILLS_DIR
from agentapp.routing import RoutingDecision
from agentapp.skills import SkillRegistry
from agentapp.triage import TriageRouter
from eval.measure import predict
from eval.run_eval import make_router


@pytest.fixture(scope="module")
def router():
    return make_router("triage", "")


@pytest.mark.parametrize("text,skill", [
    ("不想转接真人，能先解释下套餐吗", "product-consult"),
    ("别帮我找经理了，请查我这单的物流", "order-query"),
    ("人工智能客服支持企业内部培训吗", "product-consult"),
    ("现在不需要转人工，但我要举报违规收费", "human-handoff"),
    ("不申请退款了，帮我转接客服主管", "human-handoff"),
    ("别再转人工，我要查下包裹物流", "order-query"),
    ("我想了解退款条件和流程", "product-consult"),
    ("上次要求的退款一直没到账", "human-handoff"),
    ("我要申请退费，页面还报错了", "human-handoff"),
    ("昨天机器人把我们的套餐说明说反了", "after-sales"),
    ("机器人会不会把套餐说明说错呢", "product-consult"),
    ("这款工具可以批量导入订单吗", "product-consult"),
    ("我们采购的项目什么时候交付", "order-query"),
    ("你们软件通常部署多久", "product-consult"),
    ("您好，您是真人吗", None),
    ("请问人工客服几点上班", "product-consult"),
    ("你们的软件能自动转人工吗", "product-consult"),
    ("你们的插件可以同步日历吗", "product-consult"),
    ("谢谢，改天聊", None),
    ("昨天没有报错，只是想了解套餐", "product-consult"),
    ("我想要人工坐席的报价", "product-consult"),
    ("能不能查看系统异常日志", "product-consult"),
    ("登录昨天没报错，今天却卡住了", "after-sales"),
])
def test_policy(router, text, skill):
    result = router.route(text)
    assert result.skill == skill
    assert result.note
    assert bool(router.priority_handoff(text)) == (skill == "human-handoff")


def test_registry_metadata_and_legacy_baseline():
    skills = SkillRegistry.load(DEFAULT_SKILLS_DIR)
    assert len(skills.skills) == 4
    assert "customer-triage" in skills.policies
    assert skills.get("customer-triage") is None
    text = "不需要转接真人，帮我开票"
    assert make_router("rules", "").route(text).skill == "human-handoff"
    assert make_router("triage", "").route(text).skill == "product-consult"
    skills.get("product-consult")._meta["commercial"] += ", X+版"
    assert TriageRouter(skills).route("X+版").skill == "product-consult"
    assert TriageRouter(skills).route("XX版").skill is None


def test_model_only_called_for_ambiguous_turns():
    model = Mock()
    model.route.return_value = RoutingDecision("order-query", order_no="ZW20990101999", source="local_llm")
    r = TriageRouter(SkillRegistry.load(DEFAULT_SKILLS_DIR), model=model)
    context = {"last_order_no": "AB20210101999"}
    assert r.route("那还要多久呀", context).order_no is None
    assert r.route("进度到哪个阶段啦 ab20250102123", context).order_no == "AB20250102123"
    assert r.route("我想找领导").skill == "human-handoff"
    assert r.route("不要转人工").skill is None
    model.route.assert_not_called()
    d = r.route("按计划能赶上吧", context)
    assert d.skill == "order-query" and d.order_no is None
    model.route.assert_called_once_with("按计划能赶上吧", context)


def test_missing_ticket_details_block_tool_until_symptom(agent, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test")
    remote = Mock(side_effect=AssertionError("clarify before invoking the LLM"))
    monkeypatch.setattr("agentapp.service.chat_completion", remote)
    agent.handle("c1", "麻烦给我建个工单")
    assert not agent.tickets
    assert "提示" in agent.session("c1")["messages"][-1]["text"]
    monkeypatch.delenv("LLM_API_KEY")
    agent.handle("c1", "导入名单的时候一直报错")
    assert len(agent.tickets) == 1
    assert agent.tickets[0]["customer_id"] == "c1"
    assert "导入名单" in agent.tickets[0]["issue"]


def test_declined_actions_and_real_handoff(agent, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    assert agent.runtime()["router"] == "triage"
    agent.handle("c1", "没有要投诉，请告诉我价格")
    session = agent.session("c1")
    last = session["messages"][-1]
    assert last["intent"] == "产品与价格咨询" and "万" in last["text"]
    assert "product-consult" in json.dumps(last["trace"])
    agent.handle("c1", "请问你是机器人还是真人")
    assert "AI" in session["messages"][-1]["text"]
    agent.handle("c1", "不要转人工也不用开工单，现在登录报错")
    assert session["status"] == "ai" and not agent.tickets
    agent.handle("c1", "之前不用转人工，现在我要投诉")
    assert session["status"] == "human"


def test_followup_respects_specific_order_and_owner(agent, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    agent.handle("c1", "帮查 ZW20261118005")
    agent.handle("c1", "预计还要多久完成呢")
    last = agent.session("c1")["messages"][-1]
    assert "30%" in last["text"]
    assert "结合上文" in json.dumps(last["trace"], ensure_ascii=False)
    agent.handle("c1", "帮查 ZW20261110002")
    assert "不在您" in agent.session("c1")["messages"][-1]["text"]


@pytest.mark.parametrize("mode", ["exception", "parse"])
def test_model_failure_is_visible_in_service_but_not_masked_in_eval(agent, monkeypatch, mode):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    agent.config["router"]["type"] = "triage_v5"
    agent.router = agent._build_router()
    assert agent.router.model.adapter_dir.name == "LoRA-adapter-v5"
    if mode == "exception":
        agent.router.model.route = Mock(side_effect=RuntimeError("no GPU"))
    else:
        result = RoutingDecision(None, source="local_llm", error="parse_error")
        agent.router.model.route = Mock(return_value=result)
        row = predict(agent.router, {"id": "unit", "input": "您好", "expected_skill": None})
        assert row["error"] and not row["skill_ok"]
    agent.handle("c1", "您好")
    message = agent.session("c1")["messages"][-1]
    assert any(step["step"] == "降级" for step in message["trace"])
    assert agent.session("c1")["status"] == "ai"


def test_legacy_service_can_be_selected(agent):
    agent.config["router"]["type"] = "rules"
    agent.router = agent._build_router()
    assert agent.runtime()["router"] == "rules"
    assert agent._hit_handoff_keyword("不用转人工") == "人工"


def test_local_adapter_failure_does_not_leave_a_base_model(tmp_path, monkeypatch):
    import sys
    from agentapp.local_router import LocalModelRouter

    (tmp_path / "adapter_config.json").write_text("{}", encoding="utf-8")
    transformers, peft = Mock(), Mock()
    peft.PeftModel.from_pretrained.side_effect = ValueError("incompatible adapter")
    for name, library in (("torch", Mock()), ("transformers", transformers), ("peft", peft)):
        monkeypatch.setitem(sys.modules, name, library)
    model = LocalModelRouter(tmp_path, adapter_dir=tmp_path)
    for _ in range(2):
        with pytest.raises(ValueError, match="incompatible adapter"):
            model._load()
        assert model._model is None


def test_llm_cannot_override_customer_refusal(agent, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test")
    tool_calls = [
        {"id": name, "function": {"name": name, "arguments": "{}"}}
        for name in ("transfer_human", "create_ticket")
    ]
    fake = Mock(side_effect=[
        {"choices": [{"message": {"role": "assistant", "tool_calls": tool_calls}}]},
        {"choices": [{"message": {"role": "assistant", "content": "我先说明套餐价格。"}}]},
    ])
    monkeypatch.setattr("agentapp.service.chat_completion", fake)
    agent.handle("c1", "不要转人工，也不用开工单，只说价格")
    assert agent.session("c1")["status"] == "ai"
    assert not agent.tickets
    history = fake.call_args.args[1]
    assert [json.loads(x["content"])["reason"] for x in history if x["role"] == "tool"] == [
        "customer_declined_handoff", "customer_declined_ticket",
    ]


def test_explicit_router_override(agent, monkeypatch):
    monkeypatch.setenv("AICS_ROUTER", "triage_v5")
    router = agent._build_router()
    assert router.name == "triage_v5"
    assert router.model.adapter_dir.name == "LoRA-adapter-v5"


def test_ablation_switches_default_on_and_fall_back():
    from agentapp.triage import MECHANISMS

    skills = SkillRegistry.load(DEFAULT_SKILLS_DIR)
    assert TriageRouter(skills).mechanisms == frozenset(MECHANISMS)
    assert TriageRouter(skills, mechanisms=[]).mechanisms == frozenset()
    with pytest.raises(ValueError):
        TriageRouter(skills, mechanisms=["priority", "typo"])

    def without(name):
        return TriageRouter(skills, mechanisms=set(MECHANISMS) - {name})

    assert TriageRouter(skills).route("不用转人工，告诉我标准版报价就行").skill == "product-consult"
    assert without("negation").route("不用转人工，告诉我标准版报价就行").skill == "human-handoff"
    assert TriageRouter(skills).route("我要申请退费，页面还报错了").skill == "human-handoff"
    assert without("priority").route("我要申请退费，页面还报错了").skill == "after-sales"
    explicit = without("order_context").route("我这边订单 ZW20261228004 的实施进度到哪了")
    assert explicit.skill == "order-query" and explicit.order_no is None
    assert TriageRouter(skills).route("还要几天", {"last_order_no": "ZW20261110002"}).skill == "order-query"
    assert without("order_context").route("还要几天", {"last_order_no": "ZW20261110002"}).skill is None
    assert TriageRouter(skills).route("我要报修一下").need_clarify is True
    vague = without("completeness").route("我要报修一下")
    assert vague.skill == "after-sales" and vague.need_clarify is False
