"""Validate routing datasets and check for cross-split leakage.

Example:
    python eval/validate_dataset.py \
      --train training/data/routing_train.jsonl \
      --dev training/data/routing_val.jsonl \
      --test eval/cases_v2_draft.jsonl
Exit code is non-zero when errors are found.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.dataset_checks import validate_datasets  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate routing JSONL and check leakage")
    parser.add_argument("--test", required=True, help="Test JSONL (v2 format)")
    parser.add_argument("--train", default=None, help="Train JSONL (legacy or v2)")
    parser.add_argument("--dev", default=None, help="Dev JSONL (legacy or v2)")
    parser.add_argument(
        "--extra",
        action="append",
        default=[],
        help="Additional JSONL to check for overlap/leakage (repeatable, e.g. old test or v2 draft)",
    )
    parser.add_argument("--similarity-threshold", type=float, default=0.8)
    parser.add_argument("--json-out", default=None, help="Optional path to write the full report")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    datasets: dict[str, Path] = {"test": Path(args.test)}
    if args.train:
        datasets["train"] = Path(args.train)
    if args.dev:
        datasets["dev"] = Path(args.dev)
    for index, extra in enumerate(args.extra, 1):
        datasets[f"extra{index}:{Path(extra).stem}"] = Path(extra)
    report = validate_datasets(datasets, similarity_threshold=args.similarity_threshold)

    print("Dataset summary:")
    for split, stats in report["stats"].items():
        print(f"- {split}: rows={stats['rows']}, format={stats['format']}, pending_review={stats['pending_review']}")
        print(f"  skills={stats['skill_counts']}")
        print(f"  sha256={stats['sha256']}")
    print(f"\nSimilarity threshold: {args.similarity_threshold}")
    print(f"Errors: {len(report['errors'])}")
    for error in report["errors"]:
        print(f"  [ERROR] {error}")
    print(f"Warnings: {len(report['warnings'])}")
    for warning in report["warnings"]:
        print(f"  [WARN] {warning}")
    if report["similar_pairs"]:
        print("Top cross-split similar pairs:")
        for pair in report["similar_pairs"][:10]:
            print(
                f"  {pair['similarity']:.2f}  {pair['split_a']}:{pair['id_a']} "
                f"<-> {pair['split_b']}:{pair['id_b']}  ({pair['input_a']} | {pair['input_b']})"
            )
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Report written to {out_path}")
    print("\nRESULT:", "PASS" if report["ok"] else "FAIL")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
