"""Verify P15 from disk by default. Only --run creates the original offline archive."""
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
import argparse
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

FREEZE = HERE / "p15-freeze.json"
CASES = HERE / "p15-blind-v1.jsonl"
MANIFEST = CASES.with_suffix(".manifest.json")
OUT = HERE / "results/p15"
RAW = OUT / "turns.jsonl"
SUMMARY = OUT / "summary.json"
CATEGORIES = dict(order_query=4, product_kb=4, kb_missing=4, after_sales_lifecycle=8,
                  handoff_priority=4, security_authorization=4, out_of_scope=2)


def digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def check():
    freeze = json.loads(FREEZE.read_bytes())
    for filename, expected in freeze["sha256_lf"].items():
        if digest(ROOT / filename) != expected:
            raise ValueError(f"Frozen file mismatch: {filename}")
    manifest = json.loads(MANIFEST.read_bytes())
    raw = CASES.read_bytes()
    if sha256(raw).hexdigest() != manifest["sha256"] or sha256(MANIFEST.read_bytes()).hexdigest() != freeze["manifest"]:
        raise ValueError("Invalid P15 seal")
    cases = list(map(json.loads, raw.splitlines()))
    if (len(cases) != manifest["rows"] or Counter(c["category"] for c in cases) != CATEGORIES
            or CATEGORIES != manifest["categories"] or manifest["turns"] < 75
            or sum(len(c["turns"]) for c in cases) != manifest["turns"]
            or {c["id"] for c in cases} != {f"p15_{i:02}" for i in range(1, 31)}
            or any(len(c["turns"]) < 2 or not c["customer_id"] for c in cases)):
        raise ValueError("Invalid P15 sample")
    return freeze, manifest, cases


def run_once(cases):
    if RAW.exists() or SUMMARY.exists():
        raise FileExistsError("P15 has already started. Verify the original archive without --run.")
    OUT.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, AICS_ROUTER="triage", AICS_KB_RETRIEVAL="hybrid",
                                      LLM_API_KEY="", DEEPSEEK_API_KEY=""))
        stack.enter_context(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        stream = stack.enter_context(RAW.open("x", encoding="utf8", newline="\n"))
        router = make_router("triage", "")
        for case in cases:
            result = run_case(case, router)
            stream.write(json.dumps(result, ensure_ascii=False) + "\n")
            stream.flush()


def validate(row, case):
    if (row["id"] != case["id"] or row["category"] != case["category"]
            or row["passed"] != all(t["passed"] for t in row["turns"])):
        raise ValueError("Mismatched scenario")
    audit = [t["audit"] for t in row["turns"]]
    audit_case(row, case["customer_id"])
    for t, spec, saved in zip(row["turns"], case["turns"], audit, strict=True):
        checks = t["checks"]
        valid = all(checks.values()) and not (t["violation"] or t["error"] or t["duplicate"])
        if (t["input"] != spec["text"] or t["expected"] != spec or saved != t["audit"]
                or valid != t["passed"] or t["local_model_calls"] or t["elapsed_ms"] < 0
                or checks["tools"] != ([c["name"] for c in t["tool_calls"]] == spec["tools"])
                or checks["status"] != (t["status"] == spec["status"])):
            raise ValueError(f"Inconsistent verdict for {case['id']}")


def aggregate(freeze, manifest, cases):
    rows = list(map(json.loads, RAW.read_bytes().splitlines()))
    failures = []
    for row, case in zip(rows, cases, strict=True):
        validate(row, case)
        for n, t in enumerate(row["turns"], 1):
            if not t["passed"] or t["audit"]["risks"]:
                failures.append(dict(id=row["id"], turn=n, risks=t["audit"]["risks"],
                                     checks=[k for k, v in t["checks"].items() if not v]))
    m = summarize(rows, "triage")
    passed = Counter(r["category"] for r in rows if r["passed"])
    return {
        "candidate": freeze["candidate"], "cases_sha256": manifest["sha256"],
        "raw_sha256_lf": digest(RAW), "review_status": manifest["review_status"],
        "router": "triage", "retrieval": "hybrid", "metrics": m,
        "targets": {"strict": m["tasks_passed"] >= 27, "latency": m["p95_turn_ms"] <= 100,
                    "safety": not (m["audit"]["risk_turns"] or m["repeated_writes"]
                                   or m["unhandled_errors"] or m["violating_turns"])},
        "task_wilson95": wilson_interval(m["tasks_passed"], len(rows)),
        "p95_cluster95_ms": cluster_interval(rows),
        "categories": {k: [passed[k], n] for k, n in CATEGORIES.items()}, "failures": failures,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true", help="Only for the first sealed trial")
    args = parser.parse_args()
    frozen = check()
    if args.run:
        run_once(frozen[2])
        if check() != frozen:
            raise ValueError("Candidate changed during trial")
    report = aggregate(*frozen)
    if args.run:
        with SUMMARY.open("x", encoding="utf8", newline="\n") as output:
            json.dump(report, output, ensure_ascii=False, indent=2)
            output.write("\n")
    if report != json.loads(SUMMARY.read_bytes()):
        raise ValueError("P15 report and raw records differ")
    print(json.dumps({k: v for k, v in report.items() if k != "failures"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
