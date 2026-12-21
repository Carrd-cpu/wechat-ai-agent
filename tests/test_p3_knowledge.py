from __future__ import annotations

import json
import shutil
from pathlib import Path

from agent import CustomerServiceAgent
from agentapp.knowledge import KnowledgeBase
from agentapp.storage import load_json

ROOT = Path(__file__).resolve().parents[1]
TENANT_ITEM = {
    "id": "kb_t2_only",
    "tenant_id": "t2",
    "title": "t2 专属星河方案",
    "keywords": ["星河版", "专属折扣", "t2方案"],
    "content": "t2 专属星河版 12 万/年，含独享实施顾问，仅 t2 租户可见。",
}


def _items() -> list[dict]:
    return load_json(ROOT / "data" / "knowledge.json", [])


def test_hybrid_handles_paraphrase_case_and_quantity():
    keyword = KnowledgeBase(_items(), "keyword")
    hybrid = KnowledgeBase(_items(), "hybrid")

    assert keyword.search("对话记录会拿去训练吗", tenant_id="t1") == []
    top = hybrid.search("对话记录会拿去训练吗", tenant_id="t1")[0]
    assert top[0]["id"] == "kb_security"
    assert "默认不用于模型训练" in top[0]["content"]

    assert keyword.search("POC怎么安排", tenant_id="t1") == []
    assert hybrid.search("POC怎么安排", tenant_id="t1")[0][0]["id"] == "kb_trial"
    assert hybrid.search("poc是免费的吗", tenant_id="t1")[0][0]["id"] == "kb_trial"

    assert hybrid.search("今天天气怎么样", tenant_id="t1") == []
    assert hybrid.search("支持钉钉接入吗", tenant_id="t1") == []
    assert hybrid.search("团队多少人", tenant_id="t1") == []


def test_keyword_mode_can_be_selected_by_config(agent, tmp_path, monkeypatch):
    assert agent.kb.mode == "hybrid"

    data_dir = tmp_path / "keyword-data"
    data_dir.mkdir()
    for name in ("customers.json", "orders.json", "knowledge.json"):
        shutil.copy(ROOT / "data" / name, data_dir / name)
    config = load_json(ROOT / "config.json", {})
    config["mode"] = "offline"
    config["knowledge"] = {"retrieval": "keyword"}
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    keyword_agent = CustomerServiceAgent(config_path=config_path, data_dir=data_dir)
    assert keyword_agent.kb.mode == "keyword"
    assert keyword_agent.tools.search_knowledge("对话记录会拿去训练吗")["found"] is False

    monkeypatch.setenv("AICS_KB_RETRIEVAL", "hybrid")
    overridden = CustomerServiceAgent(config_path=config_path, data_dir=data_dir)
    assert overridden.kb.mode == "hybrid"
    assert overridden.tools.search_knowledge("对话记录会拿去训练吗")["found"] is True


def test_search_knowledge_returns_citation_fields(agent):
    result = agent.tools.search_knowledge("基础版多少钱")
    assert result["found"] is True
    top = result["results"][0]
    assert top["id"] == "kb_price"
    assert top["title"] == "价格与收费方式"
    assert "1.98 万" in top["content"]
    assert top["score"] >= 1.2


def test_product_consult_cites_source_and_handles_missing(agent):
    agent.handle("c1", "基础版多少钱")
    session = agent.session("c1")
    message = session["messages"][-1]
    assert "1.98 万" in message["text"]
    assert "（依据：价格与收费方式）" in message["text"]
    trace_text = json.dumps(message["trace"], ensure_ascii=False)
    assert "kb_price" in trace_text and "知识库命中" in trace_text
    assert session["status"] == "ai"

    agent.reset("c1")
    agent.handle("c1", "支持钉钉接入吗")
    session = agent.session("c1")
    message = [m for m in session["messages"] if m["role"] == "agent"][-1]
    assert session["status"] == "human"
    assert "没有准确答案" in message["text"] and "转给方案同事" in message["text"]
    assert "依据：" not in message["text"]
    assert "知识库未命中" in json.dumps(message["trace"], ensure_ascii=False)

    agent.reset("c1")
    agent.handle("c1", "先不用转人工，支持钉钉接入吗")
    session = agent.session("c1")
    message = session["messages"][-1]
    assert session["status"] == "ai"
    assert "补充一下" in message["text"]
    assert "尊重客户转接偏好" in json.dumps(message["trace"], ensure_ascii=False)


def test_knowledge_is_isolated_by_tenant(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    for name in ("customers.json", "orders.json", "knowledge.json"):
        shutil.copy(ROOT / "data" / name, data_dir / name)
    knowledge_path = data_dir / "knowledge.json"
    items = load_json(knowledge_path, [])
    items.append(TENANT_ITEM)
    knowledge_path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")

    t1 = CustomerServiceAgent(data_dir=data_dir, tenant_id="t1")
    t2 = CustomerServiceAgent(data_dir=data_dir, tenant_id="t2")

    assert t1.tools.search_knowledge("星河版专属折扣多少钱")["found"] is False
    t2_hit = t2.tools.search_knowledge("星河版专属折扣多少钱")
    assert t2_hit["found"] is True
    assert t2_hit["results"][0]["id"] == "kb_t2_only"

    assert t2.tools.search_knowledge("基础版多少钱")["found"] is False
    assert t1.tools.search_knowledge("基础版多少钱")["results"][0]["id"] == "kb_price"

    for mode in ("keyword", "hybrid"):
        kb = KnowledgeBase(items, mode)
        t1_ids = [item["id"] for item, _ in kb.search("星河版专属折扣多少钱", tenant_id="t1")]
        assert "kb_t2_only" not in t1_ids
        assert kb.search("星河版专属折扣多少钱", tenant_id="t2")[0][0]["id"] == "kb_t2_only"
        assert all(
            item.get("tenant_id", "t1") == "t2"
            for item, _ in kb.search("基础版多少钱", tenant_id="t2")
        )
