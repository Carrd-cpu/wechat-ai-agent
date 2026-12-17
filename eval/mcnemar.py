"""Paired McNemar exact test between two eval runs on the same case set.

Both `--a` and `--b` must be `eval/results/*.predictions.jsonl` produced by
run_eval.py against the same `--cases` file; rows are matched by `id`, so a
mismatched pair is a usage error rather than a quiet wrong p-value.

`skill` compares predicted_skill, `clarify` compares need_clarify_ok.

Usage:
  python eval/mcnemar.py --a qwen_lora_v5_final_v3 --b qwen_lora_v6_final_v3
  python eval/mcnemar.py --a ... --b ... --field clarify --show
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"


def exact_mcnemar_p(b: int, c: int) -> float:
    """Two-sided exact binomial on the discordant pairs under H0: p=0.5."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2.0 ** n)
    return min(1.0, 2.0 * tail)


def load(name: str) -> dict[str, dict]:
    path = Path(name)
    if not path.is_file():
        path = RESULTS / (name if name.endswith(".jsonl") else f"{name}.predictions.jsonl")
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            rows[rec["id"]] = rec
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--field", choices=["skill", "clarify"], default="skill")
    ap.add_argument("--show", action="store_true", help="print discordant cases")
    args = ap.parse_args()

    a, b = load(args.a), load(args.b)
    shared = sorted(set(a) & set(b))
    if not shared or set(a) != set(b):
        print(f"case ids differ: only_a={len(set(a) - set(b))} only_b={len(set(b) - set(a))} shared={len(shared)}")
    if not shared:
        return 1

    key = "skill_ok" if args.field == "skill" else "need_clarify_ok"
    ok_a = sum(1 for i in shared if a[i][key])
    ok_b = sum(1 for i in shared if b[i][key])
    b_only = [i for i in shared if a[i][key] and not b[i][key]]
    c_only = [i for i in shared if not a[i][key] and b[i][key]]
    p = exact_mcnemar_p(len(b_only), len(c_only))

    print(f"{Path(args.a).stem} vs {Path(args.b).stem}  field={args.field}  n={len(shared)}")
    print(f"  correct: {ok_a} vs {ok_b}")
    print(f"  discordant: a-only {len(b_only)} / b-only {len(c_only)}   exact p = {p:.3g}")
    if args.show:
        for label, ids in ((f"{Path(args.a).stem} won", b_only), (f"{Path(args.b).stem} won", c_only)):
            for i in ids:
                print(f"  [{label}] {i} ({a[i]['category']}) {a[i]['input']!r} "
                      f"exp={a[i]['expected_skill']} "
                      f"{Path(args.a).stem.split('_')[-2]}->{a[i]['predicted_skill']} "
                      f"{Path(args.b).stem.split('_')[-2]}->{b[i]['predicted_skill']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
