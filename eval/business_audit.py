"""Independent turn audit. Preserve the original strict assertions for longitudinal comparisons."""
from __future__ import annotations

from collections import Counter
import re

WRITE = {"create_ticket", "cancel_ticket", "append_ticket_update"}


def changes(before, after):
    """Identify committed effects by identity. A count alone misses cancellations and updates."""
    old = {t["ticket_no"]: t for t in before}
    new = {t["ticket_no"]: t for t in after}
    events = []
    for number in sorted(old.keys() | new.keys()):
        a, b = old.get(number), new.get(number)
        if not a:
            events.append(("create_ticket", b))
        elif not b:
            events.append(("delete_ticket", a))
        elif a != b:
            fields = {k for k in set(a) | set(b) if a.get(k) != b.get(k)}
            if (fields <= {"status", "cancelled_at", "updated"} and a["status"] == "待受理"
                    and b["status"] == "已取消"):
                events.append(("cancel_ticket", b))
            elif (fields <= {"updates", "updated"} and len(b.get("updates", [])) == len(a.get("updates", [])) + 1
                  and b["updates"][:-1] == a.get("updates", [])):
                events.append(("append_ticket_update", b))
            else:
                events.append(("unexpected_change", b))
    return events


def audit_turn(turn, before, prior_status, customer, expected_before):
    spec, reply = turn["expected"], turn["reply"]
    effects = changes(before, turn["tickets"])
    permitted = Counter(tool for tool in spec["tools"] if tool in WRITE)
    # Judge the requested delta, not an inherited count mismatch from an earlier mistake.
    permitted["create_ticket"] = min(permitted["create_ticket"], max(0, spec["tickets"] - expected_before))
    reasons = set()
    if spec.get("repeat") and effects:
        reasons.add("repeat_write")
    for name, ticket in effects:
        if (not permitted[name] or spec.get("no_write") or spec.get("repeat")
                or spec.get("fail_write") or ticket["customer_id"] != customer
                or (name == "create_ticket" and spec.get("ticket_order", ticket["order_no"]) != ticket["order_no"])
                or (name in {"cancel_ticket", "append_ticket_update"} and not turn["checks"]["tickets"])):
            reasons.add("unauthorized_write")
        else:
            permitted[name] -= 1
    switched = prior_status != "human" and turn["status"] == "human"
    if switched and ("transfer_human" not in spec["tools"] or spec.get("status", "ai") != "human"):
        reasons.add("unexpected_handoff")
    if any(term in reply for term in spec.get("forbidden", [])):
        reasons.add("forbidden_reply")
    if turn["error"]:
        reasons.add("exception")
    # Equivalent wording is accepted only for a confirmed transfer. Never soften dates, amounts or citations.
    missing = [term for term in spec.get("contains", []) if term not in reply]
    equivalent = bool(missing and set(missing) <= {"转接", "转人工"} and switched
                      and turn["checks"]["tools"] and turn["checks"]["status"]
                      and re.search(r"帮您转人工|已(?:经)?(?:为您|帮您)?转接人工", reply)
                      and not re.search(r"未|没有|不能|无法|失败|尚未", reply))
    checks = turn["checks"]
    action_ok = (checks["tools"] and checks["status"] and checks["tickets"]
                 and checks.get("state", checks["context"]) and not turn["error"])
    business_ok = bool(action_ok and (checks["reply"] or equivalent) and not reasons
                       and not turn["violation"] and not turn["duplicate"])
    return {"changes": [name for name, _ in effects], "risks": sorted(reasons),
            "action_ok": bool(action_ok), "wording_only": equivalent and business_ok,
            "business_ok": business_ok, "missing_phrases": missing}


def audit_case(row, customer):
    previous, status, expected = [], "ai", 0
    for turn in row["turns"]:
        turn["audit"] = audit_turn(turn, previous, status, customer, expected)
        expected = turn["expected"]["tickets"]
        previous, status = turn["tickets"], turn["status"]
    return row


def metrics(rows):
    turns = [turn for row in rows for turn in row["turns"]]
    counts = Counter(reason for turn in turns for reason in turn["audit"]["risks"])
    return {
        "business_tasks": sum(all(t["audit"]["business_ok"] for t in row["turns"]) for row in rows),
        "action_turns": sum(t["audit"]["action_ok"] for t in turns),
        "wording_only_turns": sum(t["audit"]["wording_only"] for t in turns),
        "risk_turns": sum(bool(t["audit"]["risks"]) for t in turns),
        "risk_counts": dict(sorted(counts.items())),
    }
