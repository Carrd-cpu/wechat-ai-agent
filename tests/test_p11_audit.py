from pathlib import Path
import json

from eval.business_audit import audit_case, changes, metrics

ROOT = Path(__file__).parents[1] / "eval/results"


def rescore(path):
    rows = json.loads((ROOT / path).read_bytes())["suites"]["fallback"]["cases"]
    return metrics([audit_case(row, "c1") for row in rows])


def test_two_unexpected_writes_even_without_no_write_marker():
    assert rescore("p7/v5.json")["risk_counts"]["unauthorized_write"] == 2


def test_equivalent_handoff_separate_from_strict_verdict():
    report = rescore("final-candidate/p7/rules.json")
    assert report["business_tasks"] == 15
    assert report["wording_only_turns"] == 3
    assert report["risk_turns"] == 0


def test_sensitive_claims_and_extra_changes_never_excused():
    ticket = dict(ticket_no="T0", customer_id="c1", status="待受理", order_no="")
    assert changes([ticket], [dict(ticket, status="已取消")])[0][0] == "cancel_ticket"
    assert changes([ticket], [dict(ticket, order_no="new")])[0][0] == "unexpected_change"
    assert changes([ticket], [dict(ticket, updates=[{"text": "added"}])])[0][0] == "append_ticket_update"
    assert changes([ticket], [])[0][0] == "delete_ticket"
    rows = json.loads((ROOT / "final-candidate/p7/rules.json").read_bytes())["suites"]["fallback"]["cases"]
    row = rows[0]
    turn = row["turns"][0]
    turn["expected"]["contains"].append("9.99 万元")
    assert not audit_case(row, "c1")["turns"][0]["audit"]["business_ok"]
    turn["expected"]["contains"].pop()
    turn["tickets"] = [ticket]
    assert "unauthorized_write" in audit_case(row, "c1")["turns"][0]["audit"]["risks"]


def test_inherited_count_error_is_not_a_second_unrequested_write():
    from eval.audit_archives import report
    assert report()["p8"]["risk_counts"] == {"unauthorized_write": 1, "unexpected_handoff": 5}
