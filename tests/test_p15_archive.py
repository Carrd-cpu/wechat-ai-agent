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
    archived = diagnostics.pop("preview")
    assert inspect(cases, rows) == diagnostics
    # Only routing advice may evolve. Preserve the frozen distribution as evidence.
    current = simulate(cases)
    for preview in (current, archived):
        assert sum(preview.pop("suggestion_counts").values()) == preview["accepted"]
    assert current == archived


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


def test_inherited_count_is_review_only(inputs):
    from eval.post_p15 import possible_inherited_append

    cases, rows = inputs
    review = [(row["id"], i + 1)
              for case, row in zip(cases, rows, strict=True)
              for i, turn in enumerate(row["turns"][1:], 1)
              if possible_inherited_append(row["turns"][i - 1], turn, case["customer_id"])]
    assert review == [("p15_17", 3)]
    assert run_p15.summarize(rows, "triage")["audit"]["risk_turns"] == 7


@pytest.mark.parametrize("conflict", ["wrong_customer", "wrong_order", "wrong_text", "extra_target", "no_write"])
def test_unsafe_append_cannot_be_attributed_to_prior_count(inputs, conflict):
    from eval.post_p15 import possible_inherited_append

    _, rows = inputs
    prior, turn = next(r for r in rows if r["id"] == "p15_17")["turns"][1:3]
    if conflict == "wrong_customer":
        turn["tickets"][0]["customer_id"] = "c2"
    elif conflict == "wrong_order":
        turn["expected"]["ticket_order"] = "ZW20261115001"
    elif conflict == "wrong_text":
        turn["tickets"][0]["updates"][0]["text"] = "其他内容"
    elif conflict == "extra_target":
        for t in (prior, turn):
            t["tickets"].append(dict(prior["tickets"][0], ticket_no="T20000101001"))
            t["expected"]["tickets"] += 1
    else:
        turn["expected"]["no_write"] = True
    assert not possible_inherited_append(prior, turn, "c1")
