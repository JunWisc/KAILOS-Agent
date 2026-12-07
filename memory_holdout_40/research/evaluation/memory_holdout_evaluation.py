"""Offline 40-case holdout against an unmodified archived production retrieval function.

This file is part of a separate evaluation kit, not the deployed agent.
The labelled notes and questions are fully synthetic, fixed before comparisons.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import types
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from bson.objectid import ObjectId  # type: ignore  # noqa: F401
except ImportError:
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

HERE = Path(__file__).resolve().parent
NOTE_PATH = HERE / "memory_holdout_notes.json"
CASE_PATH = HERE / "memory_holdout_cases.json"
TAG = "25"
BASE_TIME = datetime(2026, 10, 30, 12, 0, 0)
FILLER_COUNT = 165


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def make_note(ident: str, *, created: datetime, local_date: str, place: str,
              title: str, summary: str, actions=None, decisions=None, feedback=None) -> dict[str, Any]:
    return {
        "_id": ident,
        "tag_serial": TAG,
        "draft_type": "lab_meeting",
        "status": "active",
        "created_at": created,
        "local_date": local_date,
        "local_time": "16:00",
        "local_weekday_en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[datetime.fromisoformat(local_date).weekday()],
        "note_name": title,
        "title": title,
        "place_label": place,
        "summary": summary,
        "key_points": [],
        "action_items": actions or [],
        "decisions": decisions or [],
        "open_questions": [],
        "feedback_points": feedback or [],
        "possible_feedback_points": [],
        "speaker_notes": {},
        "transcript": "",
    }


def build_db(note_defs: list[dict[str, Any]]) -> InMemoryDB:
    db = InMemoryDB()
    collection = db[memory_service.MEETING_NOTE_DRAFT_COLLECTION]
    recent = [n for n in note_defs if not n["older"]]
    older = [n for n in note_defs if n["older"]]
    assert len(recent) == 22 and len(older) == 8
    for n in recent:
        collection.insert_one(make_note(
            n["id"], created=BASE_TIME - timedelta(minutes=1 + n["record_order"]),
            local_date=n["date"], place=n["place"], title=n["title"],
            summary=n["summary"], actions=n["actions"], decisions=n["decisions"], feedback=n["feedback"],
        ))
    # Identical volume and ordering for both variants; older notes are beyond recent 150.
    for index in range(FILLER_COUNT):
        collection.insert_one(make_note(
            f"holdout_filler_{index:03d}",
            created=BASE_TIME - timedelta(days=1, minutes=index),
            local_date="2026-09-01",
            place=f"B1 9F room {900 + index % 20}",
            title=f"Filler note {index:03d}",
            summary=f"Routine filler meeting {index:03d} with no target subject.",
            actions=[f"File routine filler report {index:03d}."],
            decisions=[f"Retain routine filler status {index:03d}."],
        ))
    for n in older:
        collection.insert_one(make_note(
            n["id"], created=BASE_TIME - timedelta(days=400, minutes=n["record_order"]),
            local_date=n["date"], place=n["place"], title=n["title"],
            summary=n["summary"], actions=n["actions"], decisions=n["decisions"], feedback=n["feedback"],
        ))
    assert collection.count_documents({}) == 195
    return db


def patch_offline_only() -> None:
    # Fail-safe separation from model/provider and graph side effects.
    os.environ["MEETING_MEMORY_LLM_ROUTER"] = "false"
    os.environ["MEETING_MEMORY_SHOW_UNCERTAIN_FEEDBACK"] = "false"
    memory_service._meeting_memory_parse_with_llm = lambda message, lang="en": {}
    memory_service._compose_meeting_memory_answer_with_llm = lambda mode, query, evidence, lang="en": ""
    memory_service.sync_meeting_notes_graph = lambda db, notes: {"synced": len(notes)}
    memory_service.build_reasoning_paths_for_evidence = lambda **kwargs: []


def evaluate_case(db: InMemoryDB, spec: dict[str, Any]) -> dict[str, Any]:
    original = memory_service._extract_meeting_memory_query(spec["message"])
    original_terms = memory_service._tokenize_meeting_memory_query(original)
    response = memory_service.get_meeting_memory_qa_response(db, TAG, spec["message"], lang="en")
    data = response.get("data") or {}
    evidence = data.get("evidence") or []
    observed_ids = [str(e.get("note_id")) for e in evidence]
    gold_ids = set(spec["relevant_note_ids"])
    observed_status = data.get("status")
    is_match = spec["expected_status"] == "match"
    status_ok = observed_status == spec["expected_status"]
    hit = bool(gold_ids.intersection(observed_ids)) if is_match else (observed_status == "no_match" and not evidence)
    foreign_ids = sorted(set(observed_ids) - gold_ids)
    no_foreign_evidence = not foreign_ids if is_match else not evidence
    expected_field = spec.get("expected_field")
    field_ok = (
        any(e.get("field") == expected_field and str(e.get("note_id")) in gold_ids for e in evidence)
        if is_match and expected_field else True
    )
    fallback = bool(original_terms and not data.get("query_terms") and data.get("mode") in {"actions", "decisions", "feedback"})
    topic_guard_ok = not (spec["topic_specific"] and fallback)
    # The gold date/place is specified by the question; these should be recognized
    # by the actual deployed deterministic parser in both source snapshots.
    filters = data.get("filters") or {}
    date_filter = filters.get("date") or {}
    place_filter = filters.get("place") or {}
    explicit_date = spec["message"].split(" on ", 1)[-1].split(" in ", 1)[0] if " on " in spec["message"] else None
    date_ok = bool(date_filter.get("start") == explicit_date) if explicit_date and explicit_date.startswith("20") and len(explicit_date) == 10 else True
    place_ok = bool(place_filter.get("building") and place_filter.get("floor") and place_filter.get("room"))
    scope_ok = date_ok and place_ok
    scope_only_ok = (data.get("scope_only_retrieval") is True) if spec.get("require_scope_only") else True
    passed = all([status_ok, hit, no_foreign_evidence, field_ok, topic_guard_ok, scope_ok, scope_only_ok])
    n = len(evidence)
    precision = round(sum(ident in gold_ids for ident in observed_ids)/n, 3) if n else (0.0 if is_match else float(hit))
    return {
        "case": spec["id"], "group": spec["group"], "message": spec["message"],
        "expected_status": spec["expected_status"], "observed_status": observed_status,
        "expected_note_ids": sorted(gold_ids), "returned_note_ids": observed_ids,
        "foreign_note_ids": foreign_ids,
        "expected_field": expected_field, "returned_fields": [e.get("field") for e in evidence],
        "original_query_terms": original_terms, "final_query_terms": data.get("query_terms") or [],
        "status_ok": status_ok, "relevance_hit": hit,
        "no_foreign_evidence": no_foreign_evidence, "field_ok": field_ok,
        "topic_guard_ok": topic_guard_ok, "fallback_used": fallback,
        "scope_ok": scope_ok, "scope_only_ok": scope_only_ok,
        "scope_only_retrieval": data.get("scope_only_retrieval"),
        "filters": filters,
        "searched_note_count": data.get("searched_note_count"),
        "evidence_count": n, "precision": precision,
        "passed": bool(passed),
        "evidence": evidence,  # stored in JSON for independent inspection
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", required=True, choices=["baseline", "guarded"])
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    patch_offline_only()
    notes, tests = load_json(NOTE_PATH), load_json(CASE_PATH)
    assert len(notes) == 30 and len(tests) == 40
    assert len({x["id"] for x in notes}) == 30
    assert len({x["id"] for x in tests}) == 40
    assert Counter(c["group"] for c in tests) == dict.fromkeys(["topic", "typed", "historical", "no_match", "paraphrase"], 8)
    known = {n["id"] for n in notes}
    assert all(set(c["relevant_note_ids"]).issubset(known) for c in tests)
    db = build_db(notes)
    rows = [evaluate_case(db, t) for t in tests]
    groups = {
        group: {"passed":sum(r["passed"] for r in rows if r["group"] == group),"total":8}
        for group in ["topic", "typed", "historical", "no_match", "paraphrase"]
    }
    summary = {
        "variant": args.variant,
        "provenance": "Unmodified production retrieval function from archived application snapshot",
        "benchmark": "Independent fixed synthetic 40-question holdout; no external providers",
        "query_count": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "failed": sum(not r["passed"] for r in rows),
        "group_results": groups,
        "note_count": 195,
        "meaningful_note_count": len(notes),
        "filler_note_count": FILLER_COUNT,
        "mean_evidence_precision": round(sum(r["precision"] for r in rows)/len(rows), 3),
        "case_file_sha256": hashlib.sha256(CASE_PATH.read_bytes()).hexdigest(),
        "note_file_sha256": hashlib.sha256(NOTE_PATH.read_bytes()).hexdigest(),
        "cases": rows,
    }
    target = Path(args.output_dir)
    target.mkdir(parents=True, exist_ok=True)
    (target/f"memory_holdout_{args.variant}_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str)+"\n",encoding="utf-8")
    fields = [k for k in rows[0].keys() if k != "evidence"]
    with (target/f"memory_holdout_{args.variant}_cases.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            cooked = {}
            for k in fields:
                value = row[k]
                cooked[k] = json.dumps(value,ensure_ascii=False) if isinstance(value,(list,dict)) else value
            writer.writerow(cooked)
    print(f"{args.variant}: {summary['passed']}/{len(rows)} passed; groups {groups}")


if __name__ == "__main__":
    main()
