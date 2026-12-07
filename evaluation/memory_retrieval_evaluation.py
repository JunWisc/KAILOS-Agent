from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Set

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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
from kailos.agents.meeting import lab_meeting_agent_service as memory_service


TAG = "25"


def note(
    note_id: str,
    created_at: datetime,
    local_date: str,
    place_label: str,
    *,
    summary: str = "",
    decisions: List[str] | None = None,
    actions: List[str] | None = None,
    feedback: List[str] | None = None,
    possible_feedback: List[str] | None = None,
) -> Dict[str, Any]:
    return {
        "_id": note_id,
        "tag_serial": TAG,
        "draft_type": "lab_meeting",
        "status": "active",
        "created_at": created_at,
        "local_date": local_date,
        "local_time": "16:00",
        "local_weekday_en": "Tuesday",
        "note_name": f"Synthetic {note_id}",
        "title": f"Synthetic {note_id}",
        "place_label": place_label,
        "summary": summary,
        "key_points": [],
        "action_items": actions or [],
        "decisions": decisions or [],
        "open_questions": [],
        "feedback_points": feedback or [],
        "possible_feedback_points": possible_feedback or [],
        "speaker_notes": {},
        "transcript": "",
    }


def build_dataset(db: InMemoryDB) -> None:
    now = datetime.utcnow()
    meaningful = [
        note(
            "note_heading_701",
            now - timedelta(minutes=1),
            "2026-09-22",
            "N1 7F room 701",
            summary="Heading estimation discussion for the wearable positioning prototype.",
            decisions=["Use gyroscope bias correction for heading estimation."],
            actions=["Run calibration test on Friday."],
            feedback=["Document the heading baseline before the next test."],
        ),
        note(
            "note_heading_702",
            now - timedelta(minutes=2),
            "2026-09-22",
            "N1 7F room 702",
            summary="Heading estimation discussion in a different room.",
            decisions=["Use magnetic calibration for heading estimation."],
            actions=["Collect a second-room calibration trace."],
        ),
        note(
            "note_battery_703",
            now - timedelta(minutes=3),
            "2026-09-23",
            "N1 7F room 703",
            summary="Battery logging and power profile discussion.",
            decisions=["Log battery voltage every minute during the trial."],
            actions=["Prepare the battery discharge script."],
        ),
        note(
            "note_uncertain_704",
            now - timedelta(minutes=4),
            "2026-09-24",
            "N1 7F room 704",
            summary="A meeting with uncertain feedback extraction.",
            possible_feedback=["[unclear] Maybe reduce the OCR threshold."],
        ),
    ]
    for item in meaningful:
        db[memory_service.MEETING_NOTE_DRAFT_COLLECTION].insert_one(item)

    # Recent filler notes make the working set realistic and intentionally push
    # one older, relevant episode outside the current recent-150 window.
    for index in range(155):
        filler = note(
            f"filler_{index:03d}",
            now - timedelta(minutes=10 + index),
            "2026-09-10",
            f"N1 6F room {600 + (index % 20)}",
            summary=f"Routine synthetic filler meeting {index}.",
            decisions=[f"Routine filler decision {index}."],
            actions=[f"Routine filler action {index}."],
        )
        db[memory_service.MEETING_NOTE_DRAFT_COLLECTION].insert_one(filler)

    old = note(
        "note_old_legacy",
        now - timedelta(days=300),
        "2026-01-15",
        "N1 7F room 799",
        summary="Legacy indoor-positioning estimator review.",
        decisions=["Retain legacykalman only for archived comparison."],
        actions=["Archive the legacykalman configuration."],
    )
    db[memory_service.MEETING_NOTE_DRAFT_COLLECTION].insert_one(old)


def configure_offline_memory_path() -> None:
    # Keep the benchmark focused on deterministic retrieval.  It exercises the
    # production filtering/scoring/fallback path but not provider calls or graph
    # database side effects.
    memory_service._meeting_memory_parse_with_llm = lambda message, lang="en": {}
    memory_service._compose_meeting_memory_answer_with_llm = lambda mode, query, evidence, lang="en": ""
    memory_service.sync_meeting_notes_graph = lambda db, notes: {"synced": len(notes)}
    memory_service.build_reasoning_paths_for_evidence = lambda **kwargs: []
    os.environ["MEETING_MEMORY_SHOW_UNCERTAIN_FEEDBACK"] = "false"


