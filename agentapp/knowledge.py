"""Keyword + character bigram knowledge base (dependency-free demo baseline)."""

from __future__ import annotations

import re
from pathlib import Path

from .storage import load_json


class KnowledgeBase:
    def __init__(self, items: list[dict]):
        self.items = items

    @classmethod
    def load(cls, path: Path) -> "KnowledgeBase":
        return cls(load_json(path, []))

    @staticmethod
    def _grams(text: str) -> set[str]:
        text = re.sub(r"[\s，。！？、,.!?：:；;（）()\[\]\"'“”]", "", text)
        return {text[i : i + 2] for i in range(len(text) - 1)}

    def search(
        self,
        query: str,
        top_k: int = 2,
        threshold: float = 1.2,
        tenant_id: str | None = None,
    ) -> list[tuple[dict, float]]:
        query_grams = self._grams(query)
        scored: list[tuple[dict, float]] = []
        items = self.items if tenant_id is None else [
            item for item in self.items if item.get("tenant_id", "t1") == tenant_id
        ]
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
