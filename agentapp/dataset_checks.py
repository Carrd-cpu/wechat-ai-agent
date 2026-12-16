"""Deterministic dataset quality / leakage checks for routing data.

Usage from tests:
    from agentapp.dataset_checks import validate_datasets
    report = validate_datasets({"train": Path(...), "dev": Path(...), "test": Path(...)})
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ALLOWED_SKILLS = (None, "order-query", "after-sales", "product-consult", "human-handoff")
V2_REQUIRED = (
    "id",
    "category",
    "template_group",
    "input",
    "expected_skill",
    "expected_need_clarify",
    "review_status",
)
V2_ALLOWED = set(V2_REQUIRED) | {
    "last_order_no",
    "expected_order_no",
    "notes",
    "source",
    "author",
}
REVIEW_STATUSES = ("pending", "reviewed", "adjudicated")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$")
ORDER_RE = re.compile(r"[A-Za-z]{2}\d{9,}")
ORDER_UPPER_RE = re.compile(r"^[A-Z]{2}\d{9,}$")
NORMALIZE_RE = re.compile(r"[\s，。！？、,.!?：:；;\"'“”‘’（）()\[\]【】《》<>]")


def normalize_text(text: str) -> str:
    return NORMALIZE_RE.sub("", str(text)).lower()


def char_bigrams(text: str) -> frozenset[str]:
    normalized = normalize_text(text)
    if not normalized:
        return frozenset()
    if len(normalized) == 1:
        return frozenset([normalized])
    return frozenset(normalized[i : i + 2] for i in range(len(normalized) - 1))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _explicit_order_nos(text: str) -> list[str]:
    return [match.group(0).upper() for match in ORDER_RE.finditer(text or "")]


def validate_v2_row(row: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(row, dict):
        return ["row must be a JSON object"]
    missing = [field for field in V2_REQUIRED if field not in row]
    if missing:
        errors.append(f"missing required fields: {', '.join(missing)}")
    unknown = set(row) - V2_ALLOWED
    if unknown:
        errors.append(f"unknown fields: {', '.join(sorted(unknown))}")

    for field in ("id", "category", "template_group", "input"):
        if field in row and (not isinstance(row[field], str) or not row[field].strip()):
            errors.append(f"{field} must be a non-empty string")
    if isinstance(row.get("id"), str) and not ID_RE.match(row["id"]):
        errors.append("id must match ^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$")
    if row.get("category") is not None and not isinstance(row.get("category"), str):
        errors.append("category must be a string")
    if "notes" in row and not isinstance(row["notes"], str):
        errors.append("notes must be a string")
    if "source" in row and not isinstance(row["source"], str):
        errors.append("source must be a string")
    if "author" in row and not isinstance(row["author"], str):
        errors.append("author must be a string")

    skill = row.get("expected_skill")
    if skill not in ALLOWED_SKILLS:
        errors.append(f"expected_skill must be one of {ALLOWED_SKILLS}, got {skill!r}")

    if "expected_need_clarify" in row and not isinstance(row["expected_need_clarify"], bool):
        errors.append("expected_need_clarify must be a boolean")
    if "review_status" in row and row["review_status"] not in REVIEW_STATUSES:
        errors.append(f"review_status must be one of {REVIEW_STATUSES}")

    last_order = row.get("last_order_no")
    if last_order is not None:
        if not isinstance(last_order, str) or not ORDER_RE.fullmatch(last_order):
            errors.append("last_order_no must match [A-Za-z]{2}[0-9]{9,} or be null")

    expected_order = row.get("expected_order_no")
    input_text = row.get("input") if isinstance(row.get("input"), str) else ""
    explicit_orders = _explicit_order_nos(input_text)
    if expected_order is not None:
        if not isinstance(expected_order, str) or not ORDER_UPPER_RE.match(expected_order):
            errors.append("expected_order_no must be uppercase ^[A-Z]{2}[0-9]{9,}$ or null")
        elif not explicit_orders:
            errors.append("expected_order_no is set but input contains no explicit order number")
        elif expected_order not in explicit_orders:
            errors.append(f"expected_order_no {expected_order} does not match input order numbers {explicit_orders}")

    if isinstance(skill, str) and skill in ALLOWED_SKILLS:
        if skill != "order-query" and expected_order is not None:
            errors.append(f"expected_order_no must be null when expected_skill is {skill}")
        if skill == "order-query" and expected_order is None and explicit_orders:
            errors.append(f"input contains explicit order number {explicit_orders} but expected_order_no is null")
    return errors


def validate_v1_row(row: dict) -> list[str]:
    """Compatibility validation for eval/test-set-v1.jsonl (pre-v2 test format)."""
    errors: list[str] = []
    if not isinstance(row, dict):
        return ["row must be a JSON object"]
    for field in ("id", "input", "expected_skill"):
        if field not in row:
            errors.append(f"missing required v1 field: {field}")
    if not isinstance(row.get("input"), str) or not row["input"].strip():
        errors.append("input must be a non-empty string")
    if isinstance(row.get("id"), str) and not ID_RE.match(row["id"]):
        errors.append("id must match ^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$")
    skill = row.get("expected_skill")
    if skill not in ALLOWED_SKILLS:
        errors.append(f"expected_skill must be one of {ALLOWED_SKILLS}, got {skill!r}")
    last_order = row.get("last_order_no")
    if last_order is not None and (not isinstance(last_order, str) or not ORDER_RE.fullmatch(last_order)):
        errors.append("last_order_no must match [A-Za-z]{2}[0-9]{9,} or be null")
    expected_order = row.get("expected_order_no")
    input_text = row.get("input") if isinstance(row.get("input"), str) else ""
    explicit_orders = _explicit_order_nos(input_text)
    if expected_order is not None:
        if not isinstance(expected_order, str) or not ORDER_UPPER_RE.match(expected_order):
            errors.append("expected_order_no must be uppercase ^[A-Z]{2}[0-9]{9,}$ or null")
        elif not explicit_orders or expected_order not in explicit_orders:
            errors.append("expected_order_no does not match an explicit order number in input")
    if isinstance(skill, str) and skill in ALLOWED_SKILLS:
        if skill != "order-query" and expected_order is not None:
            errors.append("expected_order_no must be null for non order-query skills")
        if skill == "order-query" and expected_order is None and explicit_orders:
            errors.append(f"input contains explicit order number {explicit_orders} but expected_order_no is null")
    return errors


def validate_legacy_row(row: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(row, dict):
        return ["row must be a JSON object"]
    for field in ("id", "input", "output"):
        if field not in row:
            errors.append(f"missing required legacy field: {field}")
    if not isinstance(row.get("input"), str) or not row["input"].strip():
        errors.append("input must be a non-empty string")
    output = row.get("output")
    if not isinstance(output, dict):
        errors.append("output must be an object")
        return errors
    for field in ("skill", "order_no", "need_clarify"):
        if field not in output:
            errors.append(f"output missing field: {field}")
    skill = output.get("skill")
    order_no = output.get("order_no")
    if skill not in ALLOWED_SKILLS:
        errors.append(f"output.skill invalid: {skill!r}")
    if not isinstance(output.get("need_clarify"), bool):
        errors.append("output.need_clarify must be boolean")
    if order_no is not None and (not isinstance(order_no, str) or not ORDER_UPPER_RE.match(order_no)):
        errors.append("output.order_no must be uppercase order number or null")
    input_text = row.get("input") if isinstance(row.get("input"), str) else ""
    explicit_orders = _explicit_order_nos(input_text)
    if isinstance(skill, str) and skill in ALLOWED_SKILLS:
        if skill != "order-query" and order_no is not None:
            errors.append(f"output.order_no must be null when skill is {skill}")
        if skill == "order-query":
            if order_no is not None and order_no not in explicit_orders:
                errors.append("output.order_no does not match input order numbers")
            if order_no is None and explicit_orders:
                errors.append("input has explicit order number but output.order_no is null")
    return errors


def _read_records(split: str, path: Path, errors: list[str], warnings: list[str]) -> list[dict]:
    if not path.is_file():
        errors.append(f"{split}: file not found: {path}")
        return []
    records: list[dict] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as exc:
            errors.append(f"{split}:{line_no}: invalid JSON: {exc}")
            continue
        is_legacy = "output" in row and "expected_skill" not in row
        is_v1 = (
            "expected_skill" in row
            and not ({"template_group", "expected_need_clarify", "review_status"} & set(row))
        )
        if is_legacy:
            row_errors = validate_legacy_row(row)
            fmt = "legacy"
            output = row.get("output") if isinstance(row.get("output"), dict) else {}
            skill = output.get("skill")
            order_no = output.get("order_no")
            need_clarify = output.get("need_clarify")
            review_status = None
            template_group = row.get("template_group")
        elif is_v1:
            row_errors = validate_v1_row(row)
            fmt = "v1"
            skill = row.get("expected_skill")
            order_no = row.get("expected_order_no")
            need_clarify = row.get("expected_need_clarify")
            review_status = row.get("review_status")
            template_group = row.get("template_group")
        else:
            row_errors = validate_v2_row(row)
            fmt = "v2"
            skill = row.get("expected_skill")
            order_no = row.get("expected_order_no")
            need_clarify = row.get("expected_need_clarify")
            review_status = row.get("review_status")
            template_group = row.get("template_group")
        errors.extend(f"{split}:{line_no}: {error}" for error in row_errors)
        input_text = row.get("input") if isinstance(row.get("input"), str) else ""
        records.append({
            "split": split,
            "path": str(path),
            "line_no": line_no,
            "id": row.get("id"),
            "input": input_text,
            "normalized": normalize_text(input_text),
            "last_order_no": row.get("last_order_no"),
            "skill": skill,
            "order_no": order_no,
            "need_clarify": need_clarify,
            "template_group": template_group,
            "review_status": review_status,
            "format": fmt,
        })
        if fmt == "legacy" and split in ("train", "dev") and not template_group:
            # Not an error for the existing generated data, but record the limitation.
            if not any("without template_group" in w for w in warnings):
                warnings.append(
                    f"{split}: legacy rows without template_group; template-group leak check only covers rows that have it"
                )
    return records


def validate_datasets(datasets: dict[str, Path | str], similarity_threshold: float = 0.8) -> dict:
    """Validate dataset files and detect duplicates / leakage across splits."""
    errors: list[str] = []
    warnings: list[str] = []
    hashes: dict[str, str] = {}
    records: list[dict] = []
    stats: dict[str, dict] = {}

    for split, path_value in datasets.items():
        path = Path(path_value)
        if path.is_file():
            hashes[split] = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            hashes[split] = ""
        split_records = _read_records(split, path, errors, warnings)
        records.extend(split_records)
        skills = Counter("null" if rec["skill"] is None else str(rec["skill"]) for rec in split_records)
        stats[split] = {
            "rows": len(split_records),
            "format": sorted({rec["format"] for rec in split_records}),
            "pending_review": sum(1 for rec in split_records if rec["review_status"] == "pending"),
            "skill_counts": dict(sorted(skills.items())),
            "sha256": hashes[split],
        }
        if split == "test":
            pending = stats[split]["pending_review"]
            if pending:
                warnings.append(f"test: {pending} rows are still pending human review (draft dataset)")

    # Duplicate IDs across all files.
    by_id: dict[object, list[dict]] = defaultdict(list)
    for rec in records:
        by_id[rec["id"]].append(rec)
    duplicate_ids = []
    for rec_id, recs in by_id.items():
        if len(recs) > 1:
            duplicate_ids.append({"id": rec_id, "locations": [(r["split"], r["line_no"]) for r in recs]})
            errors.append(f"duplicate id {rec_id!r}: {[(r['split'], r['line_no']) for r in recs]}")

    # Exact duplicates include context (last_order_no); same input with different
    # context inside one split is allowed but reported as a warning.
    by_exact: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for rec in records:
        if rec["normalized"]:
            context_key = normalize_text(rec["last_order_no"] or "")
            by_exact[(rec["normalized"], context_key)].append(rec)
    exact_duplicates = []
    for (normalized, context_key), recs in by_exact.items():
        if len(recs) > 1:
            exact_duplicates.append({
                "normalized": normalized,
                "last_order_no": context_key,
                "locations": [(r["split"], r["id"], r["line_no"]) for r in recs],
            })
            errors.append(
                "duplicate normalized input+context across records: "
                + ", ".join(f"{r['split']}:{r['id']}" for r in recs)
            )

    # The same input text must not occur in more than one split, even when the
    # last_order_no context differs (that would be template/sentence leakage).
    by_normalized: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        if rec["normalized"]:
            by_normalized[rec["normalized"]].append(rec)
    for normalized, recs in by_normalized.items():
        splits = sorted({r["split"] for r in recs})
        if len(splits) > 1:
            errors.append(
                f"same normalized input appears in multiple splits {splits}: "
                + ", ".join(f"{r['split']}:{r['id']}" for r in recs)
            )
        elif len(recs) > 1:
            contexts = sorted({normalize_text(r["last_order_no"] or "") for r in recs})
            if len(contexts) > 1:
                warnings.append(
                    f"{splits[0]}: same input repeated with different last_order_no contexts: "
                    + ", ".join(r["id"] for r in recs)
                )

    # Same template_group in more than one split.
    group_splits: dict[str, set[str]] = defaultdict(set)
    group_records: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        if rec["template_group"]:
            group_splits[str(rec["template_group"])].add(rec["split"])
            group_records[str(rec["template_group"])].append(rec)
    template_group_leaks = []
    for group, splits in group_splits.items():
        if len(splits) > 1:
            locations = [(r["split"], r["id"]) for r in group_records[group]]
            template_group_leaks.append({"template_group": group, "locations": locations})
            errors.append(f"template_group {group!r} appears in multiple splits: {sorted(splits)}")

    # Near-duplicate text across different splits.
    similar_pairs = []
    bigrams = {idx: char_bigrams(rec["input"]) for idx, rec in enumerate(records)}
    for i, j in itertools.combinations(range(len(records)), 2):
        a, b = records[i], records[j]
        if a["split"] == b["split"]:
            continue
        similarity = jaccard(bigrams[i], bigrams[j])
        if similarity >= similarity_threshold:
            pair = {
                "split_a": a["split"],
                "id_a": a["id"],
                "input_a": a["input"],
                "split_b": b["split"],
                "id_b": b["id"],
                "input_b": b["input"],
                "similarity": round(similarity, 4),
            }
            similar_pairs.append(pair)
            errors.append(
                f"near-duplicate across splits (Jaccard {similarity:.2f} >= {similarity_threshold}): "
                f"{a['split']}:{a['id']} <-> {b['split']}:{b['id']}"
            )
    similar_pairs.sort(key=lambda item: item["similarity"], reverse=True)

    return {
        "similarity_threshold": similarity_threshold,
        "stats": stats,
        "hashes": hashes,
        "errors": errors,
        "warnings": warnings,
        "duplicate_ids": duplicate_ids,
        "exact_duplicates": exact_duplicates,
        "template_group_leaks": template_group_leaks,
        "similar_pairs": similar_pairs,
        "ok": not errors,
    }
