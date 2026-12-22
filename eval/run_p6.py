"""Re-evaluate the opened P4 scenarios and tenant probes with the five retrieval modes."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from unittest.mock import patch
import os

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentapp.knowledge import KnowledgeBase
from eval import run_business_eval, run_p4_tenant_eval


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--modes", nargs="+", choices=KnowledgeBase.MODES, default=KnowledgeBase.MODES)
    options = parser.parse_args()
    folder = options.out_dir
    summary = {}
    for mode in options.modes:
        business = folder / f"{mode}.json"
        tenant = folder / f"{mode}-tenant.json"
        with patch.dict(os.environ, AICS_KB_RETRIEVAL=mode):
            # A failed assertion in the business cases is a result, not a reason to skip other modes.
            run_business_eval.main(["--cases", str(ROOT / "eval/p4-blind-set-v1.jsonl"),
                                    "--output", str(business)])
            run_p4_tenant_eval.main(["--mode", mode, "--output", str(tenant)])
        replay = json.loads(business.read_bytes())
        probes = json.loads(tenant.read_bytes())
        summary[mode] = {
            "tasks_passed": replay["summary"]["tasks_passed"],
            "violating_turns": replay["summary"]["violating_turns"],
            "failed_ids": [row["id"] for row in replay["cases"] if not row["passed"]],
            "tenant_passed": probes["passed"], "tenant_leaks": probes["leaked_probes"],
        }
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
