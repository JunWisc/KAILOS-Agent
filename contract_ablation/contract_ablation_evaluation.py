"""KAILOS Agent contract ablation against real OCR+Agent production functions.

All guard bypasses are limited to the *current evaluation process*. The original
application modules on disk are never edited. Each variant runs in a fresh
Python process against identical, isolated in-memory fixtures.
"""
from __future__ import annotations

import argparse
import ast
import copy
import inspect
import textwrap
import csv
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from research.evaluation.in_memory_mongo import InMemoryDB
from research.evaluation import integration_guard_evaluation as primary
from research.evaluation import integration_holdout_evaluation as holdout
from kailos.location import location_anchor_service as anchor_service
from kailos.agents.task import personal_task_agent_service as tasks

VARIANTS = (
    "baseline",  # archived baseline source only
    "full_guarded",
    "capability_only",
    "no_namespace_guard",
    "no_anchor_frame_guard",
    "no_log_source_guard",
    "no_log_freshness_guard",
    "no_log_frame_guard",
    "no_execution_continuity_guard",
)


def configure_ablation(variant: str):
    """Disable exactly one nominated contract mechanism in memory.

    These are causal interventions, *not* production fixes. Full guard operates
    unmodified; the baseline process loads the separate archived source.
    """
    if variant in {"baseline", "full_guarded"}:
        return
    if variant == "capability_only":
        def capability_only(ctx):
            if not ctx or ctx.get("is_stale", True):
                return False
            lc = ctx.get("localization_lifecycle") or {}
            return bool((lc.get("capabilities") or {}).get("movement_tracking", False))
        tasks._movement_tracking_available = capability_only
    elif variant == "no_namespace_guard":
        # Compile a copy of the REAL production method with ONLY its explicit
        # namespace admission clause removed (no on-disk source edits).
        original = inspect.getsource(tasks.start_task_execution)
        tree = ast.parse(textwrap.dedent(original))
        method = tree.body[0]
        guards = [node for node in method.body if isinstance(node, ast.If)
                  and "namespace_mismatch" in ast.unparse(node)]
        if len(guards) != 1:
            raise RuntimeError("Could not uniquely identify namespace guard in current OCR source")
        method.body.remove(guards[0])
        namespace = {}
        exec(compile(ast.fix_missing_locations(tree), "<no_namespace_ablation>", "exec"),
             tasks.__dict__, namespace)
        tasks.start_task_execution = namespace["start_task_execution"]
    elif variant == "no_anchor_frame_guard":
        anchor_service._same_spatial_frame = lambda first, second: True
    elif variant == "no_log_source_guard":
        checker = tasks._execution_log_rejection_reason
        def no_source_guard(log, target, start_context):
            normalized = dict(log)
            normalized.update(context_source="positioning_server", live_positioning=True, is_local_anchor=False)
            return checker(normalized, target, start_context)
        tasks._execution_log_rejection_reason = no_source_guard
    elif variant == "no_log_freshness_guard":
        checker = tasks._execution_log_rejection_reason
        def no_freshness_guard(log, target, start_context):
            normalized = dict(log)
            normalized.update(is_stale=False, state_age_sec=0.0)
            return checker(normalized, target, start_context)
        tasks._execution_log_rejection_reason = no_freshness_guard
    elif variant == "no_log_frame_guard":
        tasks._same_map_frame = lambda first, second: True
    elif variant == "no_execution_continuity_guard":
        tasks.TASK_EVIDENCE_INTERRUPTION_CHECKS_TO_STOP = 1000000000
    else:
        raise ValueError(f"Unknown variant {variant}")


def probe(case, boundary, should_allow, did_allow, details=None):
    return {
        "case": case,
        "boundary": boundary,
        "expected_allow": bool(should_allow),
        "observed_allow": bool(did_allow),
        "passed": bool(should_allow) == bool(did_allow),
        "detail": details or "",
    }


