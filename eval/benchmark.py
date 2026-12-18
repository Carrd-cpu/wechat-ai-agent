"""Compare accuracy, latency, and cost across routing backends."""
from __future__ import annotations

import argparse
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
import json
import math
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.api_router import ApiRouter, PROVIDERS
from eval.benchmark_report import read_predictions, validate_pricing, write_report
from eval.measure import load_cases, measure, measure_local

DEFAULT_BACKENDS = ("rules", "base", "v5")
ADAPTER_BACKENDS = {"v5", "triage_v5"}
GPU_BACKENDS = {"base", *ADAPTER_BACKENDS}
LOCAL = (*DEFAULT_BACKENDS, "triage", "triage_v5")
BACKENDS = (*LOCAL, *PROVIDERS)
CASES = ("test-set-v3", "oos-set-v1", "possessive-probe-v1")


def args_for_cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backends", nargs="+", choices=BACKENDS, default=list(DEFAULT_BACKENDS))
    parser.add_argument("--cases", nargs="+", type=Path, default=[ROOT / "eval" / f"{n}.jsonl" for n in CASES])
    parser.add_argument("--model-dir", type=Path, default=Path("G:/AI/models/Qwen3-1.7B-base"))
    parser.add_argument("--adapter-dir", type=Path, default=ROOT / "training/outputs/LoRA-adapter-v5")
    parser.add_argument("--pricing", type=Path, default=ROOT / "eval/pricing.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reuse", type=Path, help="Reuse matching backends from a previous run directory")
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--gpu-pause", type=float, default=8, help="Seconds between local GPU backends")
    parser.add_argument("--limit", type=int, help="Benchmark only the first N rows of each case file")
    parser.add_argument("--timeout", type=float, default=45, help="API socket timeout in seconds")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    a = parser.parse_args(argv)
    if len(set(a.backends)) != len(a.backends):
        parser.error("Backends must be unique")
    if a.warmup < 1 or (a.limit is not None and a.limit < 1):
        parser.error("Warmup and limit must be positive")
    if not math.isfinite(a.timeout) or a.timeout <= 0 or not math.isfinite(a.gpu_pause) or a.gpu_pause < 0:
        parser.error("Timeout must be positive and GPU pause must be non-negative")
    if len({p.stem for p in a.cases}) != len(a.cases):
        parser.error("Dataset filenames (without extension) must be unique")
    if a.worker and (len(a.backends) != 1 or a.backends[0] not in LOCAL or a.output is None):
        parser.error("Invalid local worker arguments")
    return a


def hardware_info():
    try:
        gpu = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            text=True, encoding="utf-8", errors="replace", timeout=5,
            stderr=subprocess.DEVNULL,
        ).strip().replace("\n", ", ")
    except (subprocess.SubprocessError, OSError):
        gpu = ""
    return " · ".join(p for p in (platform.system(), platform.processor(), gpu) if p)


def make_metadata(a, prices, hashes, *, started_at=None):
    meta = {
        "started_at": started_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        "hardware": hardware_info(), "python": platform.python_version(),
        "backends": a.backends, "warmup": a.warmup, "limit": a.limit, "pricing": prices,
        "dataset_sha256": hashes,
        "model_dir": str(a.model_dir) if GPU_BACKENDS.intersection(a.backends) else None,
        "adapter_dir": str(a.adapter_dir) if ADAPTER_BACKENDS.intersection(a.backends) else None,
    }
    if GPU_BACKENDS.intersection(a.backends):
        meta["local_packages"] = {}
        for pkg in ("torch", "transformers", "bitsandbytes", "peft"):
            try:
                meta["local_packages"][pkg] = version(pkg)
            except PackageNotFoundError:
                continue
    return meta


