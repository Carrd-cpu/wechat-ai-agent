"""Tenant-scoped lexical retrieval with optional local dense ranking."""

from __future__ import annotations

import math
import os
import re
import unicodedata
from pathlib import Path

from .storage import load_json

# Domain synonyms: surface form -> canonical wording used in the knowledge entries.
# Longest phrases are applied first so specific phrases win over shorter ones.
_SYNONYMS = (
    ("先试后买", "试用"),
    ("免费体验", "试用"),
    ("免费试用", "试用"),
    ("体验一下", "试用"),
    ("体验", "试用"),
    ("用一段时间", "试用"),
    ("多少钱", "价格"),
    ("报价", "价格"),
    ("价钱", "价格"),
    ("花多少", "价格"),
    ("收费", "价格"),
    ("费用", "价格"),
    ("贵不贵", "价格"),
    ("便宜", "价格"),
    ("怎么卖", "价格"),
    ("退钱", "退款"),
    ("退费", "退款"),
    ("专票", "增值税专用发票"),
    ("崩溃", "故障"),
    ("报错", "故障"),
    ("放假", "节假日"),
    ("休假", "节假日"),
    ("有人教", "培训"),
    ("怎么教", "培训"),
    ("教学", "培训"),
    ("教程", "培训"),
    ("拿去训练", "模型训练"),
    ("会拿去训练", "模型训练"),
    ("对公转账", "对公"),
    ("公对公", "对公"),
    ("不合作", "终止"),
    ("不做了", "终止"),
)

_STOP_PHRASES = (
    "多长时间", "先不用转人工", "不用转人工", "不要转人工", "不需要转人工", "先不转人工",
    "不转人工", "没有要投诉", "没有投诉", "不是投诉", "不要投诉", "没有要退", "告诉我",
    "我想知道", "想了解", "问一下", "请问一下", "介绍一下", "介绍下", "说说",
    "有没有", "有哪些", "有什么", "会不会", "能不能", "可以", "能否",
    "是否", "怎么", "如何", "什么", "哪些", "多少", "多久", "请问", "麻烦", "你们",
    "贵司", "我们", "帮我", "给我", "一下", "这边", "那边", "现在", "目前", "之后",
    "以后", "的话", "需要", "支持", "提供", "一个", "这个", "那个", "了解",
    "在哪里", "在哪", "哪里", "哪儿", "哪个", "哪种", "能走", "能开", "能接",
    "能退", "能用", "能做", "能对", "能帮", "能提", "能查", "能改", "能保", "几场",
    "几个", "几家", "几年", "几天", "几周", "几点", "几条", "几位", "几次",
    "几期", "几小时", "几分钟", "吗", "呢", "啊", "吧", "呀", "嘛", "的", "了",
)
_STOP_RE = re.compile(
    "|".join(re.escape(p) for p in sorted(_STOP_PHRASES, key=len, reverse=True))
)
_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")
_ASCII_RE = re.compile(r"[a-z0-9]+")
_QUANTITY_RE = re.compile(
    r"多少|几(?:个|家|年|天|周|点|场|小时|分钟|条|位|人|次|期|成)|多久|多长时间|多大"
)


def _asks_quantity(text: str) -> bool:
    # “已用那几个月” refers to a period. “能退几个月” still asks for a number.
    text = re.sub(r"已(?:经)?(?:使)?用(?:了)?[这那]几个月", "", _normalize(text))
    return bool(_QUANTITY_RE.search(text))


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower()


def _canonicalize(text: str) -> str:
    for surface, canonical in sorted(_SYNONYMS, key=lambda pair: len(pair[0]), reverse=True):
        if surface != canonical and surface in text:
            text = text.replace(surface, canonical)
    return text


