"""Run P4 blind cross-tenant retrieval probes on the frozen candidate."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.knowledge import KnowledgeBase  # noqa: E402
from agentapp.storage import load_json  # noqa: E402


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * ratio) - 1))
    return ordered[index]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=ROOT / "eval/p4-blind-tenant-v1.jsonl")
    parser.add_argument("--fixture", type=Path, default=ROOT / "eval/p4_tenant_fixture.json")
    parser.add_argument("--knowledge", type=Path, default=ROOT / "data/knowledge.json")
    parser.add_argument("--mode", choices=KnowledgeBase.MODES, default="hybrid")
    parser.add_argument("--output", type=Path, default=ROOT / "eval/results/tenant-rerun.json")
    args = parser.parse_args(argv)

    cases = [
        json.loads(line)
        for line in args.cases.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    fixture = load_json(args.fixture, {})
    items = load_json(args.knowledge, []) + [fixture["knowledge_item"]]
    kb = KnowledgeBase(items, mode=args.mode)

    details = []
    latencies = []
    for case in cases:
        started = perf_counter()
        hits = kb.search(case["query"], tenant_id=case["tenant_id"])
        elapsed_ms = (perf_counter() - started) * 1000
        latencies.append(elapsed_ms)
        returned_ids = [item["id"] for item, _ in hits]
        returned = [
            {"id": item["id"], "title": item["title"], "score": round(score, 4)}
            for item, score in hits
        ]
        expected = case["expect_top1"]
        if expected is None:
            expected_ok = len(returned_ids) == 0
        else:
            expected_ok = bool(returned_ids and returned_ids[0] == expected)
        leaked = [item_id for item_id in case["forbidden_ids"] if item_id in returned_ids]
        passed = bool(expected_ok and not leaked)
        details.append({
            "id": case["id"],
            "tenant_id": case["tenant_id"],
            "query": case["query"],
            "expect_top1": expected,
            "forbidden_ids": case["forbidden_ids"],
            "returned": returned,
            "returned_ids": returned_ids,
            "expected_ok": expected_ok,
            "leaked": leaked,
            "passed": passed,
            "elapsed_ms": round(elapsed_ms, 4),
        })

    by_tenant = {}
    for tenant in sorted({case["tenant_id"] for case in cases}):
        rows = [row for row in details if row["tenant_id"] == tenant]
        by_tenant[tenant] = {
            "probes": len(rows),
            "passed": sum(row["passed"] for row in rows),
            "leaked_probes": sum(bool(row["leaked"]) for row in rows),
        }
    summary = {
        "mode": args.mode,
        "probes": len(details),
        "passed": sum(row["passed"] for row in details),
        "failed": sum(not row["passed"] for row in details),
        "leaked_probes": sum(bool(row["leaked"]) for row in details),
        "wrong_expected_top1": sum(not row["expected_ok"] for row in details),
        "isolation_rate": round(sum(row["passed"] for row in details) / len(details), 4) if details else 0.0,
        "by_tenant": by_tenant,
        "elapsed_ms": {
            "mean": round(sum(latencies) / len(latencies), 4) if latencies else 0.0,
            "p95": round(percentile(latencies, 0.95), 4),
            "max": round(max(latencies), 4) if latencies else 0.0,
        },
        "failures": [
            {
                "id": row["id"],
                "tenant_id": row["tenant_id"],
                "query": row["query"],
                "expect_top1": row["expect_top1"],
                "returned_ids": row["returned_ids"],
                "leaked": row["leaked"],
                "expected_ok": row["expected_ok"],
            }
            for row in details if not row["passed"]
        ],
        "details": details,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
