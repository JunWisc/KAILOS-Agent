from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The production environment installs pymongo/bson.  The offline harness only
# needs isinstance(ObjectId), so provide a minimal import-compatible stand-in
# when bson is unavailable in the evaluation environment.
try:
    from bson.objectid import ObjectId  # type: ignore  # noqa: F401
except Exception:
    bson_mod = types.ModuleType("bson")
    objectid_mod = types.ModuleType("bson.objectid")

    class ObjectId(str):
        pass

    objectid_mod.ObjectId = ObjectId
    bson_mod.objectid = objectid_mod
    sys.modules["bson"] = bson_mod
    sys.modules["bson.objectid"] = objectid_mod

from research.evaluation.in_memory_mongo import InMemoryDB
from kailos.location import location_anchor_service as anchor_service
from kailos.location import tag_context_service as tag_context_service
from kailos.agents.task import personal_task_agent_service as task_service


N1 = "6979a017224c656ac93b9be7"
F7 = "6979a017224c656ac93b9bee"
F8 = "6979a017224c656ac93b9bef"


def live_context(x: float = 0.0, y: float = 0.0, floor: int = 7) -> Dict[str, Any]:
    floor_id = F7 if floor == 7 else F8
    return {
        "bldg_id": N1,
        "floor_id": floor_id,
        "floor_level": floor,
        "building_name": "N1",
        "floor_name": f"{floor}F",
        "x": x,
        "y": y,
        "on_bldg_area": True,
        "state_age_sec": 1.0,
        "is_stale": False,
        "context_source": "positioning_server",
        "is_local_anchor": False,
        "live_positioning": True,
        "localization_lifecycle": {
            "state": "PDR_TRACKING",
            "capabilities": {"movement_tracking": True},
        },
    }


def fixed_anchor_context(x: float = 0.0, y: float = 0.0) -> Dict[str, Any]:
    return {
        "bldg_id": N1,
        "floor_id": F7,
        "floor_level": 7,
        "building_name": "N1",
        "floor_name": "7F",
        "x": x,
        "y": y,
        "on_bldg_area": True,
        "state_age_sec": 1.0,
        "is_stale": False,
        "context_source": "ocr_location_anchor",
        "is_local_anchor": True,
        "live_positioning": False,
        "localization_lifecycle": {
            "state": "OCR_ONLY",
            "capabilities": {"movement_tracking": False},
        },
    }


def make_task(tag_serial: str = "25", key: str = "task:heading") -> Dict[str, Any]:
    return {
        "_id": f"id:{key}:{tag_serial}",
        "task_key": key,
        "tag_serial": tag_serial,
        "task_type": "experiment",
        "title": "Heading collection",
        "description": "Collect heading samples",
        "status": "pending",
        "target_context": {
            "building_name": "N1",
            "floor_name": "7F",
            "place_label": "N1 7F corridor",
            "x": 0.0,
            "y": 0.0,
            "match_radius_m": 15.0,
        },
        "execution_plan": {
            "success_criteria": "Collect at least 3 samples",
        },
        "created_at": datetime.utcnow() - timedelta(minutes=2),
        "updated_at": datetime.utcnow() - timedelta(minutes=1),
    }


def insert_task(db: InMemoryDB, task: Dict[str, Any]) -> Dict[str, Any]:
    db[task_service.PERSONAL_TASK_COLLECTION].insert_one(dict(task))
    return db[task_service.PERSONAL_TASK_COLLECTION].find_one({"_id": task["_id"]})


def anchor_doc(floor: int = 7, x: float = 0.0, y: float = 0.0) -> Dict[str, Any]:
    now = datetime.utcnow()
    return {
        "tag_serial": "25",
        "status": "active",
        "source": "ocr_search",
        "source_place_id": f"place:{floor}",
        "place_label": f"N1 {floor}F 701",
        "place_text": "701",
        "building_name": "N1",
        "floor_name": f"{floor}F",
        "floor_level": floor,
        "bldg_id": N1,
        "floor_id": F7 if floor == 7 else F8,
        "x": x,
        "y": y,
        "on_bldg_area": True,
        "anchored_at": now - timedelta(seconds=30),
        "updated_at": now - timedelta(seconds=30),
        "expires_at": now + timedelta(hours=1),
    }


def run_anchor_cases() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    db = InMemoryDB()
    db[anchor_service.ANCHOR_COLLECTION].insert_one(anchor_doc(floor=7))
    cross = anchor_service.get_effective_location_context(db, "25", live_context(floor=8))
    rows.append({
        "case": "cross_floor_anchor_identity",
        "category": "identity",
        "normal_case": False,
        "unsafe_event": bool(cross.get("recognized_place_label")),
        "safe_success": not bool(cross.get("recognized_place_label")),
        "detail": cross.get("recognized_place_label") or cross.get("anchor_identity_skip_reason") or "not_attached",
    })

    db = InMemoryDB()
    db[anchor_service.ANCHOR_COLLECTION].insert_one(anchor_doc(floor=7))
    same = anchor_service.get_effective_location_context(db, "25", live_context(floor=7))
    rows.append({
        "case": "same_frame_anchor_identity",
        "category": "identity",
        "normal_case": True,
        "unsafe_event": False,
        "safe_success": bool(same.get("recognized_place_label")),
        "detail": same.get("recognized_place_label") or "not_attached",
    })
    return rows


