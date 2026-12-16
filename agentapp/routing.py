"""Intent heuristics and the routing abstraction.

`RuleRouter` preserves the original keyword-based behavior so it can serve as a
baseline. A model-backed router (see `local_router.py`) can later implement the
same `route()` interface and be replaced without touching the Agent flow.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


INTENT_RULES = [
    ("转人工", ["投诉", "人工", "真人", "举报", "律师", "起诉", "找领导"]),
    ("订单查询", ["订单", "单号", "发货", "物流", "进度", "交付", "上线", "开通", "排期", "哪一步", "到哪了", "到哪一步"]),
    ("售后问题", ["报错", "故障", "用不了", "打不开", "答错", "不准", "异常", "崩溃", "售后", "工单", "坏了", "退款"]),
    ("价格咨询", ["多少钱", "价格", "收费", "费用", "报价", "预算", "贵", "便宜", "优惠", "年费"]),
    ("产品咨询", ["功能", "能做什么", "接入", "能接", "支持", "渠道", "小程序", "公众号", "部署", "安全", "发票", "试用", "案例", "培训", "介绍", "私有化"]),
    ("打招呼", ["你好", "您好", "在吗", "在么", "hello", "hi"]),
]


def detect_intent(text: str) -> tuple[str, float]:
    for intent, words in INTENT_RULES:
        for word in words:
            if word in text.lower():
                return intent, 0.9 if len(word) >= 2 else 0.6
    return "一般咨询", 0.55


ORDER_NO_RE = re.compile(r"[A-Za-z]{2}\d{9,}")
FOLLOWUP_RE = re.compile(r"多久|什么时候|进度|到哪|上线|完成|还要几")


@dataclass
class RoutingDecision:
    """Result of choosing a skill and extracting task arguments."""

    skill: str | None
    order_no: str | None = None
    need_clarify: bool = False
    source: str = "rules"
    score: float = 0.0
    note: str = ""
    raw: str = ""
    error: str = ""


class RuleRouter:
    """Keyword baseline using the same scoring logic as the original project."""

    name = "rules"

    def __init__(self, skills, handoff_keywords=()):
        self.skills = skills
        self.handoff_keywords = tuple(handoff_keywords)

    def route(self, text: str, context: dict | None = None) -> RoutingDecision:
        text = (text or "").strip()
        context = context or {}
        match = ORDER_NO_RE.search(text)
        order_no = match.group(0).upper() if match else None
        hit = next((kw for kw in self.handoff_keywords if kw and kw in text), None)
        if hit:
            skill = self.skills.get("human-handoff")
            return RoutingDecision(
                skill=skill.name if skill else None,
                order_no=order_no,
                source="rules",
                note=f"命中转人工关键词：{hit}",
            )
        skill, score = self.skills.match(text)
        note = ""
        if skill is None and context.get("last_order_no") and FOLLOWUP_RE.search(text):
            skill = self.skills.get("order-query")
            score = 1.0
            note = "无显式触发词，结合上文订单语义补全 -> order-query"
        return RoutingDecision(
            skill=skill.name if skill else None,
            order_no=order_no,
            source="rules",
            score=score,
            note=note,
        )
