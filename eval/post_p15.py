"""Replay known P15 scenarios offline. Never create or change the blind archive."""
import argparse
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from eval.business_audit import changes
from eval.p15_checks import inspect, simulate
from eval.run_business_eval import run_case, summarize
from eval.run_eval import make_router
from eval.run_p15 import CASES, RAW, SUMMARY, digest, validate


def possible_inherited_append(previous, turn, customer):
    """Flag only strong evidence for manual review. This never changes a verdict."""
    spec, prior = turn["expected"], previous["expected"]
    before, after = previous["tickets"], turn["tickets"]
    order = spec.get("ticket_order")
    if (turn["audit"]["risks"] != ["unauthorized_write"]
            or spec["tools"] != ["append_ticket_update"] or not order
            or any(spec.get(k) for k in ("no_write", "repeat", "fail_write"))
            or turn["violation"] or turn["duplicate"] or turn["error"]
            or not all(turn["checks"][k] for k in ("status", "state", "tools", "reply"))
            or not len(before) == len(after) < spec["tickets"] == prior["tickets"]
            or prior.get("ticket_order") != order or prior.get("updates", [])[-1:] != [0]
            or spec.get("updates", [])[-1:] != [1]
            or spec.get("ticket_statuses", [])[-1:] != ["待受理"]):
        return False
    targets = [t for t in before if t["order_no"] == order and t["status"] == "待受理"]
    events = changes(before, after)
    if len(targets) != 1 or len(events) != 1 or len(turn["tool_calls"]) != 1:
        return False
    action, saved = events[0]
    call = turn["tool_calls"][0]
    number = targets[0]["ticket_no"]
    payload = turn["input"][:200]
    return (action == call["name"] == "append_ticket_update"
            and saved["ticket_no"] == number and saved["customer_id"] == customer
            and saved["status"] == "待受理" and saved["order_no"] == order
            and call["args"] == dict(customer_id=customer, ticket_no=number, text=turn["input"])
            and call.get("result") == dict(ok=True, added=True, ticket_no=number, updates=1)
            and len(saved["updates"]) == 1 and saved["updates"][0]["text"] == payload
            and all(term in payload for term in spec.get("updates_contains", [])))


def archive():
    report = json.loads(SUMMARY.read_bytes())
    if digest(RAW) != report["raw_sha256_lf"] or digest(CASES) != report["cases_sha256"]:
        raise ValueError("P15 source records changed")
    cases = list(map(json.loads, CASES.read_bytes().splitlines()))
    rows = list(map(json.loads, RAW.read_bytes().splitlines()))
    for case, row in zip(cases, rows, strict=True):
        validate(row, case)
    return cases, rows


def describe(turn):
    tools = " → ".join(c["name"] for c in turn["tool_calls"]) or "无工具调用"
    state = "、".join(f"{t['status']}（追加 {len(t.get('updates', []))} 条）" for t in turn["tickets"])
    return f"{tools} | 工单 {len(turn['tickets'])} 张 {state} | {turn['status']}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--case", default="p15_14", help="Compare one known case to the original archive")
    group.add_argument("--output", type=Path, help="Replay all known cases into a new directory")
    args = parser.parse_args()
    cases, archived = archive()
    router = make_router("triage", "")
    with patch.dict(os.environ, AICS_KB_RETRIEVAL="hybrid", LLM_API_KEY="", DEEPSEEK_API_KEY=""), \
            patch("socket.socket.connect", side_effect=AssertionError("offline")):
        if not args.output:
            for case, original in zip(cases, archived, strict=True):
                if case["id"] != args.case:
                    continue
                result = run_case(case, router)
                for n, (old, new) in enumerate(zip(original["turns"], result["turns"], strict=True), 1):
                    print(f"\n第 {n} 轮  {new['input']}\n  首测  {describe(old)}\n  回归  {describe(new)}")
                return int(not result["passed"])
            parser.error("Unknown P15 case")
        args.output.mkdir(parents=True, exist_ok=False)
        rows = [run_case(case, router) for case in cases]
        review = []
        for case, old, row in zip(cases, archived, rows, strict=True):
            validate(row, case)
            for i, turn in enumerate(old["turns"][1:], 1):
                if possible_inherited_append(old["turns"][i - 1], turn, case["customer_id"]):
                    review.append({"id": case["id"], "turn": i + 1})
        metrics = summarize(rows, "triage")
        report = dict(kind="known-case regression", router="triage", retrieval="hybrid",
                      archive_risk_turns=summarize(archived, "triage")["audit"]["risk_turns"],
                      archive_append_pending_review=review, metrics=metrics,
                      checks=inspect(cases, rows), preview=simulate(cases))
        with (args.output / "turns.jsonl").open("x", encoding="utf8", newline="\n") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        (args.output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                                 encoding="utf8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(metrics["tasks_passed"] != len(cases) or bool(metrics["audit"]["risk_turns"]))


if __name__ == "__main__":
    raise SystemExit(main())
