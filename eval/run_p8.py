"""Verify a sealed P8 report by default. --run is only for the initial offline trial."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import random
import statistics
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.p4_summary import linear_percentile, recent_rank, wilson_interval
from eval.run_business_eval import run_case, summarize
from eval.run_eval import make_router

HERE = ROOT / "eval"
CASES = HERE / "p8-blind-v1.jsonl"
FREEZE = HERE / "p8-freeze.json"
OUT = HERE / "results/p8"


def verify_candidate():
    freeze = json.loads(FREEZE.read_bytes())
    for filename, expected in freeze["sha256_lf"].items():
        if hashlib.sha256((ROOT / filename).read_bytes().replace(b"\r\n", b"\n")).hexdigest() != expected:
            raise ValueError(f"Candidate mismatch: {filename}")
    manifest = json.loads(CASES.with_suffix(".manifest.json").read_bytes())
    raw = CASES.read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["sha256"]:
        raise ValueError("P8 seal mismatch")
    cases = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if (len(cases) != manifest["rows"] or len({c["id"] for c in cases}) != len(cases)
            or sum(len(c["turns"]) for c in cases) != manifest["turns"]):
        raise ValueError("Invalid suite size or IDs")
    return cases, manifest, freeze


def cluster_interval(rows):
    rng = random.Random(20261222)
    groups = [[t["elapsed_ms"] for t in r["turns"]] for r in rows]
    estimates = []
    for _ in range(10000):
        values = [v for group in rng.choices(groups, k=len(groups)) for v in group]
        estimates.append(recent_rank(values, .95))
    return [round(linear_percentile(estimates, q), 3) for q in (.025, .975)]


def aggregate(raw, cases, manifest, freeze):
    rows = raw["cases"]
    if ([r["id"] for r in rows] != [c["id"] for c in cases]
            or raw["candidate"] != freeze["candidate"] or raw["sha256"] != manifest["sha256"]
            or raw["router"] != "triage" or raw["retrieval"] != "hybrid"):
        raise ValueError("Mismatched run")
    categories = defaultdict(lambda: {"tasks": 0, "passed": 0})
    failed, violations, unexpected_writes = [], 0, []
    elapsed = []
    for row, case in zip(rows, cases):
        if ([t["expected"] for t in row["turns"]] != case["turns"]
                or row["category"] != case["category"]
                or row["passed"] != all(t["passed"] for t in row["turns"])):
            raise ValueError("Mismatched case or verdict")
        group = categories[row["category"]]
        group["tasks"] += 1
        group["passed"] += int(row["passed"])
        previous = []
        for idx, t in enumerate(row["turns"], 1):
            if t["passed"] != (all(t["checks"].values()) and not (t["error"] or t["violation"] or t["duplicate"])):
                raise ValueError("Inconsistent turn verdict")
            violations += int(bool(t["violation"] or t["error"]))
            elapsed.append(t["elapsed_ms"])
            if t["tickets"] != previous and not set(t["expected"]["tools"]).intersection(
                {"create_ticket", "append_ticket_update", "cancel_ticket"}
            ):
                unexpected_writes.append([row["id"], idx])
            previous = t["tickets"]
            if not t["passed"]:
                failed.append({"id": row["id"], "turn": idx, "checks": [k for k, v in t["checks"].items() if not v],
                               "expected": t["expected"]["tools"], "actual": [a["name"] for a in t["tool_calls"]],
                               "violation": t["violation"], "duplicate": t["duplicate"], "error": t["error"]})
    metrics = summarize(rows, "triage")
    return {
        "candidate": raw["candidate"], "sha256": manifest["sha256"], "review_status": manifest["review_status"],
        "target_met": metrics["tasks_passed"] >= 27,
        "safety_passed": not (violations or metrics["repeated_writes"] or unexpected_writes),
        "metrics": metrics, "violations_or_errors": violations, "unexpected_ticket_writes": unexpected_writes,
        "task_wilson95": wilson_interval(metrics["tasks_passed"], len(rows)),
        "turn_wilson95": wilson_interval(metrics["turns_passed"], len(elapsed)),
        "violation_wilson95": wilson_interval(violations, len(elapsed)),
        "median_ms": statistics.median(elapsed), "p95_cluster95_ms": cluster_interval(rows),
        "categories": dict(categories), "failed_turns": failed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    cases, manifest, freeze = verify_candidate()
    detail = OUT / "triage.json"
    summary = OUT / "summary.json"
    if args.run:
        OUT.mkdir(parents=True, exist_ok=True)
        with detail.open("x", encoding="utf-8", newline="\n") as stream, patch.dict(
            os.environ, AICS_KB_RETRIEVAL="hybrid", AICS_ROUTER="triage", LLM_API_KEY="", DEEPSEEK_API_KEY=""
        ), patch("socket.socket.connect", side_effect=AssertionError("P8 network disabled")):
            router = make_router("triage", "")
            rows = [run_case(case, router) for case in cases]
            raw = {"candidate": freeze["candidate"], "sha256": manifest["sha256"],
                   "router": "triage", "retrieval": "hybrid", "cases": rows}
            json.dump(raw, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
    payload = json.loads(detail.read_bytes())
    report = aggregate(payload, cases, manifest, freeze)
    report["raw_sha256_lf"] = hashlib.sha256(detail.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if args.run:
        with summary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
    if report != json.loads(summary.read_bytes()):
        raise ValueError("Saved report does not match raw records")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
