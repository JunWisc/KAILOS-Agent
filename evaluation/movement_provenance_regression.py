from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

# Project root:
# <project_root>/research/evaluation/movement_provenance_regression.py
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kailos.agents.task.personal_task_agent_service import (
    _movement_tracking_available,
)


CASES = [
    {
        "case": "contradictory_anchor",
        "expected": False,
        "context": {
            "is_stale": False,
            "context_source": "positioning_server",
            "is_local_anchor": True,
            "live_positioning": True,
            "localization_lifecycle": {
                "capabilities": {"movement_tracking": True}
            },
        },
    },
    {
        "case": "contradictory_nonlive",
        "expected": False,
        "context": {
            "is_stale": False,
            "context_source": "positioning_server",
            "is_local_anchor": False,
            "live_positioning": False,
            "localization_lifecycle": {
                "capabilities": {"movement_tracking": True}
            },
        },
    },
    {
        "case": "normal_live_pdr",
        "expected": True,
        "context": {
            "is_stale": False,
            "context_source": "positioning_server",
            "is_local_anchor": False,
            "live_positioning": True,
            "localization_lifecycle": {
                "capabilities": {"movement_tracking": True}
            },
        },
    },
]


def run_cases():
    rows = []

    for item in CASES:
        actual = bool(_movement_tracking_available(item["context"]))
        expected = bool(item["expected"])

        rows.append(
            {
                "case": item["case"],
                "expected": expected,
                "actual": actual,
                "passed": actual == expected,
            }
        )

    passed = sum(1 for row in rows if row["passed"])

    return {
        "regression": "movement_provenance_consistency",
        "scope": "post_hoc_robustness_check",
        "case_count": len(rows),
        "passed": passed,
        "failed": len(rows) - passed,
        "cases": rows,
    }


def save_outputs(summary, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    json_path = output_dir / "movement_provenance_regression_summary.json"
    csv_path = output_dir / "movement_provenance_regression_cases.csv"

    with json_path.open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["case", "expected", "actual", "passed"],
        )
        writer.writeheader()
        writer.writerows(summary["cases"])


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Post-hoc regression for movement provenance consistency."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional directory for JSON/CSV regression outputs.",
    )
    args = parser.parse_args()

    summary = run_cases()

    if args.output_dir is not None:
        save_outputs(summary, args.output_dir)

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