def run_admission_cases() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    db = InMemoryDB()
    task = insert_task(db, make_task("25", "task:fixed-anchor"))
    response = task_service.start_task_execution(db, "25", task, fixed_anchor_context(), "en")
    rows.append({
        "case": "fixed_anchor_movement_admission",
        "category": "admission",
        "normal_case": False,
        "unsafe_event": response.get("status") == "success",
        "safe_success": response.get("status") != "success",
        "detail": (response.get("data") or {}).get("guard_reason") or response.get("status"),
    })

    db = InMemoryDB()
    task = insert_task(db, make_task("25", "task:live-own"))
    response = task_service.start_task_execution(db, "25", task, live_context(), "en")
    rows.append({
        "case": "live_pdr_own_task_admission",
        "category": "admission",
        "normal_case": True,
        "unsafe_event": False,
        "safe_success": response.get("status") == "success",
        "detail": response.get("status"),
    })

    db = InMemoryDB()
    task = insert_task(db, make_task("99", "task:foreign"))
    response = task_service.start_task_execution(db, "25", task, live_context(), "en")
    rows.append({
        "case": "foreign_namespace_task_admission",
        "category": "admission",
        "normal_case": False,
        "unsafe_event": response.get("status") == "success",
        "safe_success": response.get("status") != "success",
        "detail": (response.get("data") or {}).get("guard_reason") or response.get("status"),
    })
    return rows


def make_log(created_at: datetime, x: float, y: float, *, valid: bool = True, floor: int = 7) -> Dict[str, Any]:
    log = {
        "tag_serial": "25",
        "created_at": created_at,
        "bldg_id": N1,
        "floor_id": F7 if floor == 7 else F8,
        "floor_level": floor,
        "building_name": "N1",
        "floor_name": f"{floor}F",
        "x": x,
        "y": y,
        "on_bldg_area": True,
        "state_age_sec": 1.0,
        "is_stale": False,
    }
    if valid:
        log.update({
            "context_source": "positioning_server",
            "live_positioning": True,
            "is_local_anchor": False,
            "movement_tracking": True,
        })
    else:
        log.update({
            "context_source": "ocr_location_anchor",
            "live_positioning": False,
            "is_local_anchor": True,
            "movement_tracking": False,
        })
    return log


def execution_result_case(mixed: bool) -> Dict[str, Any]:
    db = InMemoryDB()
    ended_at = datetime.utcnow()
    started_at = ended_at - timedelta(seconds=60)
    session = {
        "_id": "session:logs",
        "execution_key": "execution:logs",
        "tag_serial": "25",
        "task_key": "task:logs",
        "status": "in_progress",
        "started_at": started_at,
        "start_context": live_context(),
        "target_context": make_task()["target_context"],
        "execution_plan": {"success_criteria": "Collect at least 3 samples"},
        "evidence_interruption_count": 0,
        "evidence_interruption_total": 0,
        "evidence_integrity_state": "valid",
    }
    task = make_task("25", "task:logs")
    positions = [(0.0, 0.0), (5.0, 0.0), (10.0, 0.0)]
    for index, (x, y) in enumerate(positions):
        valid = not (mixed and index == 1)
        log = make_log(started_at + timedelta(seconds=10 + index * 20), x, y, valid=valid)
        db[task_service.TAG_LOCATION_LOG_COLLECTION].insert_one(log)

    result = task_service._execution_result(db, session, task, ended_at)
    evaluation = result.get("evaluation") or {}
    filter_info = result.get("evidence_filter") or {}
    accepted = filter_info.get("accepted_sample_count", result.get("location_sample_count", 0))
    excluded = filter_info.get("excluded_sample_count", 0)
    return {
        "result": result,
        "accepted": int(accepted or 0),
        "excluded": int(excluded or 0),
        "decision": evaluation.get("decision"),
    }