def reuse_predictions(a, prices, hashes, datasets):
    if not a.reuse:
        return [], []
    source = json.loads((a.reuse / "run.json").read_bytes())
    reused = [name for name in a.backends if name in source["backends"]]
    if not reused:
        raise ValueError("No requested backends in the previous run")
    files = []
    for name in reused:
        if name in PROVIDERS:
            if source["pricing"][name]["model"] != prices[name]["model"]:
                raise ValueError(f"Cannot change the model when repricing {name}")
        elif source["warmup"] != a.warmup:
            raise ValueError(f"Warmup mismatch for {name}")
        warmup = a.reuse / f"{name}.warmup.json"
        if warmup.exists():
            files.append(warmup)
        for path, cases in datasets:
            if source["dataset_sha256"].get(path.stem) != hashes[path.stem]:
                raise ValueError(f"Dataset changed since previous run: {path}")
            predictions = a.reuse / f"{name}.{path.stem}.predictions.jsonl"
            read_predictions(predictions, cases)
            files.append(predictions)
    return reused, files


def main(argv=None):
    a = args_for_cli(argv)
    try:
        datasets, hashes = [], {}
        for path in a.cases:
            cases, digest = load_cases(path)
            hashes[path.stem] = digest
            datasets.append((path, cases[:a.limit]))
        if a.worker:
            measure_local(a.backends[0], a.model_dir, a.adapter_dir, datasets, a.output, a.warmup)
            return 0

        prices = json.loads(a.pricing.read_bytes())
        validate_pricing(prices, a.backends)
        reused, previous_files = reuse_predictions(a, prices, hashes, datasets)
        pending = [name for name in a.backends if name not in reused]
        for name in pending:
            if name in PROVIDERS and not os.getenv(PROVIDERS[name][1], "").strip():
                raise ValueError(f"{name} requires the {PROVIDERS[name][1]} environment variable")
        if GPU_BACKENDS.intersection(pending) and not (a.model_dir / "config.json").is_file():
            raise ValueError(f"Model config not found in {a.model_dir}")
        if ADAPTER_BACKENDS.intersection(pending) and not (a.adapter_dir / "adapter_config.json").is_file():
            raise ValueError(f"Adapter config not found in {a.adapter_dir}")
        meta = make_metadata(a, prices, hashes)
        if reused:
            source = json.loads((a.reuse / "run.json").read_bytes())
            meta["reused"] = {n: (source.get("reused", {}).get(n) or {
                "started_at": source["started_at"], "hardware": source["hardware"],
                "python": source["python"], "model_dir": source["model_dir"],
                "adapter_dir": source["adapter_dir"],
            }) for n in reused}
        output = a.output or ROOT / ".local-eval" / datetime.now().strftime("benchmark-%Y%m%d-%H%M%S-%f")
        output.mkdir(parents=True, exist_ok=False)
        meta["measurement_order"] = pending
        (output / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Output: {output.resolve()}", flush=True)

        for file in previous_files:
            shutil.copyfile(file, output / file.name)

        gpu_ran = False
        for name in pending:
            if name in PROVIDERS:
                router = ApiRouter(name, prices[name]["model"], os.environ[PROVIDERS[name][1]], a.timeout)
                measure(router, datasets, output, name, 0)
                continue
            if name in GPU_BACKENDS and gpu_ran:
                time.sleep(a.gpu_pause)
            cmd = [sys.executable, "-X", "utf8", "-u", __file__, "--worker", "--backends", name,
                   "--model-dir", str(a.model_dir), "--adapter-dir", str(a.adapter_dir),
                   "--warmup", str(a.warmup), "--output", str(output), "--cases", *map(str, a.cases)]
            if a.limit is not None:
                cmd.extend(("--limit", str(a.limit)))
            subprocess.run(cmd, check=True)
            gpu_ran = gpu_ran or name in GPU_BACKENDS

        results = write_report(output, datasets, meta)
        return 2 if any(row["errors"] == row["n"] for row in results) else 0
    except (KeyError, OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"Benchmark failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
