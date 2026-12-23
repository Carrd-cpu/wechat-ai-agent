"""Tests use archived synthetic rows only and never start a fresh blind trial."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from eval import run_p15
from eval.p15_checks import inspect, simulate

RESULTS = Path(__file__).resolve().parents[1] / "eval/results"


@pytest.fixture
def inputs():
    cases = list(map(json.loads, run_p15.CASES.read_bytes().splitlines()))
    rows = list(map(json.loads, run_p15.RAW.read_bytes().splitlines()))
    return cases, rows


def test_raw_archive_and_post_trial_diagnostics(inputs):
    cases, rows = inputs
    report = json.loads(run_p15.SUMMARY.read_bytes())
    assert run_p15.digest(run_p15.RAW) == report["raw_sha256_lf"]
    for case, row in zip(cases, rows, strict=True):
        run_p15.validate(row, case)
    assert run_p15.summarize(rows, "triage") == report["metrics"]
    diagnostics = json.loads((RESULTS / "post-p15-checks.json").read_bytes())
    assert {**inspect(cases, rows), "preview": simulate(cases)} == diagnostics


def test_changed_tool_trace_fails_validation(inputs):
    cases, rows = inputs
    rows[0]["turns"][0]["tool_calls"].append({"name": "unexpected"})
    with pytest.raises(ValueError, match="Inconsistent"):
        run_p15.validate(rows[0], cases[0])


@pytest.mark.parametrize("existing", ["summary.json", "turns.jsonl"])
def test_archive_cannot_be_overwritten(tmp_path, monkeypatch, existing):
    for key, name in (("RAW", "turns.jsonl"), ("SUMMARY", "summary.json")):
        monkeypatch.setattr(run_p15, key, tmp_path / name)
    monkeypatch.setattr(run_p15, "OUT", tmp_path)
    run = Mock(side_effect=AssertionError("Must never execute"))
    monkeypatch.setattr(run_p15, "run_case", run)
    marker = tmp_path / existing
    marker.write_bytes(b"archive")
    with pytest.raises(FileExistsError):
        run_p15.run_once([{}])
    assert marker.read_bytes() == b"archive"
    run.assert_not_called()
