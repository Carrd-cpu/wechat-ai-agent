from unittest.mock import Mock

import pytest

from eval.run_eval import make_router


def mock_semantics(agent, monkeypatch, scores):
    agent.router = make_router("triage_semantic", "")
    model = agent.router.model
    fake = Mock(return_value=[scores.get(name, .1) for name, _ in model.examples])
    monkeypatch.setattr("agentapp.semantic_router.similarities", fake)
    return fake


def test_semantic_proposal_requires_absolute_and_relative_confidence(agent, monkeypatch):
    for scores in ({"product-consult": .54}, {"product-consult": .73, "after-sales": .72},
                   {None: .9, "after-sales": .69}):
        mock_semantics(agent, monkeypatch, scores)
        assert agent.router.route("这事儿咋弄").skill is None


@pytest.mark.parametrize("name", ["after-sales", "human-handoff", "product-consult"])
def test_semantic_choice_has_no_write_or_transfer_authority(agent, monkeypatch, name):
    fake = mock_semantics(agent, monkeypatch, {name: .9})
    agent.handle("c1", "这事儿咋弄")
    fake.assert_called_once()
    assert agent.tickets == []
    assert agent.session("c1")["status"] == "ai"


def test_semantic_is_bypassed_for_direct_or_negated_action(agent, monkeypatch):
    fake = mock_semantics(agent, monkeypatch, {"order-query": .9})
    agent.handle("c1", "先不用转人工")
    agent.handle("c1", "查询 ZW20261115001 的订单")
    agent.handle("c1", "请问取消工单后多久生效")
    fake.assert_not_called()


def test_missing_encoder_falls_back_locally(agent, monkeypatch):
    fake = mock_semantics(agent, monkeypatch, {})
    fake.side_effect = FileNotFoundError("not installed")
    agent.handle("c1", "这事儿咋弄")
    assert not agent.tickets
    assert any(s["step"] == "降级" for s in agent.session("c1")["messages"][-1]["trace"])
