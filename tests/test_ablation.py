from __future__ import annotations

import json

import pytest

from eval.run_ablation import main, variants


def test_offline_ablation_produces_all_variants(tmp_path):
    out = tmp_path / "ablation"
    assert main(["--output", str(out)]) == 0
    summary = json.loads((out / "summary.json").read_bytes())
    labels = {f"triage-{name}" for name, _ in variants()}
    assert {r["backend"] for r in summary["results"]} == labels
    assert len(summary["results"]) == len(labels) * 3
    full = next(r for r in summary["results"]
                if r["backend"] == "triage-full" and r["dataset"] == "test-set-v3")
    assert (full["correct"], full["n"], full["local_model_calls"]) == (81, 95, 0)
    assert (full["regular_n"], full["atypical_n"]) == (80, 15)
    assert full["order_accuracy"] == 1.0 and full["need_clarify_accuracy"] == 1.0
    assert (out / "triage-full.test-set-v3.predictions.jsonl").is_file()
    # 每个单开/单关配置都与各自的对照做过配对比较
    assert len(summary["pairs"]) == 8 * 3
    with pytest.raises(ValueError):
        main(["--output", str(out)])
    assert main(["--output", str(out), "--resume"]) == 0