def _tokens(text: str) -> list[str]:
    text = _STOP_RE.sub(" ", _canonicalize(_normalize(text)))
    tokens: list[str] = []
    for part in _TOKEN_RE.findall(text):
        if _ASCII_RE.fullmatch(part) or len(part) == 1:
            tokens.append(part)
        else:
            tokens.extend(part[i : i + 2] for i in range(len(part) - 1))
    return tokens


def _keyword_part(query_norm: str, keywords: list[str]) -> float:
    score = 0.0
    for kw in keywords:
        kw_norm = _normalize(kw).strip()
        if kw_norm and kw_norm in query_norm:
            score += 2.0 + 0.2 * len(kw_norm)
    return score


def _specific_evidence(query: str, item: dict) -> bool:
    """Long questions dilute bigram coverage. Require both a topic and an intent."""
    keywords = set(item.get("keywords", []))
    # A topic alone is weak. Require an independently named fact in the source
    # text, so stale metadata cannot supply facts or authorize an answer.
    if any(len(k) >= 2 and _normalize(k) in query for k in keywords):
        for anchor, aliases in item.get("evidence_terms", {}).items():
            if anchor in item.get("content", "") and any(_normalize(a) in query for a in aliases):
                return True
    if "价格" in keywords and re.search(r"价格|年费|预算", query):
        return bool(re.search(r"(?:这套|你们的?|贵司的?)(?:智能客服|系统|产品|软件)|基础版|标准版|私有化部署", query))
    if "接入" in keywords and re.search(r"能接|接入|对接|支持|能.{0,4}接|接到", query):
        return any(len(k) >= 2 and k in query for k in keywords - {"渠道", "接入", "对接"})
    if "部署" in keywords and re.search(r"多久|几周|几天|周期|多长时间", query):
        return len({k for k in keywords if k in query} - {"多久", "周期"}) >= 2
    return False


def _unsupported_scope(query: str, item: dict) -> bool:
    """Do not quote general terms for an unsupported edition, discount or channel."""
    evidence = _normalize(item.get("title", "") + item.get("content", "") + "".join(item.get("keywords", [])))
    if (re.search(r"(?:准确率|解决率|成功率).{0,6}(?:多少|百分之|几成)", query)
            and "%" not in evidence):
        return True
    for term in re.findall(r"折扣|打折|优惠|开源|驻场|钉钉|飞书|收银系统|发票抬头|按月|月付|月费|优惠券|证书|考试|退款比例|显存|方言|语音识别|ocr|pdf", query):
        if term not in evidence:
            return True
    # A named edition must be present in the same source as its answer.
    for match in re.finditer(r"([\u4e00-\u9fffA-Za-z0-9]{2}版)(?!本)", query):
        if match.group() not in evidence:
            return True
    return False


