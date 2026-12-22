"""Compare rule triage with local semantic fallback. Never read sealed P13 scenarios."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from eval.measure import predict, load_cases
from eval.p4_summary import recent_rank
from eval.run_business_eval import run_case, summarize
from eval.run_eval import make_router


def compare(kind, out):
    router = make_router(kind, "")
    stats = {}
    if router.model:
        start = perf_counter()
        router.model.route("企业客服")
        stats["warmup_ms"] = (perf_counter() - start) * 1000
    for name in ("test-set-v3", "oos-set-v1"):
        cases, sha = load_cases(HERE / f"{name}.jsonl")
        rows = [predict(router, case) for case in cases]
        stats[name] = {
            "sha256": sha, "correct": sum(r["skill_ok"] for r in rows), "total": len(rows),
            "p95_ms": round(recent_rank([r["latency_ms"] for r in rows], .95), 3),
            "semantic_choices": sum(r["source"] == "semantic" for r in rows),
            "errors": sum(bool(r["error"]) for r in rows),
        }
        (out / f"{kind}-{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
    for name in ("business_cases", "business_p2_cases", "p4-blind-set-v1", "p8-blind-v1", "p7-fallback"):
        rows = [run_case(case, router) for case in map(json.loads, (HERE / f"{name}.jsonl").read_bytes().splitlines())]
        stats[name] = summarize(rows, kind)
        stats[name]["failed"] = [row["id"] for row in rows if not row["passed"]]
        print(kind, name, stats[name]["tasks_passed"], stats[name]["audit"], flush=True)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with patch.dict(os.environ, AICS_KB_RETRIEVAL="hybrid", LLM_API_KEY="", DEEPSEEK_API_KEY=""):
        result = {kind: compare(kind, args.output) for kind in ("triage", "triage_semantic")}
    (args.output / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    for kind, data in result.items():
        print(kind, data["test-set-v3"], data["oos-set-v1"])


if __name__ == "__main__":
    main()
