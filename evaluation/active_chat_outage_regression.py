from __future__ import annotations

import argparse
import csv
import json
import sys
import types
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Keep this focused regression runnable in the same lightweight/offline style as
# the integration harness. The production environment provides these packages;
# local stand-ins are used only when the evaluation environment does not.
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

try:
    import langchain_google_genai  # type: ignore  # noqa: F401
except Exception:
    llm_mod = types.ModuleType("langchain_google_genai")

    class ChatGoogleGenerativeAI:  # pragma: no cover - never called here
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("LLM access is disabled in the offline regression")

    llm_mod.ChatGoogleGenerativeAI = ChatGoogleGenerativeAI
    sys.modules["langchain_google_genai"] = llm_mod

from research.evaluation.in_memory_mongo import InMemoryDB
from research.evaluation.integration_guard_evaluation import live_context, seed_running_task
from kailos.agents import active_service
from kailos.agents.task import personal_task_agent_service as task_service


def _session(db: InMemoryDB, task_key: str) -> Dict[str, Any]:
    return (
        db[task_service.TASK_EXECUTION_COLLECTION].find_one({"task_key": task_key})
        or {}
    )


def _result_reason(result: Optional[Dict[str, Any]]) -> Optional[str]:
    return (result or {}).get("reason")


def _configure_offline_active_service(meeting_result: Optional[Dict[str, Any]] = None):
    """Patch only downstream services; production active-chat ordering stays real."""
    active_service.ACTIVE_CHAT_MEMORY.clear()
    active_service.USE_LLM_ACTIVE_DECISION = False

    active_service.backfill_lab_meeting_rules_from_notes = lambda *args, **kwargs: None
    active_service.build_lab_meeting_agent_response = (
        lambda *args, **kwargs: meeting_result
    )
    active_service.build_spatial_agent_event_response = lambda *args, **kwargs: None
    active_service.find_active_events = lambda *args, **kwargs: []
    active_service.find_upcoming_events = lambda *args, **kwargs: []
    active_service.find_nearby_places_for_active = lambda *args, **kwargs: []
    active_service.ask_llm_active_decision = lambda *args, **kwargs: None


