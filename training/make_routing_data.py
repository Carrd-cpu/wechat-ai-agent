"""Generate a small synthetic skill-routing SFT dataset for the Qwen3-1.7B-base experiment.

IMPORTANT: this is template-generated synthetic data for a pipeline smoke test and
for bootstrapping a LoRA experiment. It is NOT a substitute for a real labeled
dataset, and it is kept separate from `eval/test-set-v1.jsonl` so the frozen evaluation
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
NEGATION_EXTRA = [
    "我不找人工，发票怎么开",
    "别再转人工了，帮我看看续费价格",
    "不需要人工介入，我想了解私有化部署",
]
AFTER_SALES_CLARIFY = [
    "我这边需要提交一份售后单",
    "能帮我登记一下故障吗",
    "请帮我建一个售后记录",
    "我想申请售后处理",
    "麻烦提交一下问题反馈",
    "帮我登记报修信息",
    "请帮我建一个服务工单",
    "我要提交故障记录",
]
HANDOFF_EXTRA = [
    "我要请律师处理这件事",
    "我要申请退费",
    "请帮我解除合同",
    "合同我要终止合作",
    "我要找你们经理",
    "我要投诉你们的服务",
    "帮我转接人工坐席",
    "我要举报你们的负责人",
    "我要退订这个服务",
    "我要投诉到消费者协会",
    "你们负责人出来",
    "我准备走法律程序",
]
PRODUCT_CAPABILITY = [
    "智能客服回答准确率怎么样",
    "大模型会不会给出错误答案",
    "怎么保证机器人回答不出错",
    "你们有准确率测试报告吗",
    "系统断网还能用吗",
    "最多支持多少路并发",
]
# More colloquial / short-form customer-service training phrases (v4).
ORDER_CHAT_EXPLICIT = [
    "单子 {order} 咋样了",
    "帮我康康 {order} 的进度呗",
    "订单 {order} 现在卡在哪一步了",
    "我下单之后一直没动静，帮我看看订单 {order}",
]
ORDER_CHAT_GENERIC = [
    "系统啥时候给我部署好啊",
    "我们那个项目啥时候能验收",
]
ORDER_CHAT_FOLLOWUP = [
    "那现在啥进度",
    "啥时候能搞定",
]
PRODUCT_CHAT = [
    "你们这个咋收费啊",
    "能开票不",
    "支持私有化不",
    "能不能接抖音",
    "培训咋安排",
    "数据放哪儿啊安全吗",
    "有试用没",
    "报价单能发我一份吗",
]
AFTER_SALES_CHAT = [
    "系统崩了，赶紧看看",
    "后台进不去，一直转圈",
    "机器人瞎答，答的全不对",
    "上传文件报错了",
    "知识库搜出来的内容不对",
    "这个按钮怎么点都没反应",
]
CLARIFY_EXTRA = [
    "帮我提个工单",
    "我要反馈下售后问题",
    "麻烦建个工单",
    "我要报修",
    "帮我登记一下故障",
]
HANDOFF_CHAT = [
    "给我转人工吧",
    "能不能叫真人客服",
    "把你们管事的叫来",
    "我要投诉，太离谱了",
    "服务太差了，我要找领导",
    "我要退钱",
    "合同我不想继续了",
    "律师函我这边已经准备好了",
    "给我投诉渠道",
    "我要找你们老板理论",
    "你们售后太差了，我要举报",
]
HARD_CHAT = [
    ("我不投诉，别转人工，帮我看下订单 {order} 进度", "order-query", "order"),
    ("不要找领导的，我只想问问开票", "product-consult", None),
    ("不用叫真人，机器人告诉我费用就行", "product-consult", None),
    ("没有想退费，我就问问续费价格", "product-consult", None),
    ("系统崩了但不投诉，帮我修就行", "after-sales", None),
    ("人工智能客服会胡编吗", "product-consult", None),
    ("你们这个 AI 准确率咋样", "product-consult", None),
]
GENERAL_CHAT = [
    "您好",
    "谢谢啦",
    "先这样吧",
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


def answer(skill: str | None, order_no: str | None = None, need_clarify: bool = False) -> dict:
    return {"skill": skill, "order_no": order_no, "need_clarify": need_clarify}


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
        need_clarify: bool = False,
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
            "output": answer(skill, order_no, need_clarify),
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
    for i, template in enumerate(PRODUCT_CAPABILITY, 1):
        group = f"product_capability_{i:02d}"
        for prefix in PREFIXES:
            add("product", prefix + template, "product-consult", template_group=group)
    for i, template in enumerate(HANDOFF, 1):
        group = f"handoff_{i:02d}"
        for prefix in PREFIXES:
            add("handoff", prefix + template, "human-handoff", template_group=group)
    for i, template in enumerate(HANDOFF_EXTRA, 1):
        group = f"handoff_extra_{i:02d}"
        for prefix in PREFIXES:
            add("handoff", prefix + template, "human-handoff", template_group=group)
    for i, (template, skill, kind) in enumerate(NEGATION, 1):
        group = f"negation_{i:02d}"
        if kind == "order":
            for order in ORDERS:
                add("negation", template.format(order=order), skill, order, template_group=group)
        else:
            add("negation", template, skill, template_group=group)
    for i, template in enumerate(NEGATION_EXTRA, 1):
        group = f"negation_extra_{i:02d}"
        for prefix in PREFIXES:
            add("negation", prefix + template, "product-consult", template_group=group)
    for i, template in enumerate(AFTER_SALES_CLARIFY, 1):
        group = f"clarify_{i:02d}"
        for prefix in PREFIXES:
            add(
                "after_sales",
                prefix + template,
                "after-sales",
                template_group=group,
                need_clarify=True,
            )
    for i, template in enumerate(GENERAL, 1):
        group = f"general_{i:02d}"
        for prefix in PREFIXES:
            add("general", prefix + template, None, template_group=group)

    # v4 additions: colloquial / short-form service utterances.
    for i, template in enumerate(ORDER_CHAT_EXPLICIT, 1):
        group = f"order_chat_explicit_{i:02d}"
        for order in ORDERS:
            for prefix in PREFIXES:
                add("order", prefix + template.format(order=order), "order-query", order, template_group=group)
    for i, template in enumerate(ORDER_CHAT_GENERIC, 1):
        group = f"order_chat_generic_{i:02d}"
        for prefix in PREFIXES:
            add("order", prefix + template, "order-query", template_group=group)
    for i, template in enumerate(ORDER_CHAT_FOLLOWUP, 1):
        group = f"order_chat_followup_{i:02d}"
        for context in ORDERS:
            add("order_followup", template, "order-query", None, context, template_group=group)
    for i, template in enumerate(PRODUCT_CHAT, 1):
        group = f"product_chat_{i:02d}"
        for prefix in PREFIXES:
            add("product", prefix + template, "product-consult", template_group=group)
    for i, template in enumerate(AFTER_SALES_CHAT, 1):
        group = f"after_sales_chat_{i:02d}"
        for prefix in PREFIXES:
            add("after_sales", prefix + template, "after-sales", template_group=group)
    for i, template in enumerate(CLARIFY_EXTRA, 1):
        group = f"clarify_extra_{i:02d}"
        for prefix in PREFIXES:
            add("after_sales", prefix + template, "after-sales", template_group=group, need_clarify=True)
    for i, template in enumerate(HANDOFF_CHAT, 1):
        group = f"handoff_chat_{i:02d}"
        for prefix in PREFIXES:
            add("handoff", prefix + template, "human-handoff", template_group=group)
    for i, (template, skill, kind) in enumerate(HARD_CHAT, 1):
        group = f"hard_chat_{i:02d}"
        if kind == "order":
            for order in ORDERS:
                add("negation", template.format(order=order), skill, order, template_group=group)
        else:
            add("negation", template, skill, template_group=group)
    for i, template in enumerate(GENERAL_CHAT, 1):
        group = f"general_chat_{i:02d}"
        add("general", template, None, template_group=group)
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
    clarify_train = sum(1 for row in train if row["output"].get("need_clarify"))
    clarify_val = sum(1 for row in val if row["output"].get("need_clarify"))
    print(f"  need_clarify=true: train={clarify_train}, val={clarify_val}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
