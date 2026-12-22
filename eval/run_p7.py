"""Compare fallback routers on fixed, synthetic conversations. Responses always stay offline."""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.api_router import ApiRouter
from eval.benchmark_report import request_cost, validate_pricing
from eval.run_business_eval import run_case, summarize
from eval.run_eval import make_router

# Never send user-selected files, the sealed P8 set, or arbitrary customer logs to an API.
SUITES = {
    "regression": ("p4-blind-set-v1.jsonl", "96426e3eb4d55ce73f5f7eac3f9426ddc9fe551da59876d8f7f39534b324c13a"),
    "fallback": ("p7-fallback.jsonl", "fb84842bf73d7c689b7af23e4f6245b8ca55f0468527c4b77a1577f2bff8e223"),
}


def load_suite(filename, digest):
    raw = (ROOT / "eval" / filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"Synthetic fixture changed: {filename}")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


class Meter:
    """Record counters and timing only. Never serialize backend state, prompts or raw responses."""
    def __init__(self, backend):
        self.backend = backend
        self.calls = []

    def route(self, text, context=None):
        start = perf_counter()
        error = None
        skill = None
        try:
            result = self.backend.route(text, context)
            error = result.error.split(":")[0] or None
            skill = result.skill
            return result
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            self.calls.append({"ms": (perf_counter() - start) * 1000, "skill": skill, "error": error,
                               "usage": getattr(self.backend, "usage", None)})


def measure_suite(router, cases, name, prices):
    remote = name == "deepseek"
    results = []
    calls = []
    for case in cases:
        if router.model is not None:
            router.model.calls.clear()
        row = run_case(case, router)
        records = iter(router.model.calls if router.model is not None else [])
        for turn in row["turns"]:
            count = turn["local_model_calls"]
            turn["fallback_calls"] = [next(records) for _ in range(count)]
            if remote:
                turn["local_model_calls"] = turn["local_model_errors"] = 0
            calls.extend(turn["fallback_calls"])
        if next(records, None) is not None:
            raise RuntimeError("Unmatched model call")
        results.append(row)
        if any(c["error"] in {"http_401", "http_402", "http_403"} for c in calls):
            raise RuntimeError("API access rejected, check account credentials or balance")
    summary = summarize(results, "triage_v5" if name == "v5" else "triage")
    charges = [request_cost("deepseek", c, prices) for c in calls] if remote else []
    api = None if None in charges else sum(charges) * 1000 / summary["turns"]
    local = summary["estimated_cny_per_1000_turns"]
    summary.update({
        "fallback_model_calls": len(calls),
        "fallback_model_errors": sum(bool(c["error"]) for c in calls),
        "mean_model_ms": sum(c["ms"] for c in calls) / len(calls) if calls else None,
        "local_cny_per_1000_turns": local,
        "api_cny_per_1000_turns": api,
        "estimated_cny_per_1000_turns": local + api if api is not None else None,
    })
    return {"summary": summary, "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True, choices=("rules", "v5", "deepseek"))
    parser.add_argument("--model-dir", default=str(ROOT.parent / "models/Qwen3-1.7B-base"))
    parser.add_argument("--adapter-dir", default=str(ROOT / "training/outputs/LoRA-adapter-v5"))
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    suites = {name: load_suite(*pair) for name, pair in SUITES.items()}
    prices = json.loads((ROOT / "eval/pricing.json").read_bytes())
    validate_pricing(prices, ["triage", "triage_v5", "deepseek"])
    router = make_router("triage_v5" if args.backend == "v5" else "triage", args.model_dir, args.adapter_dir)
    if args.backend == "deepseek":
        key = os.environ.get("DEEPSEEK_API_KEY") or getpass.getpass("DeepSeek API key (hidden): ")
        if not key.strip():
            raise SystemExit("Missing DeepSeek API key")
        router.model = ApiRouter("deepseek", prices["deepseek"]["model"], key.strip())
    elif args.backend == "v5":
        if router.model.route("请问怎么收费？").error:
            raise SystemExit("Local warmup failed")
    if router.model is not None:
        router.model = Meter(router.model)
    payload = {"backend": args.backend, "retrieval": "hybrid", "reply": "offline",
               "price_basis": prices["local"], "suites": {}}
    if args.backend == "deepseek":
        payload["api_price_basis"] = prices["deepseek"]
    with patch.dict(os.environ, AICS_KB_RETRIEVAL="hybrid"):
        for suite, cases in suites.items():
            report = measure_suite(router, cases, args.backend, prices)
            payload["suites"][suite] = report
            print(suite, json.dumps(report["summary"]), flush=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    target = args.out_dir / f"{args.backend}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(any(s["summary"]["fallback_model_errors"] or s["summary"]["unhandled_errors"]
                   for s in payload["suites"].values()))


if __name__ == "__main__":
    sys.exit(main())