class KnowledgeBase:
    MODES = ("keyword", "hybrid_v1", "hybrid", "vector", "rerank")

    def __init__(self, items: list[dict], mode: str = "hybrid"):
        if mode not in self.MODES:
            raise ValueError(f"unsupported retrieval mode: {mode}")
        self.items = items
        self.mode = mode

    @classmethod
    def load(cls, path: Path, mode: str | None = None) -> "KnowledgeBase":
        if mode is None:
            mode = os.environ.get("AICS_KB_RETRIEVAL", "hybrid")
        return cls(load_json(path, []), mode=mode)

    @staticmethod
    def _grams(text: str) -> set[str]:
        text = re.sub(r"[\s，。！？、,.!?：:；;（）()\[\]\"'“”]", "", text)
        return {text[i : i + 2] for i in range(len(text) - 1)}

    def _scoped(self, tenant_id: str | None) -> list[dict]:
        if tenant_id is None:
            return self.items
        return [item for item in self.items if item.get("tenant_id", "t1") == tenant_id]

    def search(
        self,
        query: str,
        top_k: int = 2,
        threshold: float = 1.2,
        tenant_id: str | None = None,
    ) -> list[tuple[dict, float]]:
        items = self._scoped(tenant_id)
        if self.mode == "keyword":
            return self._search_keyword(query, items, top_k, threshold)
        return self._search_hybrid(query, items, top_k, threshold)

    def _search_keyword(
        self, query: str, items: list[dict], top_k: int, threshold: float
    ) -> list[tuple[dict, float]]:
        query_grams = self._grams(query)
        scored: list[tuple[dict, float]] = []
        for item in items:
            score = 0.0
            for kw in item.get("keywords", []):
                if kw and kw in query:
                    score += 2.0 + 0.2 * len(kw)
            if query_grams:
                doc_grams = self._grams(item["title"] + item.get("content", ""))
                score += 2.0 * len(query_grams & doc_grams) / len(query_grams)
            if score >= threshold:
                scored.append((item, round(score, 2)))
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:top_k]

    def _search_hybrid(
        self, query: str, items: list[dict], top_k: int, threshold: float
    ) -> list[tuple[dict, float]]:
        query_tokens = _tokens(query)
        if not items or not query_tokens:
            return []
        query_unique = set(query_tokens)
        query_norm = _canonicalize(_normalize(query)).strip()
        docs: list[tuple[dict, list[str]]] = []
        for item in items:
            # Title and keywords are short and discriminative, so include them twice.
            raw = " ".join([
                item.get("title", ""),
                item.get("title", ""),
                " ".join(item.get("keywords", [])),
                " ".join(item.get("keywords", [])),
                item.get("content", ""),
            ])
            docs.append((item, _tokens(raw)))

        total = len(docs)
        avg_len = sum(len(tokens) for _, tokens in docs) / total
        df: dict[str, int] = {}
        for _, tokens in docs:
            for token in set(tokens):
                df[token] = df.get(token, 0) + 1

        semantic = self.mode in ("vector", "rerank")
        if semantic:
            from .semantic import relevance, similarities
            passages = [item["title"] + " " + item.get("content", "") for item in items]
            dense = similarities(query, passages)
        candidates = []
        for i, (item, doc_tokens) in enumerate(docs):
            if not doc_tokens:
                continue
            coverage = len(query_unique & set(doc_tokens)) / len(query_unique)
            if self.mode != "hybrid_v1" and _unsupported_scope(query_norm, item):
                continue
            supported = coverage >= 0.4
            if self.mode != "hybrid_v1":
                supported = supported or _specific_evidence(query_norm, item)
            # Cosine may recall weak lexical matches, but cannot override scope/number checks.
            if not supported and not (semantic and dense[i] >= 0.62 and coverage > 0):
                continue
            # Quantity questions need an actual number in the cited entry.
            if _asks_quantity(query) and not re.search(r"\d", item.get("content", "")):
                continue
            tf: dict[str, int] = {}
            for token in doc_tokens:
                tf[token] = tf.get(token, 0) + 1
            bm25 = 0.0
            for token in query_tokens:
                freq = tf.get(token, 0)
                if not freq:
                    continue
                idf = math.log(1 + (total - df[token] + 0.5) / (df[token] + 0.5))
                norm = 1 - 0.75 + 0.75 * len(doc_tokens) / avg_len
                bm25 += idf * freq * 2.2 / (freq + 1.2 * norm)
            keyword = _keyword_part(query_norm, item.get("keywords", []))
            bm25_part = 3.0 * bm25 / (bm25 + 5.0)
            score = keyword + bm25_part + 1.5 * coverage
            if semantic:
                score += 4.0 * (dense[i] - 0.45)
            if score >= threshold:
                candidates.append((i, round(score, 2)))
        candidates.sort(key=lambda pair: pair[1], reverse=True)
        if self.mode == "rerank" and candidates:
            short = candidates[:max(4, top_k)]
            scores = relevance(query, [passages[i] for i, _ in short])
            candidates = [(i, score + 5.0 * rel) for (i, score), rel in zip(short, scores)]
            candidates.sort(key=lambda pair: pair[1], reverse=True)
        return [(items[i], round(score, 2)) for i, score in candidates[:top_k]]
