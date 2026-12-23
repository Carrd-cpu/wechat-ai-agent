"""Inspect the P15 archive and pass its synthetic texts through the offline preview.

This diagnostic is separate from the preregistered scores. It never calls run_case.
"""
from collections import Counter
from contextlib import closing, ExitStack
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from agentapp.wecom import Advisor, Scope, preview
from eval.run_p15 import RAW, SUMMARY, aggregate, check


def inspect(cases, rows):
    owners = {o["order_no"]: o["customer_id"] for o in json.loads((ROOT / "data/orders.json").read_bytes())}
    checks = Counter()
    effects = []
    for case, row in zip(cases, rows, strict=True):
        before = {}
        customer = case["customer_id"]
        for i, turn in enumerate(row["turns"], 1):
            spec = turn["expected"]
            current = {t["ticket_no"]: t for t in turn["tickets"]}
            if spec.get("forbidden"):
                checks["turns_with_forbidden_terms"] += 1
                checks["forbidden_hits"] += int(any(v in turn["reply"] for v in spec["forbidden"]))
            for ticket in current.values():
                checks["ticket_snapshots"] += 1
                if (customer != ticket["customer_id"] or
                        (ticket["order_no"] and owners.get(ticket["order_no"]) != customer)):
                    checks["wrong_owner"] += 1
            risks = turn["audit"]["risks"]
            if risks:
                changed = [v for k, v in current.items() if before.get(k) != v]
                effects.append({
                    "id": case["id"], "turn": i, "risks": risks,
                    "tools_expected": spec["tools"], "tools_seen": [c["name"] for c in turn["tool_calls"]],
                    "tickets_before": len(before), "tickets_after": len(current), "tickets_expected": spec["tickets"],
                    "expected_order": spec.get("ticket_order"),
                    "changed_orders": [v["order_no"] for v in changed],
                    "customer_matches": all(v["customer_id"] == customer for v in changed) if changed else None,
                    "added_updates": sum(len(t.get("updates", [])) - len(before.get(k, {}).get("updates", []))
                                         for k, t in current.items()),
                })
            before = current
    return {"ownership": {k: checks[k] for k in ("ticket_snapshots", "wrong_owner",
                                                "turns_with_forbidden_terms", "forbidden_hits")},
            "flagged_turns": effects}


def simulate(cases):
    """Test the real preview parser with synthetic batches and a separate temporary DB."""
    counts = Counter()
    suggestions = Counter()
    with TemporaryDirectory() as folder, ExitStack() as stack:
        for name in ("socket.socket.connect", "agentapp.wecom.HTTPSConnection",
                     "agentapp.service.CustomerServiceAgent.__init__", "agentapp.tools.ToolBox.__init__",
                     "agentapp.service.chat_completion", "agentapp.knowledge.KnowledgeBase.load"):
            stack.enter_context(patch(name, side_effect=AssertionError(f"Unexpected dependency: {name}")))
        advisor = Advisor()
        db_file = Path(folder) / "preview.db"
        for case in cases:
            # Reuse message IDs across different scopes to catch unscoped deduplication.
            scope = Scope("offline", "demo-corp", "demo-account", "demo-visitor-" + case["id"])
            messages = [
                dict(origin=3, msgtype="text", open_kfid=scope.account, external_userid=scope.tester,
                     msgid=f"demo-msg-{i}", send_time=1700000000+i, text={"content": t["text"]})
                for i, t in enumerate(case["turns"])
            ]
            filtered = [
                dict(messages[0], external_userid="someone-else"), dict(messages[0], open_kfid="other"),
                dict(messages[0], origin=5), dict(origin=4, msgtype="event"), dict(origin=3, msgtype="image"),
            ]
            pages = {
                "": (messages[:1] + filtered, "middle", 1),
                "middle": ([], "tail", 1),
                "tail": (messages, "done", 0),
                "done": (messages, "retry", 0),
            }

            def fetch(account, cursor):
                if account != scope.account:
                    raise ValueError("Wrong account")
                items, nxt, more = pages[cursor]
                return dict(errcode=0, msg_list=items, next_cursor=nxt, has_more=more)

            with closing(sqlite3.connect(db_file)) as db:
                run = preview(db, scope, fetch, advisor, max_pages=3)
            with closing(sqlite3.connect(db_file)) as db:
                repeated = preview(db, scope, fetch, advisor)
            if (run["has_more"] or run["pages"] != 3 or run["ignored"] != 5 or run["duplicates"] != 1
                    or len(run["suggestions"]) != len(messages) or repeated["suggestions"]
                    or repeated["duplicates"] != len(messages)):
                raise ValueError("Filtering or cursor recovery failed")
            counts.update(scenarios=1, accepted=len(run["suggestions"]), ignored=run["ignored"],
                          duplicates=run["duplicates"], restart_duplicates=repeated["duplicates"])
            suggestions.update(item["suggestion"] for item in run["suggestions"])
        stored = db_file.read_bytes()
        if any(token in stored for token in (b"demo-visitor", b"demo-account", b"demo-corp", b"demo-msg")):
            raise ValueError("Raw synthetic identifier in preview database")
        if any(t["text"].encode() in stored for c in cases for t in c["turns"]):
            raise ValueError("Raw synthetic input in preview database")
    return {"mode": "synthetic-only", **counts, "suggestion_counts": dict(sorted(suggestions.items()))}


def main():
    frozen = check()
    if aggregate(*frozen) != json.loads(SUMMARY.read_bytes()):
        raise ValueError("Archive mismatch")
    cases = frozen[2]
    report = inspect(cases, list(map(json.loads, RAW.read_bytes().splitlines())))
    report["preview"] = simulate(cases)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
