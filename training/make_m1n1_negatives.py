"""Build out-of-scope negatives and a frozen OOS eval slice from M1N1 zh-CN.

Source: SetFit/amazon_massive_scenario_zh-CN (M1N1 amazon_massive_zh-CN),
downloaded to training/data/external/massive_zh_{train,validation,test}.jsonl.

Design (intent-disjoint, so cross-split leakage is structurally impossible):

  TRAIN_CONFUSABLE  takeaway, recommendation   -> confusable with product-consult
  TRAIN_REMOTE      calendar, play, email, iot, lists, alarm, music, audio
  EVAL_CONFUSABLE   qa, general, transport     -> unseen intent, request-shaped
  EVAL_REMOTE       weather, news, social, cooking, datetime -> unseen intent, plain

Training negatives only come from TRAIN_* intents; every EVAL_* intent is held
out completely. The frozen OOS slice therefore measures generalisation to
never-seen out-of-scope intents, and EVAL_CONFUSABLE is the conservative half.

Text tiering (applied before sampling, on train+val+test alike):
  unsafe -> hits business vocabulary or an order-number pattern: labelling it
             null would be wrong ("我的订单什么时候到" is order-query here), so
             it is dropped from training and evaluation alike.
  vague  -> a request verb with no topic ("查一下"). It sits directly on the
             boundary and would teach the model to refuse real order queries, so
             it is dropped. Short topical nulls ("停止", "几点") are kept: real
             WeChat traffic is full of them and routing_train.jsonl already
             treats "给我讲个脑筋急转弯" as null.
  requesty -> reads like a service request ("帮我/我要/怎么...") -> hard negative
  plain    -> statement, command or factual question -> easy negative

Usage:
  python training/make_m1n1_negatives.py            # build everything
  python training/make_m1n1_negatives.py --report    # distributions only
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "training" / "data" / "external"
TRAIN_OUT = ROOT / "training" / "data"
EVAL_OUT = ROOT / "eval"

SOURCE_FILES = {
    "train": EXT / "massive_zh_train.jsonl",
    "val": EXT / "massive_zh_validation.jsonl",
    "test": EXT / "massive_zh_test.jsonl",
}

TRAIN_CONFUSABLE = ("takeaway", "recommendation")
TRAIN_REMOTE = ("calendar", "play", "email", "iot", "lists", "alarm", "music", "audio")
EVAL_CONFUSABLE = ("qa", "general", "transport")
EVAL_REMOTE = ("weather", "news", "social", "cooking", "datetime")

BUSINESS_TERMS = {
    "order-query": ("订单", "单号", "运单", "物流", "快递", "发货", "签收", "包裹", "到货"),
    "after-sales": ("退款", "退货", "售后", "换货", "投诉", "赔偿", "维修", "质保"),
    "product-consult": ("价格", "报价", "多少钱", "优惠", "折扣", "库存", "有货", "型号",
                        "规格", "下单", "付款", "发票", "续费", "商品"),
    "human-handoff": ("人工", "客服", "经理", "主管", "转接"),
}
# Substrings that trip a term but carry no business meaning here
# ("人工智能" contains "人工", "人机交互" contains "机器"...).
ALLOW_PHRASES = ("人工智能", "机器学习", "深度学习")

# Extra exclusions applied to the frozen eval slice only. Training keeps these
# rows on purpose ("帮我买点番茄" is the boundary signal), but for evaluation a
# purchase-shaped utterance is a labelable judgement call, and a wrong score
# there would not be defensible. The eval pool is large enough to drop them.
EVAL_EXTRA_UNSAFE = ("买", "卖", "售", "订购", "费用")
REQUEST_CUES = ("帮我", "我想", "我要", "能不能", "可不可以", "麻烦", "请", "怎么", "如何",
                "给我", "查一下", "看下", "来点", "来首", "放首", "定个", "设个", "加个", "推荐")

ORDER_LIKE = re.compile(r"[A-Za-z]{2}\d{9,}")
PUNCT = re.compile(r"[\s，。！？、,.!?：:；;\"'“”‘’（）()\[\]【】《》<>~%…—\-+*/]")
VAGUE_REQUEST_LEN = 5


def normalise(text: str) -> str:
    return PUNCT.sub("", text).lower()


def business_hits(text: str) -> list[str]:
    probe = text
    for allow in ALLOW_PHRASES:
        probe = probe.replace(allow, "")
    hits = [term for terms in BUSINESS_TERMS.values() for term in terms if term in probe]
    if ORDER_LIKE.search(text):
        hits.append("<order-number>")
    return hits


def classify(text: str) -> tuple[str, str]:
    stripped = text.strip()
    hits = business_hits(stripped)
    if hits:
        return "unsafe", ",".join(sorted(set(hits))[:3])
    norm = normalise(stripped)
    cues = [cue for cue in REQUEST_CUES if cue in stripped]
    if cues and len(norm) < VAGUE_REQUEST_LEN:
        return "vague", f"len={len(norm)} cues={','.join(cues[:2])}"
    if cues:
        return "requesty", ",".join(cues[:2])
    return "plain", ""


def load_pool(split: str) -> list[dict]:
    rows = []
    for line in SOURCE_FILES[split].read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def build_tiers(splits: tuple[str, ...]) -> dict[str, list[dict]]:
    """Tier every M1N1 row, keeping the first occurrence of duplicate text."""
    seen: set[str] = set()
    tiers: dict[str, list[dict]] = collections.defaultdict(list)
    for split in splits:
        for row in load_pool(split):
            text = str(row.get("text", "")).strip()
            intent = str(row.get("label_text", ""))
            if not text or not intent:
                continue
            norm = normalise(text)
            if norm in seen:
                continue
            seen.add(norm)
            tier, reason = classify(text)
            if tier in ("unsafe", "vague"):
                tiers[tier].append({"intent": intent, "text": text, "reason": reason})
                continue
            tiers[tier].append({"intent": intent, "text": text, "split": split, "tier": tier,
                                "source_id": row.get("id"), "reason": reason})
    return tiers


def allocate(counts: dict[str, int], total: int, minimum: int = 1) -> dict[str, int]:
    """Largest-remainder proportional allocation with a per-stratum floor."""
    intents = [k for k, v in counts.items() if v > 0]
    if not intents or total <= 0:
        return {}
    pool = sum(counts[i] for i in intents)
    quota = min(total, pool)
    base = {i: min(counts[i], max(minimum, int(quota * counts[i] / pool))) for i in intents}
    # shrink from the largest strata if the floors overshoot the budget
    while sum(base.values()) > quota:
        biggest = max((i for i in intents if base[i] > minimum), key=lambda i: base[i], default=None)
        if biggest is None:
            return {i: min(base[i], counts[i]) for i in intents}
        base[biggest] -= 1
    # grow towards the budget by remainder, capped by availability
    order = sorted(intents, key=lambda i: (quota * counts[i] / pool) - base[i], reverse=True)
    while sum(base.values()) < quota:
        grown = False
        for i in order:
            if base[i] < counts[i] and sum(base.values()) < quota:
                base[i] += 1
                grown = True
        if not grown:
            break
    return base


def sample(rows: list[dict], total: int, rng: random.Random,
           minimum: int = 1) -> list[dict]:
    by_intent: dict[str, list[dict]] = collections.defaultdict(list)
    for row in rows:
        by_intent[row["intent"]].append(row)
    for bucket in by_intent.values():
        rng.shuffle(bucket)
    plan = allocate({i: len(b) for i, b in by_intent.items()}, total, minimum)
    out: list[dict] = []
    for intent, count in sorted(plan.items()):
        out.extend(by_intent[intent][:count])
    rng.shuffle(out)
    return out


def legacy_row(rid: str, category: str, group: str, text: str, notes: str) -> dict:
    return {
        "id": rid,
        "category": category,
        "template_group": group,
        "input": text,
        "last_order_no": None,
        "output": {"skill": None, "order_no": None, "need_clarify": False},
        "source": "M1N1/amazon_massive_zh-CN",
        "notes": notes,
    }


def v2_row(rid: str, category: str, group: str, text: str, notes: str) -> dict:
    return {
        "id": rid,
        "category": category,
        "template_group": group,
        "input": text,
        "expected_skill": None,
        "expected_need_clarify": False,
        "review_status": "pending",
        "source": "M1N1/amazon_massive_zh-CN (SetFit/amazon_massive_scenario_zh-CN)",
        "notes": notes,
    }


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def report_tiers(tiers: dict[str, list[dict]]) -> None:
    for tier in ("unsafe", "vague", "requesty", "plain"):
        bucket = tiers.get(tier, [])
        dist = collections.Counter(r["intent"] for r in bucket)
        print(f"[{tier}] {len(bucket)} rows, {len(dist)} intents")
        print("   " + ", ".join(f"{i}:{n}" for i, n in dist.most_common()))


def sample_tier(rows: list[dict], tier: str) -> list[dict]:
    return [r for r in rows if r["tier"] == tier]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=20261216)
    ap.add_argument("--negatives", type=int, default=128,
                    help="M1N1 negatives to add to routing_train.jsonl")
    ap.add_argument("--confusable-share", type=float, default=0.5,
                    help="share of added negatives taken from TRAIN_CONFUSABLE intents")
    ap.add_argument("--requesty-share", type=float, default=0.5,
                    help="share of added negatives shaped like service requests")
    ap.add_argument("--eval-rows", type=int, default=80)
    ap.add_argument("--eval-requesty-share", type=float, default=0.4)
    ap.add_argument("--report", action="store_true", help="print tier distributions only")
    ap.add_argument("--freeze", action="store_true",
                    help="after human review: flip eval/oos-set-v1.jsonl to reviewed, "
                         "recompute sha256 and stamp frozen_at in the manifest")
    ap.add_argument("--drop", default="",
                    help="comma-separated eval ids removed by human review (audit trail)")
    ap.add_argument("--relabel", default="",
                    help="comma-separated id=skill pairs, e.g. oosv1_0027=product-consult")
    args = ap.parse_args()

    eval_path = EVAL_OUT / "oos-set-v1.jsonl"
    manifest_path = EVAL_OUT / "oos-set-v1.manifest.json"

    if args.drop or args.relabel:
        dropped = {x.strip() for x in args.drop.split(",") if x.strip()}
        relabels = dict(x.split("=", 1) for x in args.relabel.split(",") if x.strip())
        rows = [json.loads(l) for l in eval_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        kept = []
        for row in rows:
            if row["id"] in dropped:
                print(f"dropped {row['id']}: {row['input']}")
                continue
            if row["id"] in relabels:
                skill = relabels[row["id"]]
                if skill not in ("order-query", "after-sales", "product-consult",
                                 "human-handoff", "null"):
                    raise SystemExit(f"unknown skill in --relabel: {skill!r}")
                row["expected_skill"] = None if skill == "null" else skill
                row["expected_need_clarify"] = False
                row["notes"] += f" adjudication=expected_skill:{skill}"
                row["review_status"] = "adjudicated"
                print(f"relabeled {row['id']} -> {skill}: {row['input']}")
            kept.append(row)
        write_jsonl(eval_path, kept)
        print(f"rows {len(rows)} -> {len(kept)}; rerun --freeze to stamp the manifest")
        return 0

    if args.freeze:
        rows = [json.loads(l) for l in eval_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        for row in rows:
            row["review_status"] = "reviewed"
        write_jsonl(eval_path, rows)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["review_status"] = "reviewed"
        manifest["reviewed_by"] = "user"
        manifest["notes"] = "Held-out MASSIVE scenarios disjoint from training negatives. Review status and label counts reflect the current rows."
        manifest["frozen_at"] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
        manifest["sha256"] = sha256(eval_path)
        manifest["rows"] = len(rows)
        manifest["label_distribution"] = dict(sorted(collections.Counter(
            "null" if r["expected_skill"] is None else r["expected_skill"] for r in rows).items()))
        manifest["category_distribution"] = dict(sorted(collections.Counter(
            r["category"] for r in rows).items()))
        manifest["tier_distribution"] = dict(sorted(collections.Counter(
            r["notes"].split("tier=")[1].split()[0] for r in rows).items()))
        manifest["need_clarify_true"] = sum(1 for r in rows if r["expected_need_clarify"])
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
        print(f"frozen {eval_path}: rows={len(rows)} sha256={manifest['sha256']}")
        return 0

    rng = random.Random(args.seed)
    tiers = build_tiers(("train", "val", "test"))
    report_tiers(tiers)
    if args.report:
        return 0

    train_rows = [r for tier in ("requesty", "plain") for r in tiers[tier]
                  if r["split"] in ("train", "val")]
    eval_rows = [r for tier in ("requesty", "plain") for r in tiers[tier] if r["split"] == "test"]

    # ---- 1. negative pools (train intents only, never used for evaluation) ----
    confusable = [r for r in train_rows if r["intent"] in TRAIN_CONFUSABLE]
    remote = [r for r in train_rows if r["intent"] in TRAIN_REMOTE]
    write_jsonl(EXT / "m1n1_zh_neg_confusable.jsonl", [
        legacy_row(f"m1n1c_{i:05d}", f"m1n1_{r['intent']}", f"m1n1_{r['intent']}_{i:05d}",
                   r["text"], f"tier={r['tier']} intent={r['intent']} cues={r['reason']}")
        for i, r in enumerate(sorted(confusable, key=lambda x: str(x["source_id"])), 1)])
    write_jsonl(EXT / "m1n1_zh_neg_remote.jsonl", [
        legacy_row(f"m1n1r_{i:05d}", f"m1n1_{r['intent']}", f"m1n1_{r['intent']}_{i:05d}",
                   r["text"], f"tier={r['tier']} intent={r['intent']} cues={r['reason']}")
        for i, r in enumerate(sorted(remote, key=lambda x: str(x["source_id"])), 1)])

    # ---- 2. frozen OOS eval slice (held-out intents, v2 test format) ----
    eval_pool = [r for r in eval_rows if r["intent"] in EVAL_CONFUSABLE + EVAL_REMOTE
                 and not any(t in r["text"] for t in EVAL_EXTRA_UNSAFE)]
    n_eval_req = int(round(args.eval_rows * args.eval_requesty_share))
    chosen = (sample(sample_tier(eval_pool, "requesty"), n_eval_req, rng, minimum=2)
              + sample(sample_tier(eval_pool, "plain"), args.eval_rows - n_eval_req, rng, minimum=6))
    eval_out: list[dict] = []
    for i, r in enumerate(sorted(chosen, key=lambda x: (x["intent"], str(x["source_id"]))), 1):
        tier = "oos_confusable" if r["intent"] in EVAL_CONFUSABLE else "oos_remote"
        eval_out.append(v2_row(
            f"oosv1_{i:04d}", f"m1n1_{r['intent']}", f"m1n1_{r['intent']}_{i:04d}", r["text"],
            f"tier={tier} m1n1_tier={r['tier']} split=test source_id={r['source_id']} cues={r['reason']}"))
    write_jsonl(eval_path, eval_out)
    manifest = {
        "name": "oos-set-v1",
        "version": "v1",
        "file": "eval/oos-set-v1.jsonl",
        "rows": len(eval_out),
        "sha256": sha256(eval_path),
        "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "frozen_at": None,
        "review_status": "pending",
        "reviewed_by": None,
        "label_distribution": {"null": len(eval_out)},
        "category_distribution": dict(sorted(collections.Counter(
            r["category"] for r in eval_out).items())),
        "tier_distribution": dict(sorted(collections.Counter(
            r["notes"].split("tier=")[1].split()[0] for r in eval_out).items())),
        "need_clarify_true": 0,
        "source": "M1N1/amazon_massive_zh-CN test split via hf-mirror.com",
        "notes": "Held-out MASSIVE scenarios disjoint from training negatives. Review before freezing.",
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # ---- 3. merged v5 training file ----
    base_path = TRAIN_OUT / "routing_train.jsonl"
    base = [json.loads(l) for l in base_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    n_confusable = int(round(args.negatives * args.confusable_share))
    n_remote = args.negatives - n_confusable
    n_c_req = int(round(n_confusable * args.requesty_share))
    n_r_req = int(round(n_remote * args.requesty_share))
    neg = (sample(sample_tier(confusable, "requesty"), n_c_req, rng)
           + sample(sample_tier(confusable, "plain"), n_confusable - n_c_req, rng)
           + sample(sample_tier(remote, "requesty"), n_r_req, rng)
           + sample(sample_tier(remote, "plain"), n_remote - n_r_req, rng))
    neg_out = []
    for i, r in enumerate(sorted(neg, key=lambda x: (x["intent"], str(x["source_id"]))), 1):
        role = "confusable" if r["intent"] in TRAIN_CONFUSABLE else "remote"
        neg_out.append(legacy_row(
            f"m1n1v5_{i:04d}", f"m1n1_{r['intent']}", f"m1n1_{r['intent']}_v5_{i:04d}", r["text"],
            f"role={role} m1n1_tier={r['tier']} split={r['split']} source_id={r['source_id']} cues={r['reason']}"))
    v5_path = TRAIN_OUT / "routing_train_v5.jsonl"
    write_jsonl(v5_path, base + neg_out)

    merged = [r for r in base + neg_out]
    skills = collections.Counter(
        "null" if r["output"]["skill"] is None else r["output"]["skill"] for r in merged)
    null_pct = 100.0 * skills["null"] / len(merged)
    print("\n--- outputs ---")
    print(f"{EXT / 'm1n1_zh_neg_confusable.jsonl'}: {len(confusable)}")
    print(f"{EXT / 'm1n1_zh_neg_remote.jsonl'}: {len(remote)}")
    print(f"{eval_path}: {len(eval_out)} rows, sha256={manifest['sha256'][:16]}...")
    print(f"  categories: {manifest['category_distribution']}")
    print(f"  tiers: {manifest['tier_distribution']}")
    print(f"{v5_path}: {len(merged)} rows (base {len(base)} + {len(neg_out)} negatives)")
    print(f"  skills: {dict(sorted(skills.items()))}")
    print(f"  null share: {null_pct:.1f}% (was {100.0 * collections.Counter('null' if r['output']['skill'] is None else r['output']['skill'] for r in base)['null'] / len(base):.1f}%)")
    print(f"  negative roles: {dict(collections.Counter(r['notes'].split('role=')[1].split()[0] for r in neg_out))}")
    print(f"  negative intents: {dict(collections.Counter(r['category'] for r in neg_out))}")
    print(f"  negative m1n1 tiers: {dict(collections.Counter(r['notes'].split('m1n1_tier=')[1].split()[0] for r in neg_out))}")
    print(f"  eval m1n1 tiers: {dict(collections.Counter(r['notes'].split('m1n1_tier=')[1].split()[0] for r in eval_out))}")
    print("\n--- sample eval rows ---")
    for row in eval_out[:8]:
        print(f"  {row['id']} {row['category']}: {row['input']}")
    print("\n--- sample confusable negatives ---")
    for row in [r for r in neg_out if "role=confusable" in r["notes"]][:8]:
        print(f"  {row['id']} {row['category']}: {row['input']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