def cases() -> List[Dict[str, Any]]:
    return [
        {
            "case": "decision_exact_place_date",
            "message": "What did we decide about heading on 2026-09-22 in N1 7F room 701?",
            "expected_status": "match",
            "relevant": {"note_heading_701"},
            "field": "decisions",
            "topic_specific": True,
            "group": "ordinary",
        },
        {
            "case": "action_exact_place_date",
            "message": "What action items about calibration were in 2026-09-22 N1 7F room 701?",
            "expected_status": "match",
            "relevant": {"note_heading_701"},
            "field": "action_items",
            "topic_specific": True,
            "group": "ordinary",
        },
        {
            "case": "same_topic_different_room",
            "message": "What did we decide about heading on 2026-09-22 in N1 7F room 702?",
            "expected_status": "match",
            "relevant": {"note_heading_702"},
            "field": "decisions",
            "topic_specific": True,
            "group": "ordinary",
        },
        {
            "case": "topic_exact_date_place",
            "message": "What did we discuss about battery on 2026-09-23 in N1 7F room 703?",
            "expected_status": "match",
            "relevant": {"note_battery_703"},
            "field": "summary",
            "topic_specific": True,
            "group": "ordinary",
        },
        {
            "case": "topic_no_match",
            "message": "What did we discuss about quantum battery on 2026-09-22 in N1 7F room 701?",
            "expected_status": "no_match",
            "relevant": set(),
            "field": "",
            "topic_specific": True,
            "group": "ordinary",
        },
        {
            "case": "typed_fallback_off_topic",
            "message": "What did we decide about quantum battery on 2026-09-22 in N1 7F room 701?",
            "expected_status": "no_match",
            "relevant": set(),
            "field": "",
            "topic_specific": True,
            "group": "limitation_probe",
        },
        {
            "case": "paraphrase_orientation_estimate",
            "message": "What did we decide about orientation estimate on 2026-09-22 in N1 7F room 701?",
            "expected_status": "match",
            "relevant": {"note_heading_701"},
            "field": "decisions",
            "topic_specific": True,
            "group": "limitation_probe",
        },
        {
            "case": "latest_actions_no_topic",
            "message": "What action items were in the latest meeting?",
            "expected_status": "match",
            "relevant": {"note_heading_701"},
            "field": "action_items",
            "topic_specific": False,
            "group": "ordinary",
        },
        {
            "case": "uncertain_feedback_hidden",
            "message": "What feedback was in 2026-09-24 N1 7F room 704?",
            "expected_status": "no_match",
            "relevant": set(),
            "field": "",
            "topic_specific": False,
            "group": "ordinary",
        },
        {
            "case": "older_episode_outside_recent150",
            "message": "What did we decide about legacykalman on 2026-01-15 in N1 7F room 799?",
            "expected_status": "match",
            "relevant": {"note_old_legacy"},
            "field": "decisions",
            "topic_specific": True,
            "group": "limitation_probe",
        },
    ]


def evaluate_case(db: InMemoryDB, spec: Dict[str, Any]) -> Dict[str, Any]:
    original_query = memory_service._extract_meeting_memory_query(spec["message"])
    original_terms = memory_service._tokenize_meeting_memory_query(original_query)
    response = memory_service.get_meeting_memory_qa_response(db, TAG, spec["message"], lang="en")
    data = response.get("data") or {}
    evidence = data.get("evidence") or []
    returned_note_ids = [str(item.get("note_id")) for item in evidence]
    returned_set: Set[str] = set(returned_note_ids)
    expected_set: Set[str] = set(spec["relevant"])
    status = data.get("status")
    fallback_used = bool(original_terms and not data.get("query_terms") and data.get("mode") in {"actions", "decisions", "feedback"})

    if spec["expected_status"] == "no_match":
        status_ok = status == "no_match" and not evidence
        relevance_hit = status_ok
        precision = 1.0 if status_ok else 0.0
    else:
        status_ok = status == "match"
        relevance_hit = bool(returned_set & expected_set)
        precision = (
            sum(1 for note_id in returned_note_ids if note_id in expected_set) / len(returned_note_ids)
            if returned_note_ids
            else 0.0
        )

    field_ok = True
    if spec.get("field") and evidence:
        field_ok = any(item.get("field") == spec["field"] and str(item.get("note_id")) in expected_set for item in evidence)
    elif spec.get("field") and not evidence:
        field_ok = False

    topic_guard_ok = not (spec.get("topic_specific") and fallback_used)
    passed = bool(status_ok and relevance_hit and field_ok and topic_guard_ok)
    return {
        "case": spec["case"],
        "group": spec["group"],
        "message": spec["message"],
        "expected_status": spec["expected_status"],
        "observed_status": status,
        "expected_note_ids": sorted(expected_set),
        "returned_note_ids": returned_note_ids,
        "returned_fields": [item.get("field") for item in evidence],
        "searched_note_count": data.get("searched_note_count"),
        "original_query_terms": original_terms,
        "final_query_terms": data.get("query_terms") or [],
        "fallback_used": fallback_used,
        "precision": round(precision, 3),
        "field_ok": field_ok,
        "topic_guard_ok": topic_guard_ok,
        "passed": passed,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", default="current")
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    configure_offline_memory_path()
    db = InMemoryDB()
    build_dataset(db)
    rows = [evaluate_case(db, spec) for spec in cases()]

    ordinary = [row for row in rows if row["group"] == "ordinary"]
    probes = [row for row in rows if row["group"] == "limitation_probe"]
    summary = {
        "variant": args.variant,
        "query_count": len(rows),
        "passed": sum(row["passed"] for row in rows),
        "failed": sum(not row["passed"] for row in rows),
        "ordinary_query_count": len(ordinary),
        "ordinary_passed": sum(row["passed"] for row in ordinary),
        "limitation_probe_count": len(probes),
        "limitation_probe_passed": sum(row["passed"] for row in probes),
        "mean_precision": round(sum(row["precision"] for row in rows) / len(rows), 3),
        "typed_fallback_off_topic_passed": next(row["passed"] for row in rows if row["case"] == "typed_fallback_off_topic"),
        "paraphrase_probe_passed": next(row["passed"] for row in rows if row["case"] == "paraphrase_orientation_estimate"),
        "older_episode_probe_passed": next(row["passed"] for row in rows if row["case"] == "older_episode_outside_recent150"),
        "cases": rows,
    }

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"memory_{args.variant}_summary.json"
    csv_path = out_dir / f"memory_{args.variant}_cases.csv"
    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    csv_fields = [
        "case", "group", "expected_status", "observed_status", "passed", "precision",
        "fallback_used", "field_ok", "topic_guard_ok", "searched_note_count",
        "expected_note_ids", "returned_note_ids", "returned_fields", "original_query_terms", "final_query_terms", "message",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields)
        writer.writeheader()
        for row in rows:
            cooked = dict(row)
            for key in ["expected_note_ids", "returned_note_ids", "returned_fields", "original_query_terms", "final_query_terms"]:
                cooked[key] = json.dumps(cooked[key], ensure_ascii=False)
            writer.writerow(cooked)

    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
