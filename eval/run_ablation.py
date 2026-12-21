"""Skill-mechanism ablation for the customer-triage router (eval only).

Each of the four triage mechanisms (priority, negation, order_context,
completeness) is enabled alone and removed alone. All configurations run with
the plain rule fallback (offline) or with the v5 model fallback (--hybrid).
Production code paths always use all four mechanisms.

Example:
    python eval/run_ablation.py --output .local-eval/skill-ablation
    python -X utf8 eval/run_ablation.py --hybrid --model-dir G:/AI/models/Qwen3-1.7B-base \
        --adapter-dir training/outputs/LoRA-adapter-v5 --output .local-eval/skill-ablation-v5
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.paths import DEFAULT_CONFIG_PATH, DEFAULT_SKILLS_DIR  # noqa: E402
from agentapp.skills import SkillRegistry  # noqa: E402
from agentapp.storage import load_json  # noqa: E402
from agentapp.triage import MECHANISMS, TriageRouter  # noqa: E402
from eval.benchmark_report import read_predictions, summarize  # noqa: E402
from eval.mcnemar import exact_mcnemar_p  # noqa: E402
from eval.measure import load_cases, predict  # noqa: E402

DATASETS = ("test-set-v3", "oos-set-v1", "possessive-probe-v1")
ATYPICAL = "weird_robustness"


def variants():
    out = [("full", tuple(MECHANISMS))]
    out += [(f"minus-{m}", tuple(x for x in MECHANISMS if x != m)) for m in MECHANISMS]
    out += [(f"plus-{m}", (m,)) for m in MECHANISMS]
    out += [("none", ())]
    return out


def hardware_info():
    try:
        gpu = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            text=True, encoding="utf-8", errors="replace", timeout=5, stderr=subprocess.DEVNULL,
        ).strip().replace("\n", ", ")
    except (subprocess.SubprocessError, OSError):
        gpu = ""
    return " · ".join(p for p in (platform.system(), platform.processor(), gpu) if p)


def measure_variant(label, mechanisms, model, datasets, out_dir, resume):
    skills = SkillRegistry.load(DEFAULT_SKILLS_DIR)
    handoff = (load_json(DEFAULT_CONFIG_PATH, {}) or {}).get("safety", {}).get("handoff_keywords", ())
    router = TriageRouter(skills, handoff, model=model, mechanisms=mechanisms)
    for stem, (cases, _) in datasets.items():
        target = out_dir / f"{label}.{stem}.predictions.jsonl"
        if resume and target.exists():
            read_predictions(target, cases)
            print(f"{label} {stem}: reused", flush=True)
            continue
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            for case in cases:
                stream.write(json.dumps(predict(router, case), ensure_ascii=False) + "\n")
                stream.flush()
        print(f"{label} {stem}: {len(cases)} cases", flush=True)


def compare(base_rows, var_rows, key):
    base = {r["id"]: r for r in base_rows}
    var = {r["id"]: r for r in var_rows}
    ids = [r["id"] for r in base_rows]
    base_only = [i for i in ids if base[i][key] and not var[i][key]]
    var_only = [i for i in ids if not base[i][key] and var[i][key]]
    return {
        "base_correct": sum(bool(base[i][key]) for i in ids),
        "variant_correct": sum(bool(var[i][key]) for i in ids),
        "base_only": base_only, "variant_only": var_only,
        "p": exact_mcnemar_p(len(base_only), len(var_only)),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hybrid", action="store_true", help="Use the local v5 model as triage fallback")
    parser.add_argument("--model-dir", default="G:/AI/models/Qwen3-1.7B-base")
    parser.add_argument("--adapter-dir", default=str(ROOT / "training/outputs/LoRA-adapter-v5"))
    parser.add_argument("--pricing", type=Path, default=ROOT / "eval/pricing.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--resume", action="store_true", help="Reuse complete prediction files in --output")
    parser.add_argument("--only", nargs="+", help="Limit to these variant names, e.g. full minus-priority")
    args = parser.parse_args(argv)
    if args.warmup < 1:
        parser.error("Warmup must be positive")

    configs = variants()
    if args.only:
        wanted = [name for name, _ in configs if name in args.only]
        if len(wanted) != len(args.only):
            parser.error(f"Unknown variants; choose from {[name for name, _ in configs]}")
        configs = [(name, mech) for name, mech in configs if name in args.only]

    datasets = {}
    for stem in DATASETS:
        cases, digest = load_cases(ROOT / "eval" / f"{stem}.jsonl")
        datasets[stem] = (cases, digest)
    prices = json.loads(args.pricing.read_bytes())
    prefix = "triage_v5" if args.hybrid else "triage"
    kind = prefix

    model = None
    if args.hybrid:
        from agentapp.local_router import LocalModelRouter

        adapter = Path(args.adapter_dir)
        if not (adapter / "adapter_config.json").is_file():
            raise ValueError(f"Adapter config not found in {adapter}")
        model = LocalModelRouter(model_dir=args.model_dir, adapter_dir=adapter)
        warmup_ms = []
        for _ in range(args.warmup):
            start = perf_counter()
            decision = model.route("请问产品怎么收费？")
            warmup_ms.append((perf_counter() - start) * 1000)
            if decision.error and not decision.error.startswith("parse_error"):
                raise RuntimeError(f"Warmup failed: {decision.error}")
    else:
        warmup_ms = []

    meta = {
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "hardware": hardware_info(), "python": platform.python_version(),
        "hybrid": args.hybrid, "kind": kind, "warmup": args.warmup, "warmup_ms": warmup_ms,
        "model_dir": str(args.model_dir) if args.hybrid else None,
        "adapter_dir": str(args.adapter_dir) if args.hybrid else None,
        "dataset_sha256": {stem: digest for stem, (_, digest) in datasets.items()},
        "variants": {f"{prefix}-{name}": list(mech) for name, mech in configs},
        "pricing": prices,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    run_path = args.output / "run.json"
    if run_path.exists():
        previous = json.loads(run_path.read_bytes())
        if not args.resume:
            raise ValueError(f"{run_path} exists; pass --resume to keep completed files")
        if previous["dataset_sha256"] != meta["dataset_sha256"]:
            raise ValueError("Dataset changed since the previous run in this directory")
        if previous["variants"] != meta["variants"]:
            raise ValueError("Variant definitions changed since the previous run in this directory")
    else:
        run_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for name, mech in configs:
        measure_variant(f"{prefix}-{name}", mech, model, datasets, args.output, args.resume)

    results, pairs, changes = [], [], []
    label_set = [f"{prefix}-{name}" for name, _ in configs]
    for stem in DATASETS:
        cases = datasets[stem][0]
        rows = {label: read_predictions(args.output / f"{label}.{stem}.predictions.jsonl", cases)
                for label in label_set}
        for label in label_set:
            item = summarize(kind, stem, rows[label], prices)
            item["backend"] = label
            if stem == "test-set-v3":
                weird = [r for r in rows[label] if r["category"] == ATYPICAL]
                regular = [r for r in rows[label] if r["category"] != ATYPICAL]
                item["regular_correct"], item["regular_n"] = sum(r["skill_ok"] for r in regular), len(regular)
                item["atypical_correct"], item["atypical_n"] = sum(r["skill_ok"] for r in weird), len(weird)
            results.append(item)
        full = f"{prefix}-full"
        none = f"{prefix}-none"
        for name, _ in configs:
            label = f"{prefix}-{name}"
            if name.startswith("minus-"):
                base = full
            elif name.startswith("plus-"):
                base = none
            else:
                continue
            if base not in rows:
                continue
            entry = {"dataset": stem, "base": base, "variant": label}
            for field in ("skill_ok", "order_ok", "need_clarify_ok"):
                entry[field] = compare(rows[base], rows[label], field)
            pairs.append(entry)
            if name.startswith("minus-") or name.startswith("plus-"):
                changes.append({
                    "dataset": stem, "base": base, "variant": label,
                    "skill_base_only": entry["skill_ok"]["base_only"],
                    "skill_variant_only": entry["skill_ok"]["variant_only"],
                    "need_clarify_base_only": entry["need_clarify_ok"]["base_only"],
                    "need_clarify_variant_only": entry["need_clarify_ok"]["variant_only"],
                    "order_base_only": entry["order_ok"]["base_only"],
                    "order_variant_only": entry["order_ok"]["variant_only"],
                })

    (args.output / "summary.json").write_text(
        json.dumps({"run": meta, "results": results, "pairs": pairs, "changes": changes},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (args.output / "summary.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(results[0].keys()), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)

    print(f"\n{'dataset':20} {'variant':32} {'acc':>9} {'calls':>5} {'p50':>8} {'p95':>8} {'cny/1k':>10}")
    for r in results:
        print(f"{r['dataset']:20} {r['backend']:32} {r['correct']:>3}/{r['n']:<3} {r['accuracy']:>5.1%} "
              f"{r['local_model_calls']:>5} {r['p50_ms']:>8.1f} {r['p95_ms']:>8.1f} {r['cost_cny_per_1k']:>10.6f}")
    print(f"\nSaved: {args.output / 'summary.json'}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
