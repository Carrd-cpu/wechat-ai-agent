"""Keep the offline reviewer sheet independent of archived labels and outcomes."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_form_only_exposes_synthetic_customer_context():
    html = (ROOT / "docs/p13-form.html").read_text(encoding="utf8")
    cases = {c["id"]: c for c in map(json.loads, (ROOT / "eval/p13-blind-v1.jsonl").read_bytes().splitlines())}
    orders = json.loads((ROOT / "data/orders.json").read_bytes())
    sample = json.loads(re.search(r'<script id="sample" type="application/json">(.*?)</script>', html, re.S)[1])
    marked = set()
    assert len(sample) == len({s["id"] for s in sample}) == 8
    for item in sample:
        assert set(item) == {"id", "orders", "turns"}
        case = cases[item["id"]]
        assert item["orders"] == [o["order_no"] for o in orders if o["customer_id"] == case["customer_id"]]
        for i, (shown, turn) in enumerate(zip(item["turns"], case["turns"], strict=True), 1):
            assert set(shown) == {"text", "restart", "ask"}
            assert (shown["text"], shown["restart"]) == (turn["text"], turn.get("restart", False))
            if shown["ask"]:
                marked.add((case["id"], i))
    assert len(marked) == 18
    risks = json.loads((ROOT / "eval/results/p13/summary.json").read_bytes())["failures"]
    assert {(r["id"], r["turn"]) for r in risks if r["risks"]} <= marked
    assert "default-src 'none'" in html and "fetch(" not in html
