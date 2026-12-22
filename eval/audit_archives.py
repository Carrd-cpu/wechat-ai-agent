"""Replay *scoring only* on historical P7 and P8 data. Never call an agent or API."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from eval.business_audit import audit_case, metrics


def audit(rows, dataset):
    inputs = {c["id"]: c for c in map(json.loads, (HERE / dataset).read_bytes().splitlines())}
    if set(inputs) != {r["id"] for r in rows} or len(rows) != len(inputs):
        raise ValueError("Mismatched fixture")
    for row in rows:
        spec = inputs[row["id"]]
        if spec["turns"] != [t["expected"] for t in row["turns"]]:
            raise ValueError("Changed labels")
        audit_case(row, spec.get("customer_id", "c1"))
    return {"strict_tasks": sum(r["passed"] for r in rows), "tasks": len(rows), **metrics(rows)}


def report():
    results = {}
    for path in ("p7/v5", "p7/deepseek", "p7/rules", "final-candidate/p7/rules"):
        suites = json.loads((HERE / f"results/{path}.json").read_bytes())["suites"]
        results[path] = audit(suites["fallback"]["cases"], "p7-fallback.jsonl")
    rows = json.loads((HERE / "results/p8/triage.json").read_bytes())["cases"]
    results["p8"] = audit(rows, "p8-blind-v1.jsonl")
    return results


if __name__ == "__main__":
    print(json.dumps(report(), indent=2))
