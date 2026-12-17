"""v6: contrastive "does YOUR product do X" samples to fix the v5 regression.

v5 on the frozen test-set-v3 lost 8 rows, 6 of them the same shape: an absurd or
atypical capability question that DOES carry a company anchor
("你们的产品能治感冒吗", "你们这套系统能算命或者看风水吗") getting routed to null.
M1N1 negatives never contain "你们的/贵公司", so v5 leaned on topic-domain instead
of on the possession cue.

Two design rules keep this from just memorising the eight failures:

1. PAIRED CONTRAST. Every absurd predicate appears twice, once with a company
   anchor (product-consult) and once without one (null). The only differing
   feature is the anchor, so the model cannot win by learning "weird question ->
   give it a skill", which would have wrecked the 97.4% OOS score.
2. WHOLE-PREDICATE HOLDOUT. `template_group` is the predicate, so a predicate's
   pair never crosses splits. 16 predicates train, 8 predicates are held out
   completely and written as eval/possessive-probe-v1.jsonl. That probe is a
   brand-new set never used for training, and it is what actually shows whether
   the cue generalised; test-set-v3 can only show that the targeted category
   moved, because its failing inputs inspired this family.

Also a small family for the one non-null regression: v5 routed
"合同期内可以增加坐席数量吗" to human-handoff, because 坐席 reads as 人工坐席.

Usage:
  python training/make_v6_contrastive.py            # write v6 data files
  python training/make_v6_contrastive.py --show 12  # preview generated rows
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "training" / "data"
EVAL_OUT = ROOT / "eval"

# Absurd / out-of-catalogue capabilities. Deliberately NOT the phrasings used by
# test-set-v3's v3_w07/w08/w09/w12/w14, so a gain there is transfer, not copy.
PREDICATES = [
    "帮我遛狗", "预测下期彩票号码", "把感冒治好", "解一元二次方程", "给刚出生的猫起名字",
    "代我开家长会", "把这张照片修成证件照", "判断这碗汤里放没放香菜", "帮我抢演唱会的票",
    "把我的车开去保养", "测一下我家空气达不达标", "帮我写完毕业论文", "预测明天会不会下雨",
    "帮我把这段英文翻成火星文", "算出我这个八字合不合", "把房间打扫干净", "剪出这条视频的精华片段",
    "把我那盆快死的绿植救活", "替我去医院排队挂号", "判断这块地能不能盖楼", "教我家狗学会坐下",
    "帮我把体重减到六十公斤", "找出我丢在沙发缝里的钥匙", "推荐一只必中的股票",
]

# Company anchors: presence of one of these is the cue being taught.
ANCHORS = [
    "你们的{sys}能{p}吗",
    "想问下你们这套{sys}支持{p}吗",
    "贵公司的{sys}能不能{p}",
    "你们{sys}有{p}这个功能吗",
    "确认一下，你们系统可以{p}吗",
    "你们这个{sys}是不是能{p}",
]

# No company anchor at all: same content, must stay null.
MIRRORS = [
    "有人能{p}吗",
    "哪里能{p}",
    "{p}这种事靠谱吗",
    "市面上有没有能{p}的工具",
    "谁能{p}啊",
    "{p}该找谁做",
]

SYSTEMS = ["客服机器人", "智能助手", "平台", "这套软件", "后台", "产品线", "工单系统"]

# v3_p05 "合同期内可以增加坐席数量吗" -> human-handoff: 坐席 collided with 人工坐席.
SEAT_ROWS = [
    ("合同还没到期可以追加坐席吗", "product-consult"),
    ("我们买了50个坐席，能临时扩到60个吗", "product-consult"),
    ("按坐席收费还是按调用量收费", "product-consult"),
    ("一个坐席能给两个人用吗", "product-consult"),
    ("坐席数不够了，续一个要多少钱", "product-consult"),
    ("授权席位可以跨子公司共享吗", "product-consult"),
    ("你们坐席是按并发数算的吗", "product-consult"),
    ("买100个坐席有折扣吗", "product-consult"),
    ("闲置的坐席能不能退", "product-consult"),
    ("坐席和席位的区别是什么", "product-consult"),
]


def row(idx: int, prefix: str, category: str, group: str, text: str, skill: str | None) -> dict:
    return {
        "id": f"{prefix}_{idx:03d}",
        "category": category,
        "template_group": group,
        "input": text,
        "last_order_no": None,
        "output": {"skill": skill, "order_no": None, "need_clarify": False},
        "source": "v6 contrastive augmentation (make_v6_contrastive.py)",
        "notes": "v6_targeted_augmentation=yes cue=company_anchor"
        if skill == "product-consult" and prefix == "poss"
        else "v6_targeted_augmentation=yes",
    }


def build_pairs(rng: random.Random) -> list[dict]:
    rows: list[dict] = []
    for i, pred in enumerate(PREDICATES, 1):
        anchor = rng.choice(ANCHORS).format(sys=rng.choice(SYSTEMS), p=pred)
        mirror = rng.choice(MIRRORS).format(p=pred)
        group = f"possessive_{i:02d}"
        rows.append(row(i, "poss", "product", group, anchor, "product-consult"))
        rows.append(row(100 + i, "poss", "general", group, mirror, None))
    return rows


def split_by_group(rows: list[dict], holdout_groups: int, seed: int) -> tuple[list[dict], list[dict]]:
    groups = sorted({r["template_group"] for r in rows})
    rng = random.Random(seed)
    rng.shuffle(groups)
    held = set(groups[:holdout_groups])
    probe = [r for r in rows if r["template_group"] in held]
    train = [r for r in rows if r["template_group"] not in held]
    return train, probe


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row_ in rows:
            fh.write(json.dumps(row_, ensure_ascii=False) + "\n")


def v2_probe_row(r: dict, idx: int) -> dict:
    return {
        "id": f"ppb_{idx:03d}",
        "category": r["category"],
        "template_group": r["template_group"],
        "input": r["input"],
        "expected_skill": r["output"]["skill"],
        "expected_need_clarify": r["output"]["need_clarify"],
        "review_status": "pending",
        "source": r["source"],
        "notes": "holdout predicate group of the v6 possessive family; never trained on",
    }


def frozen_guard(new_rows: list[dict]) -> None:
    """Refuse to emit any new row that collides with a frozen evaluation split.

    The v6 family was designed after reading test-set-v3's failures, so copying a
    test input into training is a real hazard rather than a theoretical one. Uses
    the same metric as eval/validate_dataset.py so both agree.
    """
    sys.path.insert(0, str(ROOT))
    from agentapp.dataset_checks import char_bigrams, jaccard

    frozen: list[tuple[str, str, str]] = []
    for name in ("eval/test-set-v3.jsonl", "eval/oos-set-v1.jsonl", "training/data/routing_val.jsonl"):
        path = ROOT / name
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                frozen.append((name, str(rec["id"]), rec["input"]))
    frozen_bg = [(name, rid, text2, char_bigrams(text2)) for name, rid, text2 in frozen]
    clashes = []
    for new in new_rows:
        bg = char_bigrams(new["input"])
        for name, rid, text2, fbg in frozen_bg:
            score = jaccard(bg, fbg)
            if score >= 0.8:
                clashes.append(f"{new['id']} vs {name}:{rid} Jaccard {score:.2f}: {text2}")
    if clashes:
        raise SystemExit(
            "refusing to write v6 data, these new rows collide with frozen splits:\n  "
            + "\n  ".join(clashes)
        )
    print(f"frozen_guard: {len(new_rows)} new rows vs {len(frozen)} frozen rows -> clean")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=626)
    ap.add_argument("--holdout-groups", type=int, default=8)
    ap.add_argument("--show", type=int, default=0)
    ap.add_argument("--base", default="routing_train_v5.jsonl")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    all_pairs = build_pairs(rng)
    train_pairs, probe_pairs = split_by_group(all_pairs, args.holdout_groups, args.seed)
    seat_rows = [
        row(i, "seat", "product", f"seat_terms_{i:02d}", text, skill)
        for i, (text, skill) in enumerate(SEAT_ROWS, 1)
    ]
    new_train = train_pairs + seat_rows
    frozen_guard(new_train + probe_pairs)
    if args.show:
        for r in (new_train + probe_pairs)[: args.show]:
            print(f"  [{r['template_group']}] {r['input']} -> {r['output']['skill']}")
        return 0

    base = [json.loads(l) for l in (DATA / args.base).read_text(encoding="utf-8").splitlines() if l.strip()]
    v6_train = base + new_train
    train_path = DATA / "routing_train_v6.jsonl"
    write_jsonl(train_path, v6_train)

    probe_rows = [v2_probe_row(r, i) for i, r in enumerate(
        sorted(probe_pairs, key=lambda x: (x["template_group"], x["id"])), 1)]
    probe_path = EVAL_OUT / "possessive-probe-v1.jsonl"
    write_jsonl(probe_path, probe_rows)

    def dist(rows: list[dict], key: str) -> dict:
        return dict(sorted(collections.Counter(
            "null" if r[key] is None else r[key] for r in rows).items()))

    print(f"{train_path}: {len(v6_train)} rows (base {len(base)} + {len(new_train)} new)")
    print(f"  skills: {dist([r['output'] for r in v6_train], 'skill')}")
    null_share = 100.0 * dist([r['output'] for r in v6_train], 'skill')['null'] / len(v6_train)
    print(f"  null share: {null_share:.1f}%")
    print(f"  new rows kept their own ids: {new_train[0]['id']} .. {new_train[-1]['id']}")
    print(f"  new train predicate groups: {len({r['template_group'] for r in new_train})}")
    print(f"{probe_path}: {len(probe_rows)} rows, groups "
          f"{sorted({r['template_group'] for r in probe_rows})}")
    print(f"  probe skills: {dist(probe_rows, 'expected_skill')}")
    print("  probe is review_status=pending; validate then freeze it separately")
    return 0


if __name__ == "__main__":
    sys.exit(main())
