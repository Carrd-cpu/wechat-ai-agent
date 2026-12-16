"""Generate a small synthetic skill-routing SFT dataset for the Qwen3-1.7B experiment.

IMPORTANT: this is template-generated synthetic data for a pipeline smoke test and
for bootstrapping a LoRA experiment. It is NOT a substitute for a real labeled
dataset, and it is kept separate from `eval/cases.jsonl` so the frozen evaluation
set is not used for training.

Usage:
    python training/make_routing_data.py
Outputs:
    training/data/routing_train.jsonl
    training/data/routing_val.jsonl
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "training" / "data"

PREFIXES = ["", "你好，", "麻烦问一下，"]
ORDERS = ["ZW20261121001", "ZW20261122007", "ZW20261123012", "ZW20261124003", "ZW20261201005"]

ORDER_EXPLICIT = [
    "帮我查一下订单 {order} 的最新状态",
    "订单 {order} 现在进行到哪一步了",
    "单号 {order} 什么时候能交付",
    "麻烦看下订单 {order} 的进展",
    "查一下 {order} 这笔单子的进度",
    "我的订单号是 {order}，现在什么情况",
    "帮我看看 {order} 发货了没有",
]
ORDER_GENERIC = [
    "我想了解我的订单进度",
    "能帮我查下最近那笔订单吗",
    "我们买的系统部署排期到哪一步了",
    "系统还要多久才能上线",
    "我名下订单目前什么状态",
    "我们买的客服系统部署进度怎么样了",
]
ORDER_FOLLOWUP = [
    "那还要多久能完成",
    "现在的进度是多少",
    "什么时候可以上线",
    "交付时间确定了吗",
    "进度到哪一步了",
    "还要几天能上线",
]
AFTER_SALES = [
    "系统一直报错，无法正常使用",
    "机器人回答的内容有误",
    "生成的答案不准确",
    "功能出现故障",
    "页面打不开了",
    "系统崩溃了",
    "我要反馈一个问题并开工单",
    "售后人员处理一下",
    "使用过程中出现异常",
    "数据坏了，需要修复",
    "这个功能用不了",
    "机器人答错了价格",
    "系统很卡，经常报错",
    "麻烦帮我登记售后问题",
]
PRODUCT = [
    "你们这个产品怎么收费",
    "价格方案有哪些",
    "可以开票吗",
    "能支持私有化部署吗",
    "接入企微和公众号可以吗",
    "支持哪些渠道",
    "数据安全怎么保障",
    "部署要多久",
    "有没有试用",
    "能给个报价吗",
    "续费费用怎么算",
    "可以提供培训吗",
    "你们有哪些成功案例",
    "能做什么功能",
    "介绍一下产品功能",
    "我们预算是多少比较合适",
]
HANDOFF = [
    "请帮我转接人工客服",
    "找真人客服处理",
    "我要投诉",
    "让你们领导跟我联系",
    "把你们老板叫来",
    "我要找负责人",
    "我要举报",
    "我要走法律途径",
    "人工客服电话多少",
    "转人工",
    "投诉你们",
    "你们领导在哪",
]
NEGATION = [
    ("先不要转人工，帮我查下订单 {order}", "order-query", "order"),
    ("不用转人工，我只是想问下价格", "product-consult", None),
    ("别转人工，我想了解下怎么收费", "product-consult", None),
    ("我不需要人工，你们的数据安全怎么保证", "product-consult", None),
]
GENERAL = [
    "早上好呀",
    "多谢你的帮忙",
    "拜拜，下次再聊",
    "今天天气如何",
    "推荐一部好看的电影",
    "怎么学习 Java",
    "帮我写一首诗",
    "明天会下雨吗",
    "1+1 等于几",
    "人工智能最终会取代人类工作吗",
    "给我讲个脑筋急转弯",
    "周末有什么好玩的地方",
]


def answer(skill: str | None, order_no: str | None = None) -> dict:
    return {"skill": skill, "order_no": order_no, "need_clarify": False}


def build_rows() -> list[dict]:
    rows: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(
        category: str,
        text: str,
        skill: str | None,
        order_no: str | None = None,
        last_order_no: str = "",
        template_group: str = "",
    ) -> None:
        text = text.strip()
        key = (text, last_order_no)
        if key in seen:
            return
        seen.add(key)
        rows.append({
            "id": f"tr_{len(rows) + 1:04d}",
            "category": category,
            "template_group": template_group,
            "input": text,
            "last_order_no": last_order_no or None,
            "output": answer(skill, order_no),
        })

    for i, template in enumerate(ORDER_EXPLICIT, 1):
        group = f"order_explicit_{i:02d}"
        for order in ORDERS:
            for prefix in PREFIXES:
                add("order", prefix + template.format(order=order), "order-query", order, template_group=group)
    for i, template in enumerate(ORDER_GENERIC, 1):
        group = f"order_generic_{i:02d}"
        for prefix in PREFIXES:
            add("order", prefix + template, "order-query", template_group=group)
    for i, template in enumerate(ORDER_FOLLOWUP, 1):
        group = f"order_followup_{i:02d}"
        for context in ORDERS:
            add("order_followup", template, "order-query", None, context, template_group=group)
    for i, template in enumerate(AFTER_SALES, 1):
        group = f"after_sales_{i:02d}"
        for prefix in PREFIXES:
            add("after_sales", prefix + template, "after-sales", template_group=group)
    for i, template in enumerate(PRODUCT, 1):
        group = f"product_{i:02d}"
        for prefix in PREFIXES:
            add("product", prefix + template, "product-consult", template_group=group)
    for i, template in enumerate(HANDOFF, 1):
        group = f"handoff_{i:02d}"
        for prefix in PREFIXES:
            add("handoff", prefix + template, "human-handoff", template_group=group)
    for i, (template, skill, kind) in enumerate(NEGATION, 1):
        group = f"negation_{i:02d}"
        if kind == "order":
            for order in ORDERS:
                add("negation", template.format(order=order), skill, order, template_group=group)
        else:
            add("negation", template, skill, template_group=group)
    for i, template in enumerate(GENERAL, 1):
        group = f"general_{i:02d}"
        for prefix in PREFIXES:
            add("general", prefix + template, None, template_group=group)
    return rows


def main() -> int:
    rows = build_rows()
    rng = random.Random(42)
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row["category"]].append(row)
    train, val = [], []
    # Split by template_group so variants of one template never cross splits.
    for category in sorted(grouped):
        group_map: dict[str, list[dict]] = defaultdict(list)
        for row in grouped[category]:
            group_map[row["template_group"]].append(row)
        groups = list(group_map.values())
        rng.shuffle(groups)
        n_val_groups = max(1, len(groups) // 10) if len(groups) > 1 else 0
        for group_rows in groups[:n_val_groups]:
            val.extend(group_rows)
        for group_rows in groups[n_val_groups:]:
            train.extend(group_rows)
    rng.shuffle(train)
    rng.shuffle(val)
    for i, row in enumerate(train, 1):
        row["id"] = f"tr_{i:04d}"
    for i, row in enumerate(val, 1):
        row["id"] = f"val_{i:04d}"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, data in (("routing_train.jsonl", train), ("routing_val.jsonl", val)):
        path = OUT_DIR / name
        path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in data) + "\n", encoding="utf-8")
        print(f"{name}: {len(data)} rows")

    counts: dict[tuple[str, str | None], int] = defaultdict(int)
    for row in train:
        counts[(row["category"], row["output"]["skill"])] += 1
    for (category, skill), count in sorted(counts.items(), key=lambda item: str(item[0])):
        print(f"  train {category:15s} skill={str(skill):15s} {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
