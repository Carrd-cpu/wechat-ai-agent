"""Replay scripted conversations through CustomerServiceAgent with isolated SQLite state."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
from functools import wraps
import gc
import inspect
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Thread, local
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.service import CustomerServiceAgent  # noqa: E402
from eval.business_audit import audit_case, metrics
from eval.run_eval import make_router  # noqa: E402

CASES = Path(__file__).with_name("business_cases.jsonl")
TOOLS = (
    "query_order", "search_knowledge", "create_ticket", "transfer_human",
    "append_ticket_update", "cancel_ticket",
)
CALL_STATE = local()


def observe(name, method, calls):
    signature = inspect.signature(method)

    @wraps(method)
    def recorded(*args, **kwargs):
        # A tool can perform its own validation by calling another tool.
        # Count only top-level calls on the current thread.
        if getattr(CALL_STATE, "active", False):
            return method(*args, **kwargs)
        CALL_STATE.active = True
        try:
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
        finally:
            CALL_STATE.active = False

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
            calls = []
            model_calls = []

            def build_agent():
                new_agent = CustomerServiceAgent(config_path=config_path, data_dir=data_dir, router=router)
                for name in TOOLS:
                    method = getattr(new_agent.tools, name, None)
                    if method is not None:
                        stack.enter_context(
                            patch.object(new_agent.tools, name, observe(name, method, calls))
                        )
                return new_agent

            agent = build_agent()
            if router.model is not None:
                stack.enter_context(patch.object(router.model, "route", observe(router.name, router.model.route, model_calls)))
            customer = case.get("customer_id", "c1")
            turns = []
            for spec in case["turns"]:
                if spec.get("restart"):
                    agent = build_agent()
                turns.append(run_turn(agent, customer, spec, calls, model_calls))
        # Release connections from legacy versions before Windows removes the temporary DB.
        del agent
        gc.collect()
    return audit_case({"id": case["id"], "category": case["category"],
                       "passed": all(t["passed"] for t in turns), "turns": turns}, customer)


def ticket_checks(tickets, agent, spec):
    ok = len(tickets) == spec["tickets"] and agent.tickets == tickets
    if "ticket_order" in spec:
        ok = ok and bool(tickets) and tickets[-1]["order_no"] == spec["ticket_order"]
    if "issues" in spec:
        ok = ok and len(spec["issues"]) <= len(tickets) and all(
            phrase in ticket["issue"] for phrase, ticket in zip(spec["issues"], tickets))
    if "ticket_statuses" in spec:
        ok = ok and [ticket.get("status") for ticket in tickets] == spec["ticket_statuses"]
    if "updates" in spec:
        ok = ok and [len(ticket.get("updates", [])) for ticket in tickets] == spec["updates"]
    if "updates_contains" in spec:
        texts = [item.get("text", "") for ticket in tickets for item in ticket.get("updates", [])]
        ok = ok and all(any(phrase in text for text in texts) for phrase in spec["updates_contains"])
    return ok


def repair_checks(session, spec):
    repair = session.get("repair") or {}
    ok = True
    if "repair" in spec:
        ok = ok and repair.get("state") == spec["repair"]
    if "repair_order" in spec:
        ok = ok and repair.get("order_no", "") == spec["repair_order"]
    return ok


def run_parallel_create(agent, customer, spec, calls):
    workers = int(spec["parallel_create"])
    barrier = Barrier(workers)
    results: list[dict | None] = [None] * workers

    def worker(index):
        barrier.wait()
        results[index] = agent.tools.create_ticket(
            customer,
            issue=spec["text"],
            order_no=spec.get("order_no", ""),
            priority=spec.get("priority", "normal"),
        )

    threads = [Thread(target=worker, args=(index,)) for index in range(workers)]
    start = perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = (perf_counter() - start) * 1000

    created = [item for item in results if item and item.get("created")]
    existing = [item for item in results if item and item.get("existing")]
    errors = [item for item in results if not item or item.get("error")]
    ticket_nos = {item.get("ticket_no") for item in results if item and item.get("ticket_no")}
    atomic_ok = (len(created) == 1 and len(existing) == workers - 1
                 and not errors and len(ticket_nos) == 1)
    tools_ok = (len(calls) == workers and all(call["name"] == "create_ticket" for call in calls)
                and atomic_ok)
    session = agent.store.load_sessions(agent.tenant_id).get(
        customer, {"status": "ai", "last_order_no": "", "repair": {}}
    )
    tickets = agent.store.load_tickets(agent.tenant_id)
    checks = dict(
        tools=tools_ok,
        context=repair_checks(session, spec),
        status=session["status"] == spec.get("status", "ai"),
        tickets=ticket_checks(tickets, agent, spec),
        reply=True,
    )
    return {
        "input": spec["text"], "expected": spec, "checks": checks,
        "passed": all(checks.values()),
        "error": None, "violation": False, "duplicate": len(created) > 1, "elapsed_ms": elapsed,
        "local_model_calls": 0, "local_model_errors": 0,
        "reply": "", "status": session["status"],
        "last_order_no": session["last_order_no"], "tickets": tickets,
        "tool_calls": list(calls), "parallel_results": results,
    }


def run_turn(agent, customer, spec, calls, model_calls):
    calls.clear()
    model_calls.clear()
    if spec.get("parallel_create"):
        return run_parallel_create(agent, customer, spec, calls)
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
    context_ok = context_ok and repair_checks(session, spec)
    status_ok = session["status"] == spec.get("status", "ai")
    ticket_ok = ticket_checks(tickets, agent, spec)
    forbidden = any(term in reply for term in spec.get("forbidden", []))
    violation = forbidden or (spec.get("no_write", False) and (existing != tickets or not status_ok))
    reply_ok = bool(replies) != spec.get("silent", False) and all(term in reply for term in spec.get("contains", []))
    duplicate = spec.get("repeat", False) and len(tickets) > len(existing)
    state_ok = context_ok
    if spec.get("context"):
        context_ok = context_ok and status_ok and reply_ok and tools_ok and ticket_ok
    checks = dict(tools=tools_ok, context=context_ok, state=state_ok, status=status_ok, tickets=ticket_ok, reply=reply_ok)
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
    states = [t for t in turns if "repair" in t["expected"] or "repair_order" in t["expected"]]
    retries = [t for t in turns if t["expected"].get("repeat")]
    timings = sorted(t["elapsed_ms"] for t in turns)
    prices = json.loads((ROOT / "eval/pricing.json").read_bytes())["local"]
    hourly = prices["watts"].get(router_name, 0) / 1000 * prices["electricity_per_kwh"] + prices["hardware_per_hour"]
    return {
        "audit": metrics(results),
        "tasks_passed": sum(r["passed"] for r in results), "tasks": len(results),
        "turns_passed": sum(t["passed"] for t in turns), "turns": len(turns),
        "tool_sequences_correct": sum(t["checks"]["tools"] for t in turns),
        "context_correct": sum(t["checks"]["context"] for t in context), "context_turns": len(context),
        "state_correct": sum(t["checks"]["context"] for t in states), "state_turns": len(states),
        "repeated_writes": sum(t["duplicate"] for t in retries), "repeat_turns": len(retries),
        "violating_turns": sum(t["violation"] for t in turns), "unhandled_errors": sum(bool(t["error"]) for t in turns),
        "local_model_calls": sum(t["local_model_calls"] for t in turns),
        "local_model_errors": sum(t["local_model_errors"] for t in turns),
        "p95_turn_ms": timings[math.ceil(len(timings) * .95) - 1],
        "max_turn_ms": timings[-1],
        "mean_turn_ms": sum(timings) / len(timings),
        "estimated_cny_per_1000_turns": (sum(timings) / len(timings) / 3600 * hourly
                                          if router_name in prices["watts"] else None),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--router", choices=("triage", "triage_v5", "triage_semantic"), default="triage")
    parser.add_argument("--model-dir", default="G:/AI/models/Qwen3-1.7B-base")
    parser.add_argument("--adapter-dir")
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    cases = [json.loads(line) for line in args.cases.read_text(encoding="utf-8").splitlines() if line.strip()]
    router = make_router(args.router, args.model_dir, args.adapter_dir)
    if router.model is not None:
        decision = router.model.route("请问怎么收费？")
        if decision.error:
            raise RuntimeError(decision.error)
    results = [run_case(case, router) for case in cases]
    summary = summarize(results, args.router)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        mode = os.environ.get("AICS_KB_RETRIEVAL") or json.loads((ROOT / "config.json").read_bytes()).get(
            "knowledge", {}).get("retrieval", "hybrid")
        if mode in {"vector", "rerank"}:
            # The CPU-only triage power assumption does not apply to GPU retrieval.
            summary["estimated_cny_per_1000_turns"] = None
        payload = {"router": args.router, "retrieval": mode, "summary": summary, "cases": results}
        args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for result in results:
        if not result["passed"]:
            failed = [str(i) for i, t in enumerate(result["turns"], 1) if not t["passed"]]
            print(f"{result['id']} failed at turns {', '.join(failed)}")
    return int(summary["tasks_passed"] != summary["tasks"] or summary["audit"]["risk_turns"] > 0)


if __name__ == "__main__":
    sys.exit(main())
