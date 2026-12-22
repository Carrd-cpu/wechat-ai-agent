"""Evaluate skill routing against eval/test-set-v1.jsonl.

Examples:
    python eval/run_eval.py --router rules
    python eval/run_eval.py --router local_llm --model-dir G:/AI/models/Qwen3-1.7B-base
    python eval/run_eval.py --router local_llm_fallback

Outputs go to eval/results/<router>.summary.json and .predictions.jsonl.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.paths import DEFAULT_CONFIG_PATH, DEFAULT_SKILLS_DIR  # noqa: E402
from agentapp.routing import RuleRouter  # noqa: E402
from agentapp.skills import SkillRegistry  # noqa: E402
from agentapp.storage import load_json  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate skill routing on labeled cases")
    parser.add_argument("--router", choices=["rules", "local_llm", "local_llm_fallback", "triage", "triage_v5", "triage_semantic"], default="rules")
    parser.add_argument("--cases", default=str(ROOT / "eval" / "test-set-v1.jsonl"))
    parser.add_argument("--model-dir", default="G:/AI/models/Qwen3-1.7B-base")
    parser.add_argument("--adapter-dir", default=None, help="Optional LoRA adapter directory")
    parser.add_argument("--run-name", default=None, help="Output file prefix (defaults to --router)")
    parser.add_argument("--results-dir", default=str(ROOT / "eval" / "results"))
    return parser.parse_args()


def make_router(kind: str, model_dir: str, adapter_dir: str | None = None):
    skills = SkillRegistry.load(DEFAULT_SKILLS_DIR)
    config = load_json(DEFAULT_CONFIG_PATH, {})
    handoff_keywords = (config.get("safety") or {}).get("handoff_keywords", ())
    rule_router = RuleRouter(skills, handoff_keywords=handoff_keywords)
    if kind == "rules":
        return rule_router
    if kind in ("triage", "triage_v5", "triage_semantic"):
        from agentapp.triage import make_triage
        return make_triage(kind, skills, handoff_keywords, model_dir, adapter_dir)
    from agentapp.local_router import LocalModelRouter

    fallback = rule_router if kind == "local_llm_fallback" else None
    return LocalModelRouter(model_dir=model_dir, fallback_router=fallback, adapter_dir=adapter_dir)


def main() -> int:
    args = parse_args()
    cases = [json.loads(line) for line in Path(args.cases).read_text(encoding="utf-8").splitlines() if line.strip()]
    router = make_router(args.router, args.model_dir, args.adapter_dir)
    run_name = args.run_name or args.router

    predictions = []
    skill_correct = 0
    order_total = 0
    order_correct = 0
    clarify_total = 0
    clarify_correct = 0
    parse_errors = 0
    per_category: dict[str, list[bool]] = {}
    failures = []

    for case in cases:
        context = {"last_order_no": case.get("last_order_no") or ""}
        decision = router.route(case["input"], context)
        expected_skill = case.get("expected_skill")
        skill_ok = decision.skill == expected_skill
        skill_correct += int(skill_ok)
        per_category.setdefault(case.get("category", "unknown"), []).append(skill_ok)

        expected_order = case.get("expected_order_no")
        order_ok = None
        if expected_order:
            order_total += 1
            order_ok = decision.order_no == expected_order
            order_correct += int(order_ok)
        expected_clarify = case.get("expected_need_clarify")
        clarify_ok = None
        if isinstance(expected_clarify, bool):
            clarify_total += 1
            clarify_ok = decision.need_clarify == expected_clarify
            clarify_correct += int(clarify_ok)
        if decision.error:
            parse_errors += 1

        row = {
            "id": case["id"],
            "category": case.get("category"),
            "input": case["input"],
            "last_order_no": case.get("last_order_no"),
            "expected_skill": expected_skill,
            "predicted_skill": decision.skill,
            "skill_ok": skill_ok,
            "expected_order_no": expected_order,
            "predicted_order_no": decision.order_no,
            "order_ok": order_ok,
            "expected_need_clarify": expected_clarify if isinstance(expected_clarify, bool) else None,
            "need_clarify": decision.need_clarify,
            "need_clarify_ok": clarify_ok,
            "source": decision.source,
            "note": decision.note,
            "raw": decision.raw,
            "error": decision.error,
        }
        predictions.append(row)
        if not skill_ok or (order_ok is False) or (clarify_ok is False):
            failures.append(row)

    results_dir = Path(args.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    pred_path = results_dir / f"{run_name}.predictions.jsonl"
    summary_path = results_dir / f"{run_name}.summary.json"
    pred_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in predictions) + "\n",
        encoding="utf-8",
    )
    total = len(cases)
    summary = {
        "run_name": run_name,
        "router": args.router,
        "model_dir": args.model_dir if args.router != "rules" else None,
        "adapter_dir": args.adapter_dir,
        "total": total,
        "skill_correct": skill_correct,
        "skill_accuracy": round(skill_correct / total, 4) if total else 0.0,
        "order_no_total": order_total,
        "order_no_correct": order_correct,
        "order_no_accuracy": round(order_correct / order_total, 4) if order_total else None,
        "need_clarify_total": clarify_total,
        "need_clarify_correct": clarify_correct,
        "need_clarify_accuracy": round(clarify_correct / clarify_total, 4) if clarify_total else None,
        "parse_errors": parse_errors,
        "per_category_accuracy": {
            cat: round(sum(values) / len(values), 4) for cat, values in sorted(per_category.items())
        },
        "failures": failures,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Router: {args.router} (run: {run_name})")
    print(f"Skill accuracy: {skill_correct}/{total} = {summary['skill_accuracy']:.1%}")
    print(f"Order-no accuracy: {order_correct}/{order_total} = {summary['order_no_accuracy']}" if order_total else "Order-no accuracy: n/a")
    print(f"Need-clarify accuracy: {clarify_correct}/{clarify_total} = {summary['need_clarify_accuracy']}" if clarify_total else "Need-clarify accuracy: n/a")
    print(f"Parse errors: {parse_errors}")
    print("Per-category skill accuracy:")
    for cat, acc in summary["per_category_accuracy"].items():
        print(f"  {cat}: {acc:.1%}")
    if failures:
        print("Failures:")
        for row in failures:
            detail = f"skill {row['expected_skill']} -> {row['predicted_skill']}"
            if row["order_ok"] is False:
                detail += f"; order {row['expected_order_no']} -> {row['predicted_order_no']}"
            if row["need_clarify_ok"] is False:
                detail += f"; need_clarify {row['expected_need_clarify']} -> {row['need_clarify']}"
            if row["error"]:
                detail += f"; error={row['error']}"
            print(f"  [{row['id']}] {row['input']} ({detail})")
    print(f"Saved: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
