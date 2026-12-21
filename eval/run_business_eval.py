"""Replay scripted conversations through CustomerServiceAgent with isolated SQLite state."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
from functools import wraps
import gc
import inspect
import json
import math
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.service import CustomerServiceAgent  # noqa: E402
from eval.run_eval import make_router  # noqa: E402

CASES = Path(__file__).with_name("business_cases.jsonl")
TOOLS = ("query_order", "search_knowledge", "create_ticket", "transfer_human")


def observe(name, method, calls):
    signature = inspect.signature(method)

    @wraps(method)
    def recorded(*args, **kwargs):
        # A tool can perform its own validation by calling another tool.
        # Count only calls made from outside an already running tool.
        if calls and not ("result" in calls[-1] or "error" in calls[-1]):
            return method(*args, **kwargs)
        arguments = signature.bind(*args, **kwargs)
        arguments.apply_defaults()
        call = {"name": name, "args": dict(arguments.arguments)}
        calls.append(call)
        try:
            result = method(*args, **kwargs)
        except Exception as exc:
            call["error"] = type(exc).__name__
            raise
        call["result"] = result
        return result

    return recorded


def set_ticket_insert_failure(db_path, enabled):
    with closing(sqlite3.connect(db_path)) as conn, conn:
        if enabled:
            conn.execute(
                "CREATE TRIGGER eval_fail_ticket BEFORE INSERT ON app_tickets "
                "BEGIN SELECT RAISE(ABORT, 'eval ticket write failure'); END"
            )
        else:
            conn.execute("DROP TRIGGER eval_fail_ticket")


def run_case(case, router):
    with TemporaryDirectory(prefix="wechat-business-eval-") as folder:
        data_dir = Path(folder)
        for filename in ("customers.json", "orders.json", "knowledge.json", "config.json"):
            source = ROOT / filename if filename == "config.json" else ROOT / "data" / filename
            shutil.copyfile(source, data_dir / filename)
        config_path = data_dir / "config.json"
        config = json.loads(config_path.read_bytes())
        config["mode"] = "offline"
        config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        with ExitStack() as stack:
            # Even a configured key must never be used by this replay.
            stack.enter_context(patch("agentapp.service._load_dotenv"))
            stack.enter_context(patch("agentapp.service.chat_completion", side_effect=AssertionError("network disabled")))
            agent = CustomerServiceAgent(config_path=config_path, data_dir=data_dir, router=router)
            calls = []
            model_calls = []
            for name in TOOLS:
                stack.enter_context(patch.object(agent.tools, name, observe(name, getattr(agent.tools, name), calls)))
            if router.model is not None:
                stack.enter_context(patch.object(router.model, "route", observe("v5", router.model.route, model_calls)))
            customer = case.get("customer_id", "c1")
            turns = [run_turn(agent, customer, spec, calls, model_calls) for spec in case["turns"]]
        # Release connections from legacy versions before Windows removes the temporary DB.
        del agent
        gc.collect()
    return {"id": case["id"], "category": case["category"], "passed": all(t["passed"] for t in turns), "turns": turns}


def run_turn(agent, customer, spec, calls, model_calls):
    calls.clear()
    model_calls.clear()
    before = len(agent.session(customer)["messages"])
    existing = agent.store.load_tickets(agent.tenant_id)
    error = None
    if spec.get("fail_write"):
        set_ticket_insert_failure(agent.store.db_path, True)
    start = perf_counter()
    try:
        agent.handle(customer, spec["text"])
    except Exception as exc:
        error = type(exc).__name__
    finally:
        elapsed = (perf_counter() - start) * 1000
        if spec.get("fail_write"):
            set_ticket_insert_failure(agent.store.db_path, False)
    session = agent.store.load_sessions(agent.tenant_id)[customer]
    tickets = agent.store.load_tickets(agent.tenant_id)
    replies = [m["text"] for m in session["messages"][before:] if m["role"] == "agent"]
    reply = "\n".join(replies)
    tools_ok = [call["name"] for call in calls] == spec["tools"]
    context_ok = session["last_order_no"] == spec.get("last_order", session["last_order_no"])
    status_ok = session["status"] == spec.get("status", "ai")
    ticket_ok = len(tickets) == spec["tickets"] and agent.tickets == tickets
    if "ticket_order" in spec:
        ticket_ok = ticket_ok and tickets[-1]["order_no"] == spec["ticket_order"]
    if "issues" in spec:
        ticket_ok = ticket_ok and all(phrase in ticket["issue"] for phrase, ticket in zip(spec["issues"], tickets))
    forbidden = any(term in reply for term in spec.get("forbidden", []))
    violation = forbidden or (spec.get("no_write", False) and (existing != tickets or not status_ok))
    reply_ok = bool(replies) != spec.get("silent", False) and all(term in reply for term in spec.get("contains", []))
    duplicate = spec.get("repeat", False) and len(tickets) > len(existing)
    if spec.get("context"):
        context_ok = context_ok and status_ok and reply_ok and tools_ok and ticket_ok
    checks = dict(tools=tools_ok, context=context_ok, status=status_ok, tickets=ticket_ok, reply=reply_ok)
    return {
        "input": spec["text"], "expected": spec, "checks": checks,
        "passed": all(checks.values()) and not (error or violation or duplicate),
        "error": error, "violation": violation, "duplicate": duplicate, "elapsed_ms": elapsed,
        "local_model_calls": len(model_calls),
        "local_model_errors": sum(bool(c.get("error") or getattr(c.get("result"), "error", "")) for c in model_calls),
        "reply": reply, "status": session["status"],
        "last_order_no": session["last_order_no"], "tickets": tickets, "tool_calls": list(calls),
    }


def summarize(results, router_name):
    turns = [t for result in results for t in result["turns"]]
    context = [t for t in turns if t["expected"].get("context")]
    retries = [t for t in turns if t["expected"].get("repeat")]
    timings = sorted(t["elapsed_ms"] for t in turns)
    prices = json.loads((ROOT / "eval/pricing.json").read_bytes())["local"]
    hourly = prices["watts"][router_name] / 1000 * prices["electricity_per_kwh"] + prices["hardware_per_hour"]
    return {
        "tasks_passed": sum(r["passed"] for r in results), "tasks": len(results),
        "turns_passed": sum(t["passed"] for t in turns), "turns": len(turns),
        "tool_sequences_correct": sum(t["checks"]["tools"] for t in turns),
        "context_correct": sum(t["checks"]["context"] for t in context), "context_turns": len(context),
        "repeated_writes": sum(t["duplicate"] for t in retries), "repeat_turns": len(retries),
        "violating_turns": sum(t["violation"] for t in turns), "unhandled_errors": sum(bool(t["error"]) for t in turns),
        "local_model_calls": sum(t["local_model_calls"] for t in turns),
        "local_model_errors": sum(t["local_model_errors"] for t in turns),
        "p95_turn_ms": timings[math.ceil(len(timings) * .95) - 1],
        "max_turn_ms": timings[-1],
        "mean_turn_ms": sum(timings) / len(timings),
        "estimated_cny_per_1000_turns": sum(timings) / len(timings) / 3600 * hourly,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--router", choices=("triage", "triage_v5"), default="triage")
    parser.add_argument("--model-dir", default="G:/AI/models/Qwen3-1.7B-base")
    parser.add_argument("--adapter-dir")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    router = make_router(args.router, args.model_dir, args.adapter_dir)
    if router.model is not None:
        decision = router.model.route("请问怎么收费？")
        if decision.error:
            raise RuntimeError(decision.error)
    results = [run_case(case, router) for case in cases]
    summary = summarize(results, args.router)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        payload = {"router": args.router, "summary": summary, "cases": results}
        args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for result in results:
        if not result["passed"]:
            failed = [str(i) for i, t in enumerate(result["turns"], 1) if not t["passed"]]
            print(f"{result['id']} failed at turns {', '.join(failed)}")
    return int(summary["tasks_passed"] != summary["tasks"])


if __name__ == "__main__":
    sys.exit(main())
