"""Embed only selected fields of the archived, synthetic P8 and P13 records."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "docs/review.html"


def read(name):
    return json.loads((ROOT / "eval/results" / (name + ".json")).read_bytes())


def compact(t):
    return {"reply": t["reply"], "tools": [a["name"] for a in t["tool_calls"]],
            "status": t["status"], "tickets": [item["status"] for item in t["tickets"]],
            "updates": sum(len(item.get("updates", [])) for item in t["tickets"]),
            "risks": t.get("audit", {}).get("risks", []),
            "order": t["last_order_no"], "ok": t["passed"]}


def pair(original, replay):
    cases = []
    for a, b in zip(original, replay, strict=True):
        if a["id"] != b["id"] or a["category"] != b["category"]:
            raise ValueError("Mismatched scenario")
        row = {"category": a["category"], "ok": a["passed"], "turns": []}
        for x, y in zip(a["turns"], b["turns"], strict=True):
            if x["expected"] != y["expected"] or x["input"] != y["input"]:
                raise ValueError("Mismatched turn")
            row["turns"].append({"q": x["input"], "expected": x["expected"]["tools"],
                                 "restart": x["expected"].get("restart", False),
                                 "replies": [compact(x), compact(y)]})
        cases.append(row)
    return cases


def collect():
    raw = ROOT / "eval/results/p13/turns.jsonl"
    data = {
        "p8": pair(read("p8/triage")["cases"], read("final-candidate/p8")["cases"]),
        "p13": pair(map(json.loads, raw.read_bytes().splitlines()), read("post-p13/p13")["cases"]),
        "bench": {"fallback": [], "regression": []}, "retrieval": [],
    }
    for backend, name in [("rules", "离线规则"), ("v5", "本地 v5"), ("deepseek", "DeepSeek Flash")]:
        for suite, report in read("p7/" + backend)["suites"].items():
            m = report["summary"]
            data["bench"][suite].append([name, f'{m["tasks_passed"]} / {m["tasks"]}', m["fallback_model_calls"],
                                         f'{m["p95_turn_ms"]:,.2f} ms', f'{m["estimated_cny_per_1000_turns"]:.6f}'])
    for mode, name in [("hybrid", "混合检索"), ("vector", "向量融合"), ("rerank", "融合后重排")]:
        data["retrieval"].append([name, read("p6/kb/" + mode)["latency"]["retrieval_ms"]["p95_ms"]])
    return data


if __name__ == "__main__":
    tag = '<script id="records" type="application/json">'
    before, rest = HTML.read_text(encoding="utf-8").split(tag)
    _, after = rest.split("</script>", 1)
    encoded = json.dumps(collect(), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    HTML.write_text(before + tag + encoded + "</script>" + after, encoding="utf-8", newline="\n")