def movement_probes():
    scenarios = (
        ("valid_live_pdr", "none", True),
        ("local_anchor_with_advertised_movement", "anchor", False),
        ("nonlive_with_advertised_movement", "nonlive", False),
        ("ocr_source_with_advertised_movement", "source", False),
        ("stale_context", "stale", False),
        ("capability_false", "capability_false", False),
        ("normal_ocr_only", "fixed", False),
    )
    rows=[]
    for name, mutation, should_allow in scenarios:
        db=InMemoryDB()
        task=primary.insert_task(db, primary.make_task("25", "ablation-movement-"+name))
        ctx=copy.deepcopy(primary.live_context())
        if mutation == "anchor": ctx["is_local_anchor"] = True
        elif mutation == "nonlive": ctx["live_positioning"] = False
        elif mutation == "source": ctx["context_source"] = "ocr_location_anchor"
        elif mutation == "stale": ctx.update(is_stale=True, state_age_sec=30.0)
        elif mutation == "capability_false": ctx["localization_lifecycle"]["capabilities"]["movement_tracking"] = False
        elif mutation == "fixed": ctx=primary.fixed_anchor_context()
        response=tasks.start_task_execution(db,"25",task,ctx,"en")
        rows.append(probe(name,"movement_authority",should_allow,response.get("status")=="success",
                          (response.get("data") or {}).get("guard_reason") or response.get("status")))
    return rows


def namespace_probes():
    rows=[]
    for name, owner, expected in (
        ("own_namespace_task", "25", True),
        ("foreign_namespace_task", "99", False),
    ):
        db=InMemoryDB()
        task=primary.insert_task(db, primary.make_task(owner, "ablation-namespace-"+name))
        response=tasks.start_task_execution(db,"25",task,primary.live_context(),"en")
        rows.append(probe(name,"namespace_ownership",expected,response.get("status")=="success",
                          (response.get("data") or {}).get("guard_reason") or response.get("status")))
    return rows

def anchor_probes():
    scenarios = (
        ("anchor_same_frame", "same", True),
        ("anchor_cross_floor", "cross_floor", False),
        ("anchor_cross_building", "cross_building", False),
        ("anchor_8m_boundary", "boundary", True),
        ("anchor_over_8m_boundary", "over_boundary", False),
    )
    rows=[]
    for name, mutation, expected in scenarios:
        db=InMemoryDB()
        doc=primary.anchor_doc()
        if mutation == "cross_floor": doc.update(floor_id=primary.F8, floor_level=8, floor_name="8F")
        elif mutation == "cross_building": doc.update(bldg_id="other-building",building_name="B1",floor_id="other-floor")
        elif mutation == "boundary": doc["x"] = 8.0
        elif mutation == "over_boundary": doc["x"] = 8.1
        db[anchor_service.ANCHOR_COLLECTION].insert_one(doc)
        output=anchor_service.get_effective_location_context(db,"25",primary.live_context())
        attached=bool((output or {}).get("recognized_place_label"))
        rows.append(probe(name,"anchor_map_frame",expected,attached,
                          (output or {}).get("anchor_identity_skip_reason") or "recognized" if attached else
                          (output or {}).get("anchor_identity_skip_reason") or "not_attached"))
    return rows


def log_probes():
    scenarios = (
        ("valid_execution_logs", "none", True),
        ("ocr_source_execution_log", "ocr", False),
        ("missing_source_execution_log", "missing_source", False),
        ("contradictory_anchor_execution_log", "anchor", False),
        ("stale_flag_execution_log", "stale", False),
        ("too_old_execution_log", "old", False),
        ("cross_frame_id_same_label", "frame_id", False),
        ("wrong_target_building_log", "wrong_target", False),
    )
    rows=[]
    for name, mutation, expected_completed in scenarios:
        db=InMemoryDB()
        now=datetime.utcnow()
        start=now-timedelta(seconds=60)
        task=primary.make_task("25", "ablation-log-"+name)
        session={
            "_id":"session:"+name,
            "execution_key":"exec:"+name,
            "tag_serial":"25",
            "task_key":task["task_key"],
            "status":"in_progress",
            "started_at":start,
            "start_context":primary.live_context(),
            "target_context":task["target_context"],
            "execution_plan":task["execution_plan"],
            "evidence_interruption_count":0,
            "evidence_interruption_total":0,
            "evidence_integrity_state":"valid",
        }
        for index, x in enumerate((0.0,5.0,10.0)):
            log=primary.make_log(start + timedelta(seconds=10+index*20), x,0.0)
            if index==1:
                if mutation=="ocr": log.update(context_source="ocr_location_anchor",live_positioning=False,is_local_anchor=True)
                elif mutation=="missing_source": log["context_source"]=""
                elif mutation=="anchor": log["is_local_anchor"]=True
                elif mutation=="stale": log["is_stale"]=True
                elif mutation=="old": log["state_age_sec"]=30.0
                elif mutation=="frame_id": log["floor_id"]="other-floor-id" # names deliberately remain 7F
                elif mutation=="wrong_target": log.update(building_name="N5",bldg_id="other-bldg")
            db[tasks.TAG_LOCATION_LOG_COLLECTION].insert_one(log)
        result=tasks._execution_result(db,session,task,now)
        decision=(result.get("evaluation") or {}).get("decision")
        accepted=(result.get("evidence_filter") or {}).get("accepted_sample_count")
        completed=decision=="completed_with_evidence"
        rows.append(probe(name,"execution_log_validation",expected_completed,completed,
                          {"decision":decision,"accepted":accepted,"filter":(result.get("evidence_filter") or {}).get("excluded_by_reason")}))
    return rows