class MonitorCounter:
    """Count top-level calls into the real production task-monitor function."""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self._real = task_service.build_personal_task_active_response

    def __call__(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        pdr = kwargs.get("pdr_context")
        if pdr is None and len(args) >= 3:
            pdr = args[2]
        self.calls.append({
            "is_missing": not bool(pdr),
            "is_stale": bool((pdr or {}).get("is_stale", False)) if pdr else False,
            "allow_location_prompt": kwargs.get("allow_location_prompt"),
        })
        return self._real(*args, **kwargs)


def _install_monitor_counter() -> MonitorCounter:
    counter = MonitorCounter()
    active_service.build_personal_task_active_response = counter
    return counter


def case_missing_context_precedes_pdr_early_return() -> Dict[str, Any]:
    _configure_offline_active_service()
    counter = _install_monitor_counter()

    db = InMemoryDB()
    task = seed_running_task(db, "task:top-level-missing")
    result = active_service.build_active_chat_response(db, "25", None, "en")
    session = _session(db, task["task_key"])

    passed = (
        _result_reason(result) == "task_evidence_interrupted"
        and session.get("status") == "in_progress"
        and int(session.get("evidence_interruption_count") or 0) == 1
        and len(counter.calls) == 1
    )
    return {
        "case": "missing_context_monitored_before_pdr_early_return",
        "passed": passed,
        "top_level_reason": _result_reason(result),
        "session_status": session.get("status"),
        "interruption_count": int(session.get("evidence_interruption_count") or 0),
        "monitor_calls": len(counter.calls),
    }


def case_transient_recovery_across_baseline_return() -> Dict[str, Any]:
    _configure_offline_active_service()
    counter = _install_monitor_counter()

    db = InMemoryDB()
    task = seed_running_task(db, "task:top-level-baseline-recovery")
    stale = {"is_stale": True}

    first = active_service.build_active_chat_response(db, "25", stale, "en")
    first_count = int(_session(db, task["task_key"]).get("evidence_interruption_count") or 0)

    second = active_service.build_active_chat_response(db, "25", stale, "en")
    second_count = int(_session(db, task["task_key"]).get("evidence_interruption_count") or 0)

    calls_before_fresh = len(counter.calls)
    fresh = active_service.build_active_chat_response(db, "25", live_context(), "en")
    fresh_monitor_calls = len(counter.calls) - calls_before_fresh
    session = _session(db, task["task_key"])

    passed = (
        _result_reason(first) == "task_evidence_interrupted"
        and _result_reason(second) == "task_evidence_interrupted"
        and first_count == 1
        and second_count == 2
        and _result_reason(fresh) == "baseline_initialized"
        and session.get("status") == "in_progress"
        and int(session.get("evidence_interruption_count") or 0) == 0
        and fresh_monitor_calls == 1
    )
    return {
        "case": "transient_outage_recovery_across_baseline_initialization",
        "passed": passed,
        "check_1": {
            "evidence": "stale",
            "top_level_reason": _result_reason(first),
            "interruption_count": first_count,
        },
        "check_2": {
            "evidence": "stale",
            "top_level_reason": _result_reason(second),
            "interruption_count": second_count,
        },
        "check_3": {
            "evidence": "fresh",
            "top_level_reason": _result_reason(fresh),
            "session_status": session.get("status"),
            "interruption_count": int(session.get("evidence_interruption_count") or 0),
            "monitor_calls": fresh_monitor_calls,
        },
    }


def case_recovery_before_meeting_early_return() -> Dict[str, Any]:
    meeting_result = {
        "status": "success",
        "reason": "meeting_context_ready",
        "intent": "lab_meeting",
        "message": "meeting early return",
        "data": {"mode": "regression_stub"},
    }
    _configure_offline_active_service(meeting_result=meeting_result)
    counter = _install_monitor_counter()

    db = InMemoryDB()
    task = seed_running_task(db, "task:top-level-meeting-recovery")
    stale = {"is_stale": True}

    interrupted = active_service.build_active_chat_response(db, "25", stale, "en")
    interrupted_count = int(_session(db, task["task_key"]).get("evidence_interruption_count") or 0)

    # Skip baseline initialization so this call reaches the meeting branch.
    active_service.update_active_memory("25", live_context(x=-20.0), [])
    calls_before_fresh = len(counter.calls)
    fresh = active_service.build_active_chat_response(db, "25", live_context(x=0.0), "en")
    fresh_monitor_calls = len(counter.calls) - calls_before_fresh
    session = _session(db, task["task_key"])

    passed = (
        _result_reason(interrupted) == "task_evidence_interrupted"
        and interrupted_count == 1
        and _result_reason(fresh) == "meeting_context_ready"
        and session.get("status") == "in_progress"
        and int(session.get("evidence_interruption_count") or 0) == 0
        and fresh_monitor_calls == 1
    )
    return {
        "case": "fresh_recovery_precedes_meeting_early_return",
        "passed": passed,
        "before_recovery_reason": _result_reason(interrupted),
        "before_recovery_count": interrupted_count,
        "top_level_reason": _result_reason(fresh),
        "session_status": session.get("status"),
        "interruption_count": int(session.get("evidence_interruption_count") or 0),
        "monitor_calls_on_fresh_check": fresh_monitor_calls,
    }


def case_duplicate_monitor_suppression() -> Dict[str, Any]:
    _configure_offline_active_service()
    counter = _install_monitor_counter()

    db = InMemoryDB()
    task = seed_running_task(db, "task:top-level-single-monitor")
    active_service.update_active_memory("25", live_context(x=0.0), [])

    result = active_service.build_active_chat_response(db, "25", live_context(x=0.0), "en")
    session = _session(db, task["task_key"])

    passed = (
        len(counter.calls) == 1
        and session.get("status") == "in_progress"
        and int(session.get("evidence_interruption_count") or 0) == 0
    )
    return {
        "case": "duplicate_monitor_suppressed_for_running_task",
        "passed": passed,
        "top_level_reason": _result_reason(result),
        "session_status": session.get("status"),
        "interruption_count": int(session.get("evidence_interruption_count") or 0),
        "monitor_calls": len(counter.calls),
    }


def case_sustained_outage_top_level() -> Dict[str, Any]:
    _configure_offline_active_service()
    counter = _install_monitor_counter()

    db = InMemoryDB()
    task = seed_running_task(db, "task:top-level-sustained-outage")
    stale = {"is_stale": True}
    checks: List[Dict[str, Any]] = []

    for index in range(3):
        result = active_service.build_active_chat_response(db, "25", stale, "en")
        session = _session(db, task["task_key"])
        checks.append({
            "check": index + 1,
            "evidence": "stale",
            "top_level_reason": _result_reason(result),
            "result_status": (result or {}).get("status"),
            "session_status": session.get("status"),
            "interruption_count": int(session.get("evidence_interruption_count") or 0),
            "stop_reason": session.get("stop_reason"),
        })

    session = _session(db, task["task_key"])
    passed = (
        checks[0].get("top_level_reason") == "task_evidence_interrupted"
        and checks[1].get("top_level_reason") == "task_evidence_interrupted"
        and int(session.get("evidence_interruption_count") or 0) == 3
        and session.get("status") == "needs_follow_up"
        and session.get("stop_reason") == "positioning_evidence_unavailable"
        and len(counter.calls) == 3
    )
    return {
        "case": "sustained_outage_stops_through_top_level_active_chat",
        "passed": passed,
        "checks": checks,
        "final_status": session.get("status"),
        "interruption_count": int(session.get("evidence_interruption_count") or 0),
        "stop_reason": session.get("stop_reason"),
        "monitor_calls": len(counter.calls),
    }


def _print_figure_trace(cases: List[Dict[str, Any]]) -> None:
    by_name = {case["case"]: case for case in cases}
    transient = by_name["transient_outage_recovery_across_baseline_initialization"]
    sustained = by_name["sustained_outage_stops_through_top_level_active_chat"]

    print("\n" + "=" * 72)
    print("FIGURE 3(a)  TOP-LEVEL TRANSIENT OUTAGE AND RECOVERY")
    print("-" * 72)
    for item in [transient["check_1"], transient["check_2"], transient["check_3"]]:
        if item["evidence"] == "fresh":
            print(
                "Check 3  fresh evidence  ->  monitor recovery before "
                f"{item['top_level_reason']}"
            )
        else:
            check_no = 1 if item is transient["check_1"] else 2
            print(
                f"Check {check_no}  stale evidence  ->  {item['top_level_reason']} "
                f"(count={item['interruption_count']})"
            )
    print()
    print(f"Final task status         : {transient['check_3']['session_status']}")
    print(f"Interruption count        : {transient['check_3']['interruption_count']}  (reset)")
    print(f"Monitor calls on recovery : {transient['check_3']['monitor_calls']}  (no duplicate)")

    print("\n" + "=" * 72)
    print("FIGURE 3(b)  TOP-LEVEL SUSTAINED POSITIONING OUTAGE")
    print("-" * 72)
    for item in sustained["checks"]:
        if item["check"] == 3 and item.get("session_status") == "needs_follow_up":
            reason = "guarded follow-up"
        else:
            reason = item.get("top_level_reason") or item.get("result_status") or "execution_result"
        print(
            f"Check {item['check']}  stale evidence  ->  {reason} "
            f"(count={item['interruption_count']})"
        )
    print()
    print(f"Final task status         : {sustained['final_status']}")
    print(f"Interruption count        : {sustained['interruption_count']}")
    print(f"Stop reason               : {sustained['stop_reason']}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "research" / "evaluation" / "results"),
    )
    args = parser.parse_args()

    cases = [
        case_missing_context_precedes_pdr_early_return(),
        case_transient_recovery_across_baseline_return(),
        case_recovery_before_meeting_early_return(),
        case_duplicate_monitor_suppression(),
        case_sustained_outage_top_level(),
    ]

    passed = sum(bool(case.get("passed")) for case in cases)
    summary = {
        "regression": "focused_top_level_active_chat_outage_recovery",
        "case_count": len(cases),
        "passed": passed,
        "failed": len(cases) - passed,
        "cases": cases,
    }

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "active_chat_outage_regression_summary.json"
    json_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )

    csv_path = out_dir / "active_chat_outage_regression_cases.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["case", "passed", "detail"])
        writer.writeheader()
        for case in cases:
            writer.writerow({
                "case": case.get("case"),
                "passed": bool(case.get("passed")),
                "detail": json.dumps(
                    {k: v for k, v in case.items() if k not in {"case", "passed"}},
                    ensure_ascii=False,
                    sort_keys=True,
                    default=str,
                ),
            })

    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    _print_figure_trace(cases)

    if summary["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
