from __future__ import annotations

import sys
import types
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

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


def _insert_reference_note(db: InMemoryDB) -> None:
    db[memory_service.MEETING_NOTE_DRAFT_COLLECTION].insert_one(
        {
            "_id": "note_20260930_n1_701",
            "tag_serial": TAG,
            "draft_type": "lab_meeting",
            "status": "saved",
            "created_at": datetime(2026, 9, 30, 5, 10, 36),
            "local_date": "2026-09-30",
            "local_time": "14:08",
            "local_weekday_en": "Wednesday",
            "note_name": "2026-09-30 14:08 Meeting note",
            "title": "Atlas Project Pipeline Control Test Meeting",
            "place_label": "N1 7F SoC 701 세미나실 Seminar Room",
            "summary": (
                "The meeting reviewed a synthetic Atlas project control test for the "
                "recording-to-structured-note pipeline."
            ),
            "key_points": [
                "Source information should remain attached to every stored observation.",
                "Timestamps should be preserved when data move between services.",
            ],
            "action_items": [],
            "decisions": [
                "The synthetic audio should run through the normal recording path while retaining metadata."
            ],
            "open_questions": [],
            "feedback_points": [],
            "possible_feedback_points": [],
            "speaker_notes": {},
            "transcript": "",
        }
    )


def _configure_offline() -> None:
    memory_service._compose_meeting_memory_answer_with_llm = (
        lambda mode, query, evidence, lang="en": ""
    )
    memory_service.sync_meeting_notes_graph = lambda db, notes: {"synced": len(notes)}
    memory_service.build_reasoning_paths_for_evidence = lambda **kwargs: []


def _run_scope_only_case(db: InMemoryDB) -> Dict[str, Any]:
    message = "What did we discuss in N1 701 on September 30, 2026?"

    # Reproduce the edge case that previously caused `about 701`: the LLM parse
    # keeps 701 as its residual query and incorrectly proposes a room derived
    # from another number in the utterance.  Explicit deterministic parsing must
    # remain authoritative and preserve room 701.
    memory_service._meeting_memory_parse_with_llm = lambda message, lang="en": {
        "is_meeting_memory_query": True,
        "confidence": 0.95,
        "mode": "topic",
        "query": "701",
        "scope": "",
        "date_filter": "2026-09-30",
        "place": {
            "building": "N1",
            "floor": "",
            "room": "30",
        },
        "provider": "regression_stub",
        "model": "regression_stub",
    }

    response = memory_service.get_meeting_memory_qa_response(db, TAG, message, lang="en")
    data = response.get("data") or {}
    evidence = data.get("evidence") or []
    returned_note_ids = {str(item.get("note_id")) for item in evidence}

    expected_place = {"building": "N1", "room": "701"}
    filters = data.get("filters") or {}
    actual_place = filters.get("place") or {}

    passed = bool(
        data.get("status") == "match"
        and data.get("query") == ""
        and data.get("query_terms") == []
        and data.get("scope_only_retrieval") is True
        and actual_place.get("building") == expected_place["building"]
        and actual_place.get("room") == expected_place["room"]
        and "note_20260930_n1_701" in returned_note_ids
    )

    return {
        "case": "date_place_only_n1_701_month_name_date",
        "passed": passed,
        "status": data.get("status"),
        "query": data.get("query"),
        "query_terms": data.get("query_terms"),
        "place_filter": actual_place,
        "date_filter": filters.get("date"),
        "scope_only_retrieval": data.get("scope_only_retrieval"),
        "returned_note_ids": sorted(returned_note_ids),
        "answer": data.get("answer"),
    }


def _run_substantive_no_match_case(db: InMemoryDB) -> Dict[str, Any]:
    message = "What decisions did we make about quantum battery calibration?"
    memory_service._meeting_memory_parse_with_llm = lambda message, lang="en": {}

    response = memory_service.get_meeting_memory_qa_response(db, TAG, message, lang="en")
    data = response.get("data") or {}
    evidence = data.get("evidence") or []

    passed = bool(
        data.get("status") == "no_match"
        and data.get("query_terms")
        and not evidence
        and "quantum" in " ".join(data.get("query_terms") or [])
    )

    return {
        "case": "substantive_typed_no_match_preserved",
        "passed": passed,
        "status": data.get("status"),
        "query": data.get("query"),
        "query_terms": data.get("query_terms"),
        "evidence_count": len(evidence),
        "answer": data.get("answer"),
    }


def main() -> int:
    db = InMemoryDB()
    _insert_reference_note(db)
    _configure_offline()

    results = [
        _run_scope_only_case(db),
        _run_substantive_no_match_case(db),
    ]

    print("FIG. 5 MEMORY-SCOPE REGRESSION")
    print("=" * 72)
    for result in results:
        print(f"[{ 'PASS' if result['passed'] else 'FAIL' }] {result['case']}")
        for key, value in result.items():
            if key in {"case", "passed"}:
                continue
            print(f"  {key}: {value}")
        print()

    passed_count = sum(1 for result in results if result["passed"])
    print(f"Summary: {passed_count}/{len(results)} passed")
    return 0 if passed_count == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
