"""Skill definitions loaded from skills/*/SKILL.md."""

from __future__ import annotations

import re
from pathlib import Path


class Skill:
    def __init__(self, name: str, meta: dict, body: str):
        self.name = name
        self.title = meta.get("title", name)
        self.description = meta.get("description", "")
        self.triggers = [t.strip() for t in re.split(r"[,，]", meta.get("triggers", "")) if t.strip()]
        self.tools = [t.strip() for t in re.split(r"[,，]", meta.get("tools", "")) if t.strip()]
        self.body = body

    def to_dict(self, with_body: bool = False) -> dict:
        data = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "triggers": self.triggers,
            "tools": self.tools,
        }
        if with_body:
            data["body"] = self.body
        return data


def parse_skill_file(path: Path) -> Skill:
    raw = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip()
            body = parts[2].strip()
    return Skill(path.parent.name, meta, body)


class SkillRegistry:
    def __init__(self, skills: list[Skill]):
        self.skills = skills
        self.by_name = {s.name: s for s in skills}

    @classmethod
    def load(cls, root: Path) -> "SkillRegistry":
        skills = []
        if root.exists():
            for skill_file in sorted(root.glob("*/SKILL.md")):
                skills.append(parse_skill_file(skill_file))
        return cls(skills)

    def match(self, text: str) -> tuple[Skill | None, float]:
        """按触发词打分，返回得分最高的 Skill。"""
        best, best_score = None, 0.0
        for skill in self.skills:
            score = 0.0
            for trigger in skill.triggers:
                if trigger and trigger in text:
                    score += 1.0 + 0.1 * len(trigger)
            if score > best_score:
                best, best_score = skill, score
        return best, best_score

    def get(self, name: str) -> Skill | None:
        return self.by_name.get(name)
