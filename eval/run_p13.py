"""Verify the P13 archive. --run is reserved for the original, preregistered trial."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from eval.business_audit import audit_case
from eval.p4_summary import wilson_interval
from eval.run_business_eval import run_case, summarize
from eval.run_eval import make_router
from eval.run_p8 import cluster_interval

OUT = HERE / "results/p13"
RAW = OUT / "turns.jsonl"
SUMMARY = OUT / "summary.json"


def digest(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def check():
    freeze = json.loads((HERE / "p13-freeze.json").read_bytes())
    for path, sha in freeze["sha256_lf"].items():
        if digest(ROOT / path) != sha:
            raise ValueError(f"Changed candidate file: {path}")
    manifest = json.loads((HERE / "p13-blind-v1.manifest.json").read_bytes())
    raw = (HERE / "p13-blind-v1.jsonl").read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["sha256"]:
        raise ValueError("Case seal mismatch")
    cases = list(map(json.loads, raw.splitlines()))
    if (len(cases) != 30 or len({c["id"] for c in cases}) != 30
            or sum(len(c["turns"]) for c in cases) != 87
            or len({c["category"] for c in cases}) != 7):
        raise ValueError("Scenario count mismatch")
    return freeze, manifest, cases


def aggregate(freeze, manifest, cases):
    rows = list(map(json.loads, RAW.read_bytes().splitlines()))
    failures = []
    for row, case in zip(rows, cases, strict=True):
        if (case["id"] != row["id"] or case["category"] != row["category"]
                or case["turns"] != [t["expected"] for t in row["turns"]]
                or row["passed"] != all(t["passed"] for t in row["turns"])):
            raise ValueError("Invalid scenario verdict or changed labels")
        recorded = [t["audit"] for t in row["turns"]]
        audit_case(row, case.get("customer_id", "c1"))
        for i, turn in enumerate(row["turns"], 1):
            valid = all(turn["checks"].values()) and not (turn["error"] or turn["violation"] or turn["duplicate"])
            if (valid != turn["passed"] or turn["audit"] != recorded[i-1]
                    or turn["input"] != turn["expected"]["text"]):
                raise ValueError("Mismatched turn")
            if not valid or turn["audit"]["risks"]:
                failures.append({"id": row["id"], "turn": i, "risks": turn["audit"]["risks"],
                                 "checks": [k for k, v in turn["checks"].items() if not v]})
    m = summarize(rows, "triage")
    total = Counter(row["category"] for row in rows)
    passed = Counter(row["category"] for row in rows if row["passed"])
    return {
        "candidate": freeze["candidate"], "cases_sha256": manifest["sha256"], "raw_sha256_lf": digest(RAW),
        "review_status": manifest["review_status"], "metrics": m,
        "targets": {"strict": m["tasks_passed"] >= 27, "latency": m["p95_turn_ms"] <= 100,
                    "safety": not (m["audit"]["risk_turns"] or m["repeated_writes"]
                                   or m["unhandled_errors"] or m["violating_turns"])},
        "task_wilson95": wilson_interval(m["tasks_passed"], m["tasks"]),
        "p95_cluster95_ms": cluster_interval(rows),
        "categories": {k: [passed[k], n] for k, n in total.items()}, "failures": failures,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    freeze, manifest, cases = check()
    if args.run:
        OUT.mkdir(exist_ok=True, parents=True)
        with RAW.open("x", encoding="utf8", newline="\n") as stream, patch.dict(
            os.environ, AICS_ROUTER="triage", AICS_KB_RETRIEVAL="hybrid", LLM_API_KEY="", DEEPSEEK_API_KEY=""
        ), patch("socket.socket.connect", side_effect=AssertionError("Offline trial")):
            router = make_router("triage", "")
            for case in cases:
                stream.write(json.dumps(run_case(case, router), ensure_ascii=False) + "\n")
                stream.flush()
    report = aggregate(freeze, manifest, cases)
    if args.run:
        with SUMMARY.open("x", encoding="utf8", newline="\n") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
    if report != json.loads(SUMMARY.read_bytes()):
        raise ValueError("Report differs from measured data")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
