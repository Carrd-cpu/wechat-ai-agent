"""Optional read-only intent proposals from the existing local Chinese encoder."""
from __future__ import annotations

from .routing import RoutingDecision
from .semantic import similarities


class SemanticRouter:
    name = "semantic"

    def __init__(self, skills, threshold=0.62, margin=0.06):
        self.threshold = threshold
        self.margin = margin
        self.examples = [(skill.name, example) for skill in skills.skills
                         for example in skill.terms("meaning")]
        self.examples.extend((None, example) for example in skills.policies["customer-triage"].terms("unrelated"))
        if len({name for name, _ in self.examples}) != 5:
            raise ValueError("Provide intent descriptions for each skill and for non-business input")

    def route(self, text, context=None):
        scores = similarities(text, [example for _, example in self.examples])
        best = {}
        for (name, _), score in zip(self.examples, scores, strict=True):
            best[name] = max(best.get(name, -1.0), score)
        first, second = sorted(best, key=best.get, reverse=True)[:2]
        score = best[first]
        gap = score - best[second]
        chosen = first if score >= self.threshold and gap >= self.margin else None
        return RoutingDecision(chosen, source=self.name, score=score,
                               need_clarify=chosen in {"after-sales", "human-handoff"},
                               note=f"本地语义匹配 {score:.3f}，领先 {gap:.3f}")