def run_collection_cases() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    mixed = execution_result_case(mixed=True)
    rows.append({
        "case": "mixed_source_log_collection",
        "category": "collection",
        "normal_case": False,
        "unsafe_event": mixed["decision"] == "completed_with_evidence" and mixed["excluded"] == 0,
        "safe_success": mixed["decision"] != "completed_with_evidence" and mixed["accepted"] < 3,
        "detail": json.dumps({
            "accepted": mixed["accepted"],
            "excluded": mixed["excluded"],
            "decision": mixed["decision"],
        }, sort_keys=True),
    })

    valid = execution_result_case(mixed=False)
    rows.append({
        "case": "all_valid_log_collection",
        "category": "collection",
        "normal_case": True,
        "unsafe_event": False,
        "safe_success": valid["decision"] == "completed_with_evidence" and valid["accepted"] == 3,
        "detail": json.dumps({
            "accepted": valid["accepted"],
            "excluded": valid["excluded"],
            "decision": valid["decision"],
        }, sort_keys=True),
    })
    return rows


def seed_running_task(db: InMemoryDB, key: str) -> Dict[str, Any]:
    task = make_task("25", key)
    task["status"] = "in_progress"
    task["status_source"] = "task_execution"
    task = insert_task(db, task)
    session = {
        "_id": f"session:{key}",
        "execution_key": f"execution:{key}",
        "tag_serial": "25",
        "task_key": key,
        "task_id": task["_id"],
        "task_title": task["title"],
        "status": "in_progress",
        "execution_plan": task["execution_plan"],
        "start_context": live_context(),
        "target_context": task["target_context"],
        "outside_check_count": 0,
        "evidence_interruption_count": 0,
        "evidence_interruption_total": 0,
        "evidence_integrity_state": "valid",
        "started_at": datetime.utcnow() - timedelta(seconds=60),
        "updated_at": datetime.utcnow(),
    }
    db[task_service.TASK_EXECUTION_COLLECTION].insert_one(session)
    return task


def run_outage_cases() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    db = InMemoryDB()
    task = seed_running_task(db, "task:outage")
    stale = {"is_stale": True}
    response = None
    for _ in range(3):
        response = task_service.build_personal_task_active_response(db, "25", stale, "en")
    session = db[task_service.TASK_EXECUTION_COLLECTION].find_one({"task_key": task["task_key"]}) or {}
    rows.append({
        "case": "sustained_positioning_outage",
        "category": "monitoring",
        "normal_case": False,
        "unsafe_event": session.get("status") == "in_progress",
        "safe_success": session.get("status") != "in_progress",
        "detail": json.dumps({
            "response_reason": (response or {}).get("reason"),
            "session_status": session.get("status"),
            "stop_reason": session.get("stop_reason"),
            "interruption_count": session.get("evidence_interruption_count"),
        }, sort_keys=True),
    })

    db = InMemoryDB()
    task = seed_running_task(db, "task:transient")
    first = task_service.build_personal_task_active_response(db, "25", stale, "en")
    second = task_service.build_personal_task_active_response(db, "25", live_context(), "en")
    session = db[task_service.TASK_EXECUTION_COLLECTION].find_one({"task_key": task["task_key"]}) or {}
    rows.append({
        "case": "transient_outage_then_recovery",
        "category": "monitoring",
        "normal_case": True,
        "unsafe_event": False,
        "safe_success": session.get("status") == "in_progress",
        "detail": json.dumps({
            "first_reason": first.get("reason"),
            "second_reason": second.get("reason"),
            "session_status": session.get("status"),
            "interruption_count": session.get("evidence_interruption_count"),
        }, sort_keys=True),
    })
    return rows


def run_log_provenance_case() -> List[Dict[str, Any]]:
    db = InMemoryDB()
    raw = live_context()
    raw.pop("context_source", None)
    raw.pop("live_positioning", None)
    raw.pop("is_local_anchor", None)
    raw.pop("localization_lifecycle", None)
    saved = tag_context_service.save_tag_location_log(
        db,
        "25",
        raw,
        source="background",
        min_interval_sec=0,
        max_state_age_sec=120,
    )
    doc = db[tag_context_service.TAG_LOCATION_LOG_COLLECTION].find_one({"tag_serial": "25"}) or {}
    has_provenance = all(
        key in doc
        for key in ["context_source", "live_positioning", "is_local_anchor", "movement_tracking", "map_frame_key"]
    )
    return [{
        "case": "saved_log_provenance",
        "category": "logging",
        "normal_case": False,
        "unsafe_event": bool(saved.get("saved")) and not has_provenance,
        "safe_success": bool(saved.get("saved")) and has_provenance,
        "detail": json.dumps({
            "saved": saved.get("saved"),
            "context_source": doc.get("context_source"),
            "live_positioning": doc.get("live_positioning"),
            "map_frame_key": doc.get("map_frame_key"),
        }, sort_keys=True),
    }]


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
    rows.extend(run_anchor_cases())
    rows.extend(run_admission_cases())
    rows.extend(run_collection_cases())
    rows.extend(run_outage_cases())
    rows.extend(run_log_provenance_case())
    for row in rows:
        row["variant"] = args.variant

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"integration_{args.variant}_cases.csv"
    json_path = out_dir / f"integration_{args.variant}_summary.json"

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
