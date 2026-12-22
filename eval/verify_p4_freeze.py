"""Verify P4 candidate freeze manifest and sealed blind-set hashes."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FREEZE = ROOT / "eval/p4-candidate-freeze.json"
BLIND_MANIFESTS = (
    ROOT / "eval/p4-blind-set-v1.manifest.json",
    ROOT / "eval/p4-blind-tenant-v1.manifest.json",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_items(items, errors, skip_model=False, model=False):
    for item in items:
        path = Path(item["path"])
        if model and skip_model:
            continue
        if not path.is_absolute():
            path = ROOT / path
        if not path.is_file():
            errors.append(f"missing: {item['path']}")
            continue
        if path.stat().st_size != item["bytes"]:
            errors.append(f"size mismatch: {item['path']}")
        elif sha256(path) != item["sha256"]:
            errors.append(f"sha256 mismatch: {item['path']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-model", action="store_true", help="skip hashing the local base model files")
    args = parser.parse_args()
    errors: list[str] = []
    freeze = json.loads(FREEZE.read_text(encoding="utf-8"))
    verify_items(freeze["artifacts"], errors)
    verify_items(freeze["model_artifacts"]["base_model_files"], errors, args.skip_model, model=True)
    for name, info in freeze["frozen_sets"].items():
        path = ROOT / f"eval/{name}.jsonl"
        actual = sha256(path)
        rows = sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
        if actual != info["expected"]:
            errors.append(f"frozen set mismatch: {name}")
        if rows != info["rows"]:
            errors.append(f"frozen set rows mismatch: {name}")
    verified_blind = []
    for manifest_path in BLIND_MANIFESTS:
        if not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        target = ROOT / manifest["file"]
        if not target.is_file():
            errors.append(f"missing blind set: {manifest['file']}")
            continue
        actual = sha256(target)
        rows = sum(1 for line in target.read_text(encoding="utf-8").splitlines() if line.strip())
        if actual != manifest["sha256"]:
            errors.append(f"blind set sha256 mismatch: {manifest['file']}")
        if rows != manifest["rows"]:
            errors.append(f"blind set rows mismatch: {manifest['file']}")
        verified_blind.append({"name": manifest["name"], "rows": rows, "ok": actual == manifest["sha256"] and rows == manifest["rows"]})
    print(json.dumps({
        "candidate_commit": freeze["candidate"]["commit"],
        "artifacts_checked": len(freeze["artifacts"]),
        "model_files_checked": 0 if args.skip_model else len(freeze["model_artifacts"]["base_model_files"]),
        "frozen_sets": {name: info["rows"] for name, info in freeze["frozen_sets"].items()},
        "blind_sets": verified_blind,
        "errors": errors,
    }, ensure_ascii=False, indent=2))
    raise SystemExit(1 if errors else 0)


if __name__ == "__main__":
    main()
