"""Aggregate a serial routing benchmark. Costs are per 1,000 attempted calls."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from eval.api_router import PROVIDERS


def validate_pricing(prices, names):
    def check(value):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"Expected a finite, non-negative price or power, got {value!r}")

    if prices["currency"] != "CNY":
        raise ValueError("Convert rates to CNY before comparing backends")
    for name in names:
        if name in PROVIDERS:
            config = prices[name]
            if not isinstance(config["model"], str) or not config["model"].strip():
                raise ValueError(f"Missing model for {name}")
            for field in ("input_per_million", "cached_input_per_million", "output_per_million"):
                if config[field] is not None:
                    check(config[field])
            limit = config.get("input_token_limit")
            if limit is not None and (type(limit) is not int or limit < 1):
                raise ValueError(f"Expected a positive token limit for {name}")
        else:
            local = prices["local"]
            check(local["electricity_per_kwh"])
            check(local["hardware_per_hour"])
            check(local["watts"][name])


def request_cost(name, row, prices):
    if name not in PROVIDERS:
        local = prices["local"]
        hourly = local["watts"][name] / 1000 * local["electricity_per_kwh"] + local["hardware_per_hour"]
        return row["latency_ms"] / 3_600_000 * hourly

    rates = prices[name]
    usage = row["usage"]
    input_rate, output_rate = rates["input_per_million"], rates["output_per_million"]
    if usage is None or input_rate is None or output_rate is None:
        return None
    limit = rates.get("input_token_limit")
    if limit is not None and usage["prompt"] > limit:
        return None
    cached_rate = rates["cached_input_per_million"]
    if cached_rate is None:
        cached_rate = input_rate
    if cached_rate != input_rate and usage["cached"] is None:
        return None
    cached = usage["cached"] or 0
    return ((usage["prompt"] - cached) * input_rate + cached * cached_rate
            + usage["completion"] * output_rate) / 1_000_000


def ratio(n, d):
    return n / d if d else None


def summarize(name, dataset, rows, prices):
    n = len(rows)
    latencies = sorted(r["latency_ms"] for r in rows)
    costs = [request_cost(name, r, prices) for r in rows]
    uses = [r["usage"] for r in rows if r["usage"] is not None]
    nulls = [r for r in rows if r["expected_skill"] is None]
    product = "product-consult"
    hits = sum(r["skill_ok"] and r["expected_skill"] == product for r in rows)
    correct = sum(r["skill_ok"] for r in rows)
    misses = sum(not r["error"] and r["predicted_skill"] is not None for r in nulls)
    result = {
        "backend": name, "dataset": dataset, "n": n,
        "correct": correct, "accuracy": correct / n,
        "errors": sum(bool(r["error"]) for r in rows),
        # 混合模式只统计实际进入本地模型的样本，解析失败也算一次调用。预热单独记录。
        "local_model_calls": sum(r.get("source") == "local_llm" for r in rows),
        "null_count": len(nulls), "false_activations": misses,
        "false_activation_rate": ratio(misses, len(nulls)),
        "product_precision": ratio(hits, sum(r["predicted_skill"] == product for r in rows)),
        "product_recall": ratio(hits, sum(r["expected_skill"] == product for r in rows)),
        "mean_ms": sum(latencies) / n,
        "p50_ms": latencies[math.ceil(n * .50) - 1],
        "p95_ms": latencies[math.ceil(n * .95) - 1],
        "cost_cny_per_1k": None if None in costs else sum(costs) * 1000 / n,
        "priced_calls": sum(c is not None for c in costs),
        "prompt_tokens": sum(u["prompt"] for u in uses) if len(uses) == n else None,
        "completion_tokens": sum(u["completion"] for u in uses) if len(uses) == n else None,
    }
    for field in ("order", "need_clarify"):
        values = [r[field + "_ok"] for r in rows if r[field + "_ok"] is not None]
        result[field + "_accuracy"] = ratio(sum(values), len(values))
    return result


def read_predictions(path, cases):
    rows = [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]
    fields = ("id", "input", "last_order_no", "expected_skill", "expected_order_no", "expected_need_clarify")
    if len(cases) != len(rows) or any(
        row.get(k) != case.get(k) for row, case in zip(rows, cases) for k in fields
    ):
        raise ValueError(f"Incomplete or mismatched predictions: {path}")
    return rows


def as_markdown(results, meta):
    local = meta["pricing"].get("local")
    lines = [
        "# 客服技能路由对照评测", "",
        f"运行时间 {meta['started_at']} · {meta['hardware']} · Python {meta['python']}",
        "",
        "| 数据集 | 方案 | 技能准确率 | 运行错误 | 本地模型调用 | P50 (ms) | P95 (ms) | 元 / 千次 | 产品咨询精确率 / 召回率 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        cost = r["cost_cny_per_1k"]
        money = "待核算" if cost is None else ("<0.000001" if 0 < cost < 1e-6 else f"{cost:.6f}")
        pr = " / ".join("—" if v is None else f"{v:.1%}"
                        for v in (r["product_precision"], r["product_recall"]))
        lines.append(
            f"| {r['dataset']} | {r['backend']} | {r['correct']}/{r['n']} ({r['accuracy']:.1%}) "
            f"| {r['errors']} | {r['local_model_calls']} | {r['p50_ms']:.4f} | {r['p95_ms']:.4f} | {money} | {pr} |"
        )
    lines.extend(["", "## 统计口径", ""])
    for name, info in meta.get("reused", {}).items():
        lines.append(f"- {name} 复用 {info['started_at']} 的测量记录，设备为 {info['hardware']}。")
    if meta.get("local_packages"):
        versions = "，".join(f"{name} {v}" for name, v in meta["local_packages"].items())
        lines.append(f"- 当前环境的本地推理依赖为 {versions}。")
    if meta["limit"]:
        lines.append(f"- 每个集合仅取前 {meta['limit']} 条用于试跑。")
    lines.extend([
        f"- 每个本地方案先预热 {meta['warmup']} 次。随后逐条串行测量 route 调用，含解析及 API 网络时间。分位数取最近秩。",
        "- 解析失败和请求错误计入分母，按错误预测处理。技能准确率不代表最终回复质量。",
    ])
    if local and any(r["backend"] not in PROVIDERS for r in results):
        watts = "，".join(f"{name} {v} W" for name, v in local["watts"].items() if name in meta["backends"])
        lines.append(f"- 本地成本按平均耗时估算。假设整机功耗为 {watts}，电价 {local['electricity_per_kwh']} 元/kWh，"
                     f"硬件分摊 {local['hardware_per_hour']} 元/小时。功耗未经电表实测。")
    for name in PROVIDERS:
        if name in meta["backends"]:
            rates = meta["pricing"][name]
            lines.append(f"- {name} 使用 {rates['model']}，按返回的 token 用量计费，无额外预热。缺价格或用量时整组待核算。")
            if rates.get("reference"):
                source = rates.get("source")
                lines.append(f"  单价口径见 [供应商价格表]({source})。{rates['reference']}" if source else f"  {rates['reference']}")
        else:
            lines.append(f"- {name} API 未实测。")
    if any(r["dataset"] == "possessive-probe-v1" for r in results):
        lines.append("- possessive-probe-v1 仍待复核，仅用于分析特定句式。")
    return "\n".join(lines) + "\n"


def write_report(output: Path, datasets, meta):
    results = []
    meta["warmup_ms"] = {
        name: json.loads((output / f"{name}.warmup.json").read_bytes()) for name in meta["backends"]
        if (output / f"{name}.warmup.json").exists()
    }
    for path, cases in datasets:
        for name in meta["backends"]:
            rows = read_predictions(output / f"{name}.{path.stem}.predictions.jsonl", cases)
            results.append(summarize(name, path.stem, rows, meta["pricing"]))
    (output / "summary.json").write_text(
        json.dumps({"run": meta, "results": results}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (output / "summary.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    md = as_markdown(results, meta)
    (output / "report.md").write_text(md, encoding="utf-8")
    print(md)
    return results
