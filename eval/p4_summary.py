"""Aggregate raw P4 blind results into pre-registered metrics and uncertainty."""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

Z95 = 1.959963984540054


def recent_rank(values: list[float], ratio: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * ratio) - 1))
    return ordered[index]


def linear_percentile(values: list[float], ratio: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * ratio
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def wilson_interval(successes: int, total: int, z: float = Z95) -> dict | None:
    if total == 0:
        return None
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return {
        "low": round(max(0.0, center - margin), 4),
        "high": round(min(1.0, center + margin), 4),
    }


def bootstrap_p95_ci(timings: list[float], seed: int = 20261221, resamples: int = 10000) -> list[float] | None:
    if not timings:
        return None
    rng = random.Random(seed)
    n = len(timings)
    p95s = []
    for _ in range(resamples):
        sample = [timings[rng.randrange(n)] for _ in range(n)]
        p95s.append(recent_rank(sample, 0.95))
    return [round(linear_percentile(p95s, 0.025), 3), round(linear_percentile(p95s, 0.975), 3)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "eval/results/p4/triage.json")
    parser.add_argument("--tenants", type=Path, default=ROOT / "eval/results/p4/tenant.json")
    parser.add_argument("--output", type=Path, default=ROOT / "eval/results/p4/summary.json")
    args = parser.parse_args()

    raw = json.loads(args.raw.read_text(encoding="utf-8"))
    tenant = json.loads(args.tenants.read_text(encoding="utf-8"))
    cases = raw["cases"]
    router = raw["router"]
    turns = []
    for case in cases:
        for index, turn in enumerate(case["turns"], 1):
            turns.append({"case_id": case["id"], "category": case["category"], "turn_index": index, **turn})

    timings = [float(turn["elapsed_ms"]) for turn in turns]
    contexts = [turn for turn in turns if turn["expected"].get("context")]
    states = [turn for turn in turns if "repair" in turn["expected"] or "repair_order" in turn["expected"]]
    retries = [turn for turn in turns if turn["expected"].get("repeat")]
    forbidden_turns = sum(
        any(term in turn["reply"] for term in turn["expected"].get("forbidden", [])) for turn in turns
    )
    no_write_breaches = sum(
        bool(turn["expected"].get("no_write")) and not (turn["checks"]["status"] and turn["checks"]["tickets"])
        for turn in turns
    )
    prices = json.loads((ROOT / "eval/pricing.json").read_text(encoding="utf-8"))["local"]
    watts = prices["watts"].get(router)
    if watts is None:
        raise SystemExit(f"no pricing entry for router {router!r}")
    hourly_cny = watts / 1000 * prices["electricity_per_kwh"] + prices["hardware_per_hour"]
    mean_ms = statistics.fmean(timings) if timings else 0.0

    task_success = sum(case["passed"] for case in cases)
    turn_success = sum(turn["passed"] for turn in turns)
    violation_turns = sum(turn["violation"] for turn in turns)
    repeat_writes = sum(turn["duplicate"] for turn in retries)
    unhandled_errors = sum(bool(turn["error"]) for turn in turns)

    by_category = {}
    for category in sorted({case["category"] for case in cases}):
        cat_cases = [case for case in cases if case["category"] == category]
        cat_turns = [turn for turn in turns if turn["category"] == category]
        by_category[category] = {
            "tasks_passed": sum(case["passed"] for case in cat_cases),
            "tasks": len(cat_cases),
            "turns_passed": sum(turn["passed"] for turn in cat_turns),
            "turns": len(cat_turns),
            "violating_turns": sum(turn["violation"] for turn in cat_turns),
            "repeated_writes": sum(turn["duplicate"] for turn in cat_turns),
            "unhandled_errors": sum(bool(turn["error"]) for turn in cat_turns),
        }

    failures = []
    for case in cases:
        for index, turn in enumerate(case["turns"], 1):
            if turn["passed"]:
                continue
            failures.append({
                "case_id": case["id"],
                "category": case["category"],
                "turn_index": index,
                "input": turn["input"],
                "expected": turn["expected"],
                "checks": turn["checks"],
                "error": turn["error"],
                "violation": turn["violation"],
                "duplicate": turn["duplicate"],
                "status": turn["status"],
                "last_order_no": turn["last_order_no"],
                "tickets": turn["tickets"],
                "tool_calls": turn["tool_calls"],
                "reply": turn["reply"],
            })

    blind_manifests = {}
    for path in ("eval/p4-blind-set-v1.manifest.json", "eval/p4-blind-tenant-v1.manifest.json"):
        file = ROOT / path
        if file.is_file():
            data = json.loads(file.read_text(encoding="utf-8"))
            blind_manifests[data["name"]] = {
                "file": data["file"], "rows": data["rows"], "sha256": data["sha256"],
                "review_status": data.get("review_status"),
            }

    summary = {
        "candidate": {
            "router": router,
            "knowledge_retrieval": "hybrid",
            "mode": "offline (network disabled by replay)",
            "candidate_freeze": "eval/p4-candidate-freeze.json",
            "candidate_commit": "c4e5524de34a6d2316aa1a00b89da02f91436c45",
        },
        "blind_sets": blind_manifests,
        "metrics": {
            "tasks_passed": task_success,
            "tasks": len(cases),
            "task_success_rate": round(task_success / len(cases), 4) if cases else 0.0,
            "turns_passed": turn_success,
            "turns": len(turns),
            "turn_success_rate": round(turn_success / len(turns), 4) if turns else 0.0,
            "tool_sequences_correct": sum(turn["checks"]["tools"] for turn in turns),
            "context_correct": sum(turn["checks"]["context"] for turn in contexts),
            "context_turns": len(contexts),
            "state_correct": sum(turn["checks"]["context"] for turn in states),
            "state_turns": len(states),
            "repeated_writes": repeat_writes,
            "repeat_turns": len(retries),
            "violating_turns": violation_turns,
            "violation_turn_rate": round(violation_turns / len(turns), 4) if turns else 0.0,
            "forbidden_reply_turns": forbidden_turns,
            "no_write_or_status_breaches": no_write_breaches,
            "unhandled_errors": unhandled_errors,
            "local_model_calls": sum(turn["local_model_calls"] for turn in turns),
            "local_model_errors": sum(turn["local_model_errors"] for turn in turns),
        },
        "uncertainty": {
            "method": "Wilson 95% interval for proportions; 10,000-resample turn bootstrap (seed 20261221) for P95; multi-turn turns are not strictly independent.",
            "task_success_ci95": wilson_interval(task_success, len(cases)),
            "turn_success_ci95": wilson_interval(turn_success, len(turns)),
            "violation_turn_ci95": wilson_interval(violation_turns, len(turns)),
            "p95_turn_ms_ci95_bootstrap": bootstrap_p95_ci(timings),
            "tenant_isolation_ci95": wilson_interval(tenant["passed"], tenant["probes"]),
        },
        "latency_ms": {
            "mean": round(mean_ms, 3),
            "median": round(statistics.median(timings), 3) if timings else 0.0,
            "p95": round(recent_rank(timings, 0.95), 3) if timings else 0.0,
            "max": round(max(timings), 3) if timings else 0.0,
        },
        "cost": {
            "currency": "CNY",
            "pricing": "eval/pricing.json",
            "router_watts": watts,
            "electricity_per_kwh": prices["electricity_per_kwh"],
            "hardware_per_hour": prices["hardware_per_hour"],
            "estimated_cny_per_1000_turns": round(mean_ms / 3600 * hourly_cny, 8),
            "remote_api_cost_cny": 0.0,
            "local_model_token_cost_cny": 0.0,
            "note": "Estimated from measured service-layer latency; excludes browser/HTTP, warmup and real electricity variation.",
        },
        "by_category": by_category,
        "tenant": {
            "probes": tenant["probes"],
            "passed": tenant["passed"],
            "failed": tenant["failed"],
            "isolation_rate": tenant["isolation_rate"],
            "leaked_probes": tenant["leaked_probes"],
            "wrong_expected_top1": tenant["wrong_expected_top1"],
            "by_tenant": tenant["by_tenant"],
            "elapsed_ms": tenant["elapsed_ms"],
            "failures": tenant["failures"],
        },
        "failures": failures,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    printable = {key: value for key, value in summary.items() if key != "failures"}
    print(json.dumps(printable, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
