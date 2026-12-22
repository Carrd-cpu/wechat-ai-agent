import pytest

from agentapp.knowledge import KnowledgeBase
from agentapp import semantic


@pytest.mark.parametrize("question,expected", [
    ("我们打算换平台，你们这套软件每一年大概要多少钱呀", "kb_price"),
    ("客户一直在公众平台留言，你们那边能直接对接公众号吗", "kb_channel"),
    ("团队正在准备签约，从实施到交付通常需要等多久", "kb_deploy"),
    ("星河版多少钱", None),
    ("你们的系统每年有折扣吗，折后价格是多少", None),
    ("你们这套系统能接钉钉和个人微信吗", None),
    ("你们的系统开源部署到上线需要多久", None),
    ("咖啡豆一年要花多少钱", None),
])
def test_long_queries_require_evidence(agent, question, expected):
    hits = agent.kb.search(question, tenant_id="t1")
    assert (hits[0][0]["id"] if hits else None) == expected


@pytest.mark.parametrize("mode", ["vector", "rerank"])
def test_model_sees_only_scoped_passages_and_does_not_override_guards(mode, monkeypatch):
    seen = []

    def score(query, passages):
        seen.extend(passages)
        return [1.0] * len(passages)

    monkeypatch.setattr(semantic, "similarities", score)
    monkeypatch.setattr(semantic, "relevance", score)
    kb = KnowledgeBase([
        {"id": "a", "title": "产品价格", "keywords": ["价格"], "content": "基础版价格 20 元"},
        {"id": "b", "title": "产品价格", "keywords": ["价格"], "content": "专属价 10 元", "tenant_id": "t2"},
    ], mode)
    assert kb.search("基础版多少钱", tenant_id="t1")[0][0]["id"] == "a"
    assert kb.search("星河版多少钱", tenant_id="t1") == []
    assert kb.search("价格", tenant_id="t3") == []
    assert seen and all("专属" not in passage for passage in seen)


def test_reranking_changes_order(monkeypatch):
    monkeypatch.setattr(semantic, "similarities", lambda q, docs: [0.8, 0.8])
    monkeypatch.setattr(semantic, "relevance", lambda q, docs: [0.05, 0.9])
    docs = [{"id": n, "title": "渠道", "keywords": ["渠道"], "content": "渠道介绍"} for n in ("a", "b")]
    assert KnowledgeBase(docs, "vector").search("渠道")[0][0]["id"] == "a"
    assert KnowledgeBase(docs, "rerank").search("渠道")[0][0]["id"] == "b"
