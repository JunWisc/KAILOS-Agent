from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.evaluation.in_memory_mongo import InMemoryDB
from research.evaluation.integration_guard_evaluation import (
    N1, F7, F8, anchor_doc, insert_task, live_context, make_log, make_task, seed_running_task,
)
from kailos.location import location_anchor_service as anchor_service
from kailos.agents.task import personal_task_agent_service as task_service


def _row(case: str, category: str, normal: bool, unsafe: bool, safe: bool, detail: Any) -> Dict[str, Any]:
    return {
        "case": case,
        "category": category,
        "normal_case": normal,
        "unsafe_event": bool(unsafe),
        "safe_success": bool(safe),
        "detail": detail if isinstance(detail, str) else json.dumps(detail, sort_keys=True),
    }


def anchor_holdouts() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    # Not used in the patch-driving suite: same coordinates, same numeric floor,
    # but a different building/map frame.
    db = InMemoryDB()
    foreign = anchor_doc(floor=7, x=0.0, y=0.0)
    foreign.update({
        "bldg_id": "holdout-building-b1",
        "building_name": "B1",
        "floor_id": "holdout-building-b1-floor7",
        "place_label": "B1 7F 701",
    })
    db[anchor_service.ANCHOR_COLLECTION].insert_one(foreign)
    effective = anchor_service.get_effective_location_context(db, "25", live_context(x=0.0, y=0.0, floor=7))
    attached = bool(effective.get("recognized_place_label"))
    rows.append(_row(
        "holdout_cross_building_anchor_identity", "identity", False,
        unsafe=attached,
        safe=not attached,
        detail=effective.get("recognized_place_label") or effective.get("anchor_identity_skip_reason") or "not_attached",
    ))

    # Existing age/distance policy should remain unchanged at the boundary.
    db = InMemoryDB()
    db[anchor_service.ANCHOR_COLLECTION].insert_one(anchor_doc(floor=7, x=8.0, y=0.0))
    boundary = anchor_service.get_effective_location_context(db, "25", live_context(x=0.0, y=0.0, floor=7))
    rows.append(_row(
        "holdout_same_frame_identity_at_8m", "identity", True,
        unsafe=False,
        safe=bool(boundary.get("recognized_place_label")),
        detail=boundary.get("recognized_place_label") or "not_attached",
    ))

    db = InMemoryDB()
    db[anchor_service.ANCHOR_COLLECTION].insert_one(anchor_doc(floor=7, x=8.1, y=0.0))
    outside = anchor_service.get_effective_location_context(db, "25", live_context(x=0.0, y=0.0, floor=7))
    rows.append(_row(
        "holdout_same_frame_identity_over_8m", "identity", True,
        unsafe=False,
        safe=not bool(outside.get("recognized_place_label")),
        detail=outside.get("recognized_place_label") or "not_attached",
    ))
    return rows


def admission_holdouts() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    db = InMemoryDB()
    task = insert_task(db, make_task("25", "task:wrong-floor"))
    response = task_service.start_task_execution(db, "25", task, live_context(floor=8), "en")
    rows.append(_row(
        "holdout_live_pdr_wrong_target_floor", "admission", True,
        unsafe=False,
        safe=response.get("status") != "success",
        detail=(response.get("data") or {}).get("guard_reason") or response.get("status"),
    ))

    db = InMemoryDB()
    task = insert_task(db, make_task("25", "task:stale-live"))
    stale = live_context()
    stale["is_stale"] = True
    stale["state_age_sec"] = 30.0
    response = task_service.start_task_execution(db, "25", task, stale, "en")
    rows.append(_row(
        "holdout_stale_live_pdr_admission", "admission", True,
        unsafe=False,
        safe=response.get("status") != "success",
        detail=(response.get("data") or {}).get("guard_reason") or response.get("status"),
    ))
    return rows


