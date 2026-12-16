from __future__ import annotations

import hashlib
import json
from pathlib import Path

from agentapp.dataset_checks import validate_datasets

ROOT = Path(__file__).resolve().parents[1]


def _write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    return path


def _legacy(row_id: str = "tr1", text: str = "你好", skill=None, order_no=None, last_order_no=None) -> dict:
    return {
        "id": row_id,
        "category": "general",
        "input": text,
        "last_order_no": last_order_no,
        "output": {"skill": skill, "order_no": order_no, "need_clarify": False},
    }


def _v2(**overrides) -> dict:
    row = {
        "id": "v2_001",
        "category": "order",
        "template_group": "group_test",
        "input": "帮我查订单 ZW20261115001",
        "last_order_no": None,
        "expected_skill": "order-query",
        "expected_order_no": "ZW20261115001",
        "expected_need_clarify": False,
        "notes": "",
        "source": "unit_test",
        "author": "test",
        "review_status": "reviewed",
    }
    row.update(overrides)
    return row


def test_valid_v2_and_legacy_pass(tmp_path):
    train = _write_jsonl(tmp_path / "train.jsonl", [_legacy()])
    dev = _write_jsonl(
        tmp_path / "dev.jsonl",
        [_legacy("val1", "系统报错了", "after-sales")],
    )
    test = _write_jsonl(tmp_path / "test.jsonl", [_v2()])
    report = validate_datasets({"train": train, "dev": dev, "test": test})
    assert report["ok"], report["errors"]


def test_duplicate_input_between_splits_is_error(tmp_path):
    train = _write_jsonl(tmp_path / "train.jsonl", [_legacy(text="你好")])
    test = _write_jsonl(tmp_path / "test.jsonl", [_v2(id="v2_001", input="你 好", expected_skill=None, expected_order_no=None, template_group="g2")])
    report = validate_datasets({"train": train, "test": test})
    assert not report["ok"]
    assert any("duplicate normalized input+context" in error for error in report["errors"])


def test_template_group_leak_is_error(tmp_path):
    train = _write_jsonl(tmp_path / "train.jsonl", [_v2(id="tr1", input="我的订单怎么还没到", expected_order_no=None, template_group="shared_group")])
    test = _write_jsonl(tmp_path / "test.jsonl", [_v2(id="te1", input="系统打不开了", expected_skill="after-sales", expected_order_no=None, template_group="shared_group")])
    report = validate_datasets({"train": train, "test": test})
    assert not report["ok"]
    assert any("template_group" in error and "multiple splits" in error for error in report["errors"])


def test_near_duplicate_between_splits_is_detected(tmp_path):
    train = _write_jsonl(tmp_path / "train.jsonl", [_legacy(text="系统登录之后一直提示报错信息")])
    test = _write_jsonl(
        tmp_path / "test.jsonl",
        [_v2(id="te1", input="系统登录之后一直提示报错信息啊", expected_skill="after-sales", expected_order_no=None, template_group="g2")],
    )
    report = validate_datasets({"train": train, "test": test}, similarity_threshold=0.8)
    assert not report["ok"]
    assert report["similar_pairs"]
    assert report["similar_pairs"][0]["similarity"] >= 0.8


def test_order_no_consistency_rules(tmp_path):
    bad_null = _write_jsonl(
        tmp_path / "test_null.jsonl",
        [_v2(id="te1", input="订单 ZW20261115001 查一下", expected_order_no=None)],
    )
    report = validate_datasets({"test": bad_null})
    assert not report["ok"]
    assert any("explicit order number" in error for error in report["errors"])

    bad_mismatch = _write_jsonl(
        tmp_path / "test_mismatch.jsonl",
        [_v2(id="te1", input="订单 ZW20261115001 查一下", expected_order_no="ZW20261115002")],
    )
    report = validate_datasets({"test": bad_mismatch})
    assert not report["ok"]
    assert any("does not match" in error for error in report["errors"])

    bad_skill = _write_jsonl(
        tmp_path / "test_skill.jsonl",
        [_v2(id="te1", input="系统报错了", expected_skill="after-sales", expected_order_no="ZW20261115001")],
    )
    report = validate_datasets({"test": bad_skill})
    assert not report["ok"]
    assert any("must be null" in error for error in report["errors"])


def test_invalid_label_and_unknown_field(tmp_path):
    test = _write_jsonl(
        tmp_path / "test.jsonl",
        [_v2(id="te1", expected_skill="refund", unexpected="field")],
    )
    report = validate_datasets({"test": test})
    assert not report["ok"]
    assert any("unknown fields" in error for error in report["errors"])
    assert any("expected_skill" in error for error in report["errors"])


def test_same_input_with_different_context_in_one_split_is_warning_only(tmp_path):
    rows = [
        _legacy("tr1", "那还要多久", "order-query", last_order_no="ZW20261115001"),
        _legacy("tr2", "那还要多久", "order-query", last_order_no="ZW20261118005"),
    ]
    train = _write_jsonl(tmp_path / "train.jsonl", rows)
    report = validate_datasets({"train": train})
    assert report["ok"], report["errors"]
    assert any("different last_order_no contexts" in warning for warning in report["warnings"])


def test_repository_draft_dataset_passes_validation():
    datasets = {
        "train": ROOT / "training" / "data" / "routing_train.jsonl",
        "dev": ROOT / "training" / "data" / "routing_val.jsonl",
        "test": ROOT / "eval" / "dev-set-v2.jsonl",
    }
    report = validate_datasets(datasets)
    assert report["ok"], report["errors"]
    assert report["stats"]["test"]["rows"] == 50
    assert report["stats"]["test"]["pending_review"] == 50


def test_v1_format_is_compatible(tmp_path):
    train = _write_jsonl(tmp_path / "v1.jsonl", [{
        "id": "o01",
        "category": "order",
        "input": "查一下订单 ZW20261115001",
        "expected_skill": "order-query",
        "expected_order_no": "ZW20261115001",
    }])
    test = _write_jsonl(tmp_path / "test.jsonl", [_v2()])
    report = validate_datasets({"train": train, "test": test})
    assert report["ok"], report["errors"]
    assert report["stats"]["train"]["format"] == ["v1"]


def test_repository_test_set_v3_is_clean_against_all_existing_sets():
    datasets = {
        "train": ROOT / "training" / "data" / "routing_train.jsonl",
        "dev": ROOT / "training" / "data" / "routing_val.jsonl",
        "test": ROOT / "eval" / "test-set-v3.jsonl",
        "extra1:dev-set-v2": ROOT / "eval" / "dev-set-v2.jsonl",
        "extra2:test-set-v1": ROOT / "eval" / "test-set-v1.jsonl",
    }
    report = validate_datasets(datasets)
    assert report["ok"], report["errors"]
    assert report["stats"]["test"]["rows"] == 95
    assert report["stats"]["test"]["pending_review"] == 0
    assert report["stats"]["extra2:test-set-v1"]["format"] == ["v1"]


def test_frozen_v3_manifest_matches_test_set():
    test_path = ROOT / "eval" / "test-set-v3.jsonl"
    manifest_path = ROOT / "eval" / "test-set-v3.manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in test_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert manifest["rows"] == len(rows) == 95
    assert manifest["review_status"] == "reviewed"
    assert manifest["sha256"] == hashlib.sha256(test_path.read_bytes()).hexdigest()
    assert all(row["review_status"] == "reviewed" for row in rows)