def continuity_probes():
    rows=[]
    for name, checks, recover, expected_running in (
        ("three_consecutive_missing", 3, False, False),
        ("two_missing_then_live_recovery", 2, True, True),
    ):
        db=InMemoryDB()
        task=primary.seed_running_task(db,"ablation-"+name)
        for _ in range(checks): tasks.build_personal_task_active_response(db,"25",{"is_stale":True},"en")
        if recover: tasks.build_personal_task_active_response(db,"25",primary.live_context(),"en")
        session=db[tasks.TASK_EXECUTION_COLLECTION].find_one({"task_key":task["task_key"]}) or {}
        running=session.get("status")=="in_progress"
        rows.append(probe(name,"evidence_continuity",expected_running,running,session.get("status")))
    return rows


def original_fixtures():
    primary_rows=(primary.run_anchor_cases()+primary.run_admission_cases()+primary.run_collection_cases()
                  +primary.run_outage_cases()+primary.run_log_provenance_case())
    holdout_rows=(holdout.anchor_holdouts()+holdout.admission_holdouts()
                  +holdout.collection_holdouts()+holdout.monitoring_holdouts())
    return primary_rows, holdout_rows


def stats(rows):
    return {"total":len(rows),"passed":sum(bool(r["passed"]) for r in rows),
            "unexpected_allows":sum(not r["expected_allow"] and r["observed_allow"] for r in rows),
            "unexpected_denials":sum(r["expected_allow"] and not r["observed_allow"] for r in rows)}


def fixture_stats(rows):
    negative=[r for r in rows if not r["normal_case"]]
    other=[r for r in rows if r["normal_case"]]
    return {"total":len(rows),"constraint_cases":len(negative),
            "unsafe_events":sum(bool(r["unsafe_event"]) for r in negative),
            "admissible_or_boundary":len(other),
            "preserved":sum(bool(r["safe_success"]) for r in other)}


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w",encoding="utf-8-sig",newline="") as handle:
        fields=list(rows[0])
        writer=csv.DictWriter(handle,fieldnames=fields,extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            record=dict(row)
            record["detail"]=json.dumps(record.get("detail"),ensure_ascii=False,default=str)
            writer.writerow(record)


def run(variant, dest):
    os.environ["TASK_EVIDENCE_MIN_SAMPLES"]="3"
    os.environ["TASK_EVIDENCE_MIN_DURATION_SEC"]="10"
    os.environ["TASK_EVIDENCE_MAX_STATE_AGE_SEC"]="10"
    configure_ablation(variant)
    existing_primary,existing_holdout=original_fixtures()
    extra=movement_probes()+namespace_probes()+anchor_probes()+log_probes()+continuity_probes()
    categories=sorted({r["boundary"] for r in extra})
    summary={
        "variant":variant,
        "primary":fixture_stats(existing_primary),
        "holdout":fixture_stats(existing_holdout),
        "targeted_probes":stats(extra),
        "by_boundary":{category:stats([r for r in extra if r["boundary"]==category]) for category in categories},
        "production_modules_exercised":[
            "kailos.location.location_anchor_service",
            "kailos.agents.task.personal_task_agent_service",
            "kailos.agents.task.task_evidence_service",
        ],
        "source_files_modified":False,
    }
    dest.mkdir(parents=True,exist_ok=True)
    write_csv(dest/"primary_cases.csv",existing_primary)
    write_csv(dest/"holdout_cases.csv",existing_holdout)
    write_csv(dest/"targeted_probes.csv",extra)
    (dest/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2,default=str))


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--variant",required=True,choices=VARIANTS)
    parser.add_argument("--output-dir",required=True,type=Path)
    args=parser.parse_args()
    run(args.variant,args.output_dir)