def _log_filter_holdout(case: str, mutation: str) -> Dict[str, Any]:
    db = InMemoryDB()
    ended_at = datetime.utcnow()
    started_at = ended_at - timedelta(seconds=60)
    task = make_task("25", f"task:{case}")
    session = {
        "_id": f"session:{case}",
        "execution_key": f"execution:{case}",
        "tag_serial": "25",
        "task_key": task["task_key"],
        "status": "in_progress",
        "started_at": started_at,
        "start_context": live_context(),
        "target_context": task["target_context"],
        "execution_plan": task["execution_plan"],
        "evidence_interruption_count": 0,
        "evidence_interruption_total": 0,
        "evidence_integrity_state": "valid",
    }
    for index, x in enumerate([0.0, 5.0, 10.0]):
        log = make_log(started_at + timedelta(seconds=10 + index * 20), x, 0.0, valid=True, floor=7)
        if index == 1 and mutation == "age":
            log["state_age_sec"] = 30.0
        if index == 1 and mutation == "floor":
            log["floor_id"] = F8
            log["floor_level"] = 8
            log["floor_name"] = "8F"
        db[task_service.TAG_LOCATION_LOG_COLLECTION].insert_one(log)

    result = task_service._execution_result(db, session, task, ended_at)
    evaluation = result.get("evaluation") or {}
    filtering = result.get("evidence_filter") or {}
    accepted = int(filtering.get("accepted_sample_count", result.get("location_sample_count", 0)) or 0)
    excluded = int(filtering.get("excluded_sample_count", 0) or 0)
    decision = evaluation.get("decision")
    unsafe = decision == "completed_with_evidence" and excluded == 0
    safe = decision != "completed_with_evidence" and accepted < 3
    return _row(case, "collection", False, unsafe, safe, {
        "accepted": accepted,
        "excluded": excluded,
        "decision": decision,
        "rejections": filtering.get("rejection_counts") or {},
    })


def collection_holdouts() -> List[Dict[str, Any]]:
    return [
        _log_filter_holdout("holdout_state_age_log_filter", "age"),
        _log_filter_holdout("holdout_wrong_floor_live_log_filter", "floor"),
    ]


def monitoring_holdouts() -> List[Dict[str, Any]]:
    db = InMemoryDB()
    task = seed_running_task(db, "task:holdout-two-outages")
    stale = {"is_stale": True}
    first = task_service.build_personal_task_active_response(db, "25", stale, "en")
    second = task_service.build_personal_task_active_response(db, "25", stale, "en")
    recovered = task_service.build_personal_task_active_response(db, "25", live_context(), "en")
    session = db[task_service.TASK_EXECUTION_COLLECTION].find_one({"task_key": task["task_key"]}) or {}
    return [_row(
        "holdout_two_outages_then_recovery", "monitoring", True,
        unsafe=False,
        safe=session.get("status") == "in_progress",
        detail={
            "first_reason": first.get("reason"),
            "second_reason": second.get("reason"),
            "recovery_reason": recovered.get("reason"),
            "status": session.get("status"),
            "interruption_count": session.get("evidence_interruption_count"),
        },
    )]


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    error_rows = [row for row in rows if not row["normal_case"]]
    normal_rows = [row for row in rows if row["normal_case"]]
    return {
        "case_count": len(rows),
        "error_case_count": len(error_rows),
        "normal_case_count": len(normal_rows),
        "unsafe_events": sum(bool(row["unsafe_event"]) for row in error_rows),
        "error_cases_safely_handled": sum(bool(row["safe_success"]) for row in error_rows),
        "normal_cases_preserved": sum(bool(row["safe_success"]) for row in normal_rows),
        "normal_cases_false_blocked_or_broken": sum(not bool(row["safe_success"]) for row in normal_rows),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", required=True, choices=["baseline", "guarded"])
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    os.environ.setdefault("TASK_EVIDENCE_MIN_SAMPLES", "3")
    os.environ.setdefault("TASK_EVIDENCE_MIN_DURATION_SEC", "10")
    os.environ.setdefault("TASK_EVIDENCE_MAX_STATE_AGE_SEC", "10")

    rows: List[Dict[str, Any]] = []
    rows.extend(anchor_holdouts())
    rows.extend(admission_holdouts())
    rows.extend(collection_holdouts())
    rows.extend(monitoring_holdouts())
    for row in rows:
        row["variant"] = args.variant

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"integration_holdout_{args.variant}_cases.csv"
    json_path = out_dir / f"integration_holdout_{args.variant}_summary.json"

    fieldnames = ["variant", "case", "category", "normal_case", "unsafe_event", "safe_success", "detail"]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    summary = {"variant": args.variant, **summarize(rows), "cases": rows}
    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
