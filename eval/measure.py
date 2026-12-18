"""Run a single routing backend serially. Each local model gets its own process."""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from agentapp.local_router import ROUTABLE_SKILLS


def load_cases(path: Path):
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    manifest = path.with_suffix(".manifest.json")
    if manifest.exists() and json.loads(manifest.read_bytes())["sha256"] != digest:
        raise ValueError(f"Frozen dataset SHA256 mismatch: {path}")
    cases = [json.loads(line) for line in data.splitlines() if line.strip()]
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError(f"Empty dataset or repeated IDs: {path}")
    for c in cases:
        if not isinstance(c.get("input"), str) or c["expected_skill"] not in (*ROUTABLE_SKILLS, None):
            raise ValueError(f"Invalid case {c['id']} in {path}")
    return cases, digest


def predict(router, case):
    context = {"last_order_no": case.get("last_order_no") or ""}
    start = time.perf_counter_ns()
    decision = router.route(case["input"], context)
    ms = (time.perf_counter_ns() - start) / 1e6
    expected = case["expected_skill"]
    order = case.get("expected_order_no")
    clarify = case.get("expected_need_clarify")
    # The app parser tolerates missing fields for backwards compatibility.
    # Here an empty object must not earn credit for an out-of-scope request.
    if not decision.error and decision.raw:
        obj = re.search(r"\{.*\}", decision.raw, re.DOTALL)
        if not obj or "skill" not in json.loads(obj.group()):
            decision.error = "parse_error:missing_skill"
    valid = not decision.error
    return {
        "id": case["id"], "category": case.get("category"), "input": case["input"],
        "last_order_no": case.get("last_order_no"), "source": decision.source,
        "expected_skill": expected, "predicted_skill": decision.skill,
        "skill_ok": valid and decision.skill == expected,
        "expected_order_no": order, "predicted_order_no": decision.order_no,
        "order_ok": (valid and order == decision.order_no) if order else None,
        "expected_need_clarify": clarify, "need_clarify": decision.need_clarify,
        "need_clarify_ok": (valid and clarify == decision.need_clarify) if isinstance(clarify, bool) else None,
        "note": decision.note, "error": decision.error, "latency_ms": ms, "usage": getattr(router, "usage", None),
    }


def measure(router, datasets, output: Path, name: str, warmup: int):
    timings = []
    for i in range(warmup):
        # 价格问题会被分诊规则直接接住。预热时单独调用 v5，避免首次加载计入正式延迟。
        warmup_router = router.model if name == "triage_v5" else router
        row = predict(warmup_router, {"id": "warmup", "input": "请问产品怎么收费？", "expected_skill": "product-consult"})
        if row["error"] and not row["error"].startswith("parse_error"):
            raise RuntimeError(f"{name} warmup failed: {row['error']}")
        timings.append(row["latency_ms"])
        print(f"{name} warmup {i+1}: {row['latency_ms']:.2f}ms", flush=True)
    if timings:
        (output / f"{name}.warmup.json").write_text(json.dumps(timings) + "\n", encoding="utf-8")
    for path, cases in datasets:
        target = output / f"{name}.{path.stem}.predictions.jsonl"
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            for i, case in enumerate(cases, 1):
                row = predict(router, case)
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                if row["error"] in {"http_401", "http_402", "http_403"}:
                    raise RuntimeError(f"{name} rejected the request: {row['error']}")
                if i % 20 == 0 or i == len(cases):
                    print(f"{name} {path.stem} {i}/{len(cases)}", flush=True)


def measure_local(name, model_dir, adapter_dir, datasets, output, warmup):
    from eval.run_eval import make_router
    kind = name if name in ("rules", "triage", "triage_v5") else "local_llm"
    router = make_router(kind, model_dir, adapter_dir if name in ("v5", "triage_v5") else None)
    measure(router, datasets, output, name, warmup)
