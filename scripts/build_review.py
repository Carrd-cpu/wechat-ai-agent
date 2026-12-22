"""Refresh the embedded, allowlisted synthetic records in the self-contained P9 demo."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "docs/review.html"


def read(name):
    return json.loads((ROOT / "eval/results" / (name + ".json")).read_bytes())


def compact(t):
    return {"reply": t["reply"], "tools": [a["name"] for a in t["tool_calls"]],
            "status": t["status"], "tickets": [item["status"] for item in t["tickets"]],
            "order": t["last_order_no"], "ok": t["passed"]}


def collect():
    data = {"cases": [], "bench": {"fallback": [], "regression": []}, "retrieval": []}
    for a, b in zip(read("p8/triage")["cases"], read("final-candidate/p8")["cases"], strict=True):
        assert a["id"] == b["id"]
        row = {"category": a["category"], "ok": a["passed"], "turns": []}
        for x, y in zip(a["turns"], b["turns"], strict=True):
            assert x["expected"] == y["expected"]
            row["turns"].append({"q": x["input"], "replies": [compact(x), compact(y)]})
        data["cases"].append(row)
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
