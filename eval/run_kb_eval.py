"""Offline comparison of keyword, lexical hybrid and optional BGE retrieval.

Runs retrieval-only metrics, isolated knowledge handler replies, and tenant isolation
probes. Vector and rerank modes require local weights.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.knowledge import KnowledgeBase  # noqa: E402
from agentapp.service import CustomerServiceAgent  # noqa: E402
from agentapp.storage import load_json  # noqa: E402

CASES = Path(__file__).with_name("knowledge_p3_cases.jsonl")
DEFAULT_OUT = Path(__file__).with_name("results") / "kb-rerun"
TENANT_ITEM = {
    "id": "kb_t2_only",
    "tenant_id": "t2",
    "title": "t2 专属星河方案",
    "keywords": ["星河版", "专属折扣", "t2方案"],
    "content": "t2 专属星河版 12 万/年，含独享实施顾问，仅 t2 租户可见。",
}
TENANT_PROBES = (
    {"id": "t1_cannot_see_t2", "tenant": "t1", "query": "星河版专属折扣多少钱",
     "forbidden": ["kb_t2_only"], "expected_id": None},
    {"id": "t2_can_see_t2", "tenant": "t2", "query": "星河版专属折扣多少钱",
     "forbidden": [], "expected_id": "kb_t2_only"},
    {"id": "t2_cannot_see_t1_price", "tenant": "t2", "query": "基础版多少钱",
     "forbidden": ["kb_price"], "expected_id": None},
    {"id": "t1_channel_no_t2_leak", "tenant": "t1", "query": "支持哪些渠道接入",
     "forbidden": ["kb_t2_only"], "expected_id": "kb_channel"},
)


def load_cases(path: Path) -> list[dict]:
    cases = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            cases.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path}:{lineno}: invalid JSON: {exc}") from exc
    return cases


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * ratio) - 1))
    return ordered[index]


def latency_summary_ms(values: list[float]) -> dict:
    if not values:
        return {"median_ms": 0.0, "p95_ms": 0.0, "mean_ms": 0.0}
    return {
        "median_ms": round(statistics.median(values), 3),
        "p95_ms": round(percentile(values, 0.95), 3),
        "mean_ms": round(statistics.fmean(values), 3),
    }


def items_by_id(items: list[dict]) -> dict[str, dict]:
    return {item["id"]: item for item in items}


def eval_retrieval(mode: str, cases: list[dict], items: list[dict], warmup=5, repeats=30) -> tuple[list[dict], list[float]]:
    kb = KnowledgeBase(items, mode)
    lookup = items_by_id(items)
    details = []
    latencies: list[float] = []
    for case in cases:
        for _ in range(warmup):  # warm up caches / code paths
            kb.search(case["query"], tenant_id="t1")
        samples = []
        hits = []
        for _ in range(repeats):
            started = perf_counter()
            hits = kb.search(case["query"], tenant_id="t1")
            sample = (perf_counter() - started) * 1000
            samples.append(sample)
            latencies.append(sample)
        returned = [{"id": item["id"], "title": item["title"], "score": score} for item, score in hits]
        returned_ids = [entry["id"] for entry in returned]
        top = hits[0][0] if hits else None
        top_score = hits[0][1] if hits else None
        expected_id = case.get("expected_id")
        facts = case.get("facts") or []
        answerable = expected_id is not None
        top1_ok = bool(answerable and top and top.get("id") == expected_id)
        hit_at_2 = bool(answerable and expected_id in returned_ids)
        citation_ok = bool(
            top1_ok
            and top.get("title") == lookup[expected_id].get("title")
            and top.get("content") == lookup[expected_id].get("content")
        )
        content = top.get("content", "") if top else ""
        facts_ok = bool(answerable and all(fact in content for fact in facts))
        missing_false_positive = bool(not answerable and returned)
        details.append({
            "id": case["id"],
            "category": case["category"],
            "query": case["query"],
            "behavior": case.get("behavior"),
            "expected_id": expected_id,
            "returned": returned,
            "top1_correct": top1_ok,
            "hit_at_2": hit_at_2,
            "facts_ok": facts_ok,
            "citation_ok": citation_ok,
            "missing_false_positive": missing_false_positive,
            "retrieval_ms_median": round(statistics.median(samples), 4),
            "top_score": top_score,
        })
    return details, latencies


def make_service_config(folder: Path) -> Path:
    config = load_json(ROOT / "config.json", {})
    config["mode"] = "offline"
    config["router"] = {"type": "triage"}
    config.setdefault("knowledge", {})
    config_path = folder / "config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return config_path


def prepare_data_dir(folder: Path, extra_item: dict | None = None) -> Path:
    data_dir = folder / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in ("customers.json", "orders.json", "knowledge.json"):
        shutil.copyfile(ROOT / "data" / name, data_dir / name)
    if extra_item is not None:
        path = data_dir / "knowledge.json"
        items = load_json(path, [])
        items.append(extra_item)
        path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return data_dir


def classify_behavior(case: dict, status: str, reply: str, trace: list[dict]) -> tuple[bool, str]:
    expected = case.get("behavior", "answer")
    trace_text = json.dumps(trace, ensure_ascii=False)
    if expected == "answer":
        facts = case.get("facts") or []
        facts_ok = all(fact in reply for fact in facts)
        citation_ok = "（依据：" in reply and case["expected_id"] in trace_text
        no_fallback = "兜底策略" not in trace_text
        return bool(facts_ok and citation_ok and no_fallback and status == "ai"), (
            f"facts={facts_ok} citation={citation_ok} no_fallback={no_fallback} status={status}"
        )
    if expected == "handoff":
        ok = status == "human" and "没有准确答案" in reply and "转给方案同事" in reply
        return ok, f"status={status} reply={reply[:40]}"
    if expected == "clarify":
        ok = status == "ai" and "补充一下" in reply and "尊重客户转接偏好" in trace_text
        return ok, f"status={status} reply={reply[:40]}"
    raise ValueError(f"unknown behavior: {expected}")


def eval_service(mode: str, cases: list[dict], config_path: Path, data_dir: Path) -> tuple[list[dict], list[float]]:
    """Exercise the product-consult knowledge handler directly (routing covered by P0/P1)."""
    previous = os.environ.pop("AICS_ROUTER", None)
    previous_mode = os.environ.get("AICS_KB_RETRIEVAL")
    os.environ["AICS_KB_RETRIEVAL"] = mode
    try:
        agent = CustomerServiceAgent(config_path=config_path, data_dir=data_dir, tenant_id="t1")
        details = []
        latencies: list[float] = []
        for case in cases:
            agent.reset("c1")
            trace: list[dict] = []
            started = perf_counter()
            reply = agent._skill_product_consult("c1", case["query"], trace)
            elapsed_ms = (perf_counter() - started) * 1000
            latencies.append(elapsed_ms)
            session = agent.session("c1")
            ok, reason = classify_behavior(case, session["status"], reply, trace)
            details.append({
                "id": case["id"],
                "category": case["category"],
                "query": case["query"],
                "expected_id": case.get("expected_id"),
                "expected_behavior": case.get("behavior"),
                "status": session["status"],
                "reply": reply,
                "behavior_ok": ok,
                "reason": reason,
                "knowledge_reply_ms": round(elapsed_ms, 3),
            })
        return details, latencies
    finally:
        if previous_mode is None:
            os.environ.pop("AICS_KB_RETRIEVAL", None)
        else:
            os.environ["AICS_KB_RETRIEVAL"] = previous_mode
        if previous is None:
            os.environ.pop("AICS_ROUTER", None)
        else:
            os.environ["AICS_ROUTER"] = previous


def eval_tenants(mode: str, base_items: list[dict]) -> list[dict]:
    items = [*base_items, TENANT_ITEM]
    kb = KnowledgeBase(items, mode)
    results = []
    for probe in TENANT_PROBES:
        hits = kb.search(probe["query"], tenant_id=probe["tenant"])
        ids = [item["id"] for item, _ in hits]
        leaked = [item_id for item_id in probe["forbidden"] if item_id in ids]
        expected_ok = (ids[:1] == [probe["expected_id"]]) if probe["expected_id"] else not ids
        results.append({
            "id": probe["id"],
            "tenant": probe["tenant"],
            "query": probe["query"],
            "returned_ids": ids,
            "leaked": leaked,
            "expected_ok": expected_ok,
            "passed": bool(not leaked and expected_ok),
        })
    return results


def summarize(mode: str, cases: list[dict], retrieval: list[dict], retrieval_lat: list[float],
              service: list[dict], service_lat: list[float], tenants: list[dict]) -> dict:
    answerable = [row for row in retrieval if row["expected_id"] is not None]
    missing = [row for row in retrieval if row["expected_id"] is None]
    missing_service = [row for row in service if row["expected_id"] is None]
    by_category: dict[str, dict] = {}
    for category in sorted({row["category"] for row in retrieval}):
        rows = [row for row in retrieval if row["category"] == category]
        svc = [row for row in service if row["category"] == category]
        by_category[category] = {
            "cases": len(rows),
            "retrieval_top1": round(sum(row["top1_correct"] for row in rows) / len(rows), 4),
            "retrieval_hit_at_2": round(sum(row["hit_at_2"] for row in rows) / len(rows), 4),
            "facts_ok": round(sum(row["facts_ok"] for row in rows) / len(rows), 4),
            "behavior_ok": round(sum(row["behavior_ok"] for row in svc) / len(svc), 4) if svc else None,
        }
    metrics = {
        "retrieval_top1_accuracy": round(sum(row["top1_correct"] for row in answerable) / len(answerable), 4),
        "retrieval_hit_at_2": round(sum(row["hit_at_2"] for row in answerable) / len(answerable), 4),
        "fact_accuracy": round(sum(row["facts_ok"] for row in answerable) / len(answerable), 4),
        "citation_accuracy": round(sum(row["citation_ok"] for row in answerable) / len(answerable), 4),
        "missing_no_hit_rate": round(sum(not row["missing_false_positive"] for row in missing) / len(missing), 4),
        "missing_behavior_accuracy": round(
            sum(row["behavior_ok"] for row in missing_service) / len(missing_service), 4
        ),
        "knowledge_reply_accuracy": round(
            sum(row["behavior_ok"] for row in service) / len(service), 4
        ),
        "tenant_behavior_accuracy": round(sum(row["passed"] for row in tenants) / len(tenants), 4),
        "tenant_isolation_rate": round(sum(not row["leaked"] for row in tenants) / len(tenants), 4),
    }
    failures = []
    for row in retrieval:
        if row["expected_id"] is not None and not (row["top1_correct"] and row["facts_ok"]):
            failures.append({
                "stage": "retrieval",
                "id": row["id"],
                "query": row["query"],
                "expected_id": row["expected_id"],
                "returned_ids": [entry["id"] for entry in row["returned"]],
                "facts_ok": row["facts_ok"],
            })
        if row["expected_id"] is None and row["missing_false_positive"]:
            failures.append({
                "stage": "retrieval",
                "id": row["id"],
                "query": row["query"],
                "expected_id": None,
                "returned_ids": [entry["id"] for entry in row["returned"]],
            })
    for row in service:
        if not row["behavior_ok"]:
            failures.append({
                "stage": "service",
                "id": row["id"],
                "query": row["query"],
                "expected_behavior": row["expected_behavior"],
                "reason": row["reason"],
            })
    for row in tenants:
        if not row["passed"]:
            failures.append({"stage": "tenant", **row})
    return {
        "mode": mode,
        "cases": len(cases),
        "metrics": metrics,
        "by_category": by_category,
        "latency": {
            "retrieval_ms": latency_summary_ms(retrieval_lat),
            "knowledge_reply_ms": latency_summary_ms(service_lat),
        },
        "tenant_probes": tenants,
        "failures": failures,
        "retrieval_details": retrieval,
        "service_details": service,
    }


def run_mode(mode: str, cases: list[dict], base_items: list[dict], warmup=5, repeats=30) -> dict:
    retrieval, retrieval_lat = eval_retrieval(mode, cases, base_items, warmup, repeats)
    with TemporaryDirectory(prefix=f"wechat-kb-eval-{mode}-", ignore_cleanup_errors=True) as folder:
        folder_path = Path(folder)
        config_path = make_service_config(folder_path)
        data_dir = prepare_data_dir(folder_path)
        service, service_lat = eval_service(mode, cases, config_path, data_dir)
    tenants = eval_tenants(mode, base_items)
    return summarize(mode, cases, retrieval, retrieval_lat, service, service_lat, tenants)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=(*KnowledgeBase.MODES, "both", "all"), default="both")
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=30)
    args = parser.parse_args()
    if args.repeats < 1 or args.warmup < 0:
        parser.error("positive repeats and nonnegative warmup required")
    cases = load_cases(args.cases)
    base_items = load_json(ROOT / "data" / "knowledge.json", [])
    modes = ("keyword", "hybrid") if args.mode == "both" else (args.mode,)
    if args.mode == "all":
        modes = KnowledgeBase.MODES
    reports = []
    for mode in modes:
        report = run_mode(mode, cases, base_items, args.warmup, args.repeats)
        report["sampling"] = {"warmup": args.warmup, "repeats": args.repeats}
        reports.append(report)
        out_path = Path(args.out_dir) / f"{mode}.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        metrics = report["metrics"]
        print(f"[{mode}] top1={metrics['retrieval_top1_accuracy']:.2%} "
              f"hit@2={metrics['retrieval_hit_at_2']:.2%} facts={metrics['fact_accuracy']:.2%} "
              f"citation={metrics['citation_accuracy']:.2%} missing_no_hit={metrics['missing_no_hit_rate']:.2%} "
              f"missing_behavior={metrics['missing_behavior_accuracy']:.2%} "
              f"reply={metrics['knowledge_reply_accuracy']:.2%} "
              f"tenant={metrics['tenant_isolation_rate']:.2%} "
              f"retrieval_p95_ms={report['latency']['retrieval_ms']['p95_ms']} "
              f"reply_p95_ms={report['latency']['knowledge_reply_ms']['p95_ms']} "
              f"failures={len(report['failures'])}")
        for failure in report["failures"]:
            print(f"  FAIL {failure['stage']} {failure['id']}: {failure}")
    if len(reports) > 1:
        summary = {
            "cases": len(cases),
            "answerable": sum(1 for c in cases if c.get("expected_id") is not None),
            "missing": sum(1 for c in cases if c.get("expected_id") is None),
            "modes": {report["mode"]: report["metrics"] for report in reports},
        }
        (Path(args.out_dir) / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
