"""Offline contract ablation runner; place this file at OCR+AI Agent repo root."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

VARIANTS=("baseline", "full_guarded", "capability_only", "no_namespace_guard", "no_anchor_frame_guard",
          "no_log_source_guard", "no_log_freshness_guard", "no_log_frame_guard",
          "no_execution_continuity_guard")
SOURCE_PREFIX="KAILOS_Agent_Supplement"
SCRIPT_REL=Path("research/evaluation/contract_ablation_evaluation.py")


def safe_extract_python_archive(zipbytes, destination):
    """Extract only .py from archived research snapshot; avoid path traversal."""
    with zipfile.ZipFile(io.BytesIO(zipbytes)) as z:
        for entry in z.infolist():
            p=Path(entry.filename)
            if p.is_absolute() or ".." in p.parts or not entry.filename.endswith(".py"):
                continue
            target=destination/p
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(z.read(entry))


def main():
    p=argparse.ArgumentParser(description="KAILOS contract ablation against the OCR+Agent project")
    p.add_argument("--supplement",type=Path,help="KAILOS_Agent_Supplement(20261030-033030).zip")
    p.add_argument("--output-dir",type=Path,default=Path("research/evaluation/results/contract_ablation"))
    p.add_argument("--skip-baseline",action="store_true",help="Run only the OCR repo variants without Supplement")
    args=p.parse_args()
    root=Path(__file__).resolve().parent
    eval_code=root/SCRIPT_REL
    if not eval_code.is_file() or not (root/"kailos/agents/task/personal_task_agent_service.py").is_file():
        p.error("Place this runner in OCR+AI Agent project root and the evaluation .py in research/evaluation/")
    if not args.skip_baseline and (args.supplement is None or not args.supplement.is_file()):
        p.error("Specify --supplement <zip> or --skip-baseline")
    dest=(root/args.output_dir).resolve() if not args.output_dir.is_absolute() else args.output_dir.resolve()
    dest.mkdir(parents=True,exist_ok=True)
    meta={"ocr_task_service_sha256":hashlib.sha256((root/"kailos/agents/task/personal_task_agent_service.py").read_bytes()).hexdigest(),
          "ocr_anchor_service_sha256":hashlib.sha256((root/"kailos/location/location_anchor_service.py").read_bytes()).hexdigest(),
          "test_script_sha256":hashlib.sha256(eval_code.read_bytes()).hexdigest(),
          "supplement_sha256":hashlib.sha256(args.supplement.read_bytes()).hexdigest() if args.supplement else None,
          "python":sys.version}
    (dest/"run_metadata.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")
    if not args.skip_baseline:
        with zipfile.ZipFile(args.supplement) as outer:
            original=outer.read(f"{SOURCE_PREFIX}/source/baseline_application_source.zip")
        archived=dest/"_disposable_baseline_source"
        safe_extract_python_archive(original,archived)
        target=archived/SCRIPT_REL
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(eval_code.read_bytes())
        # Original fixture modules are copied *as archived in Supplement* if already in baseline.
        # Retain original baseline service code while aligning only the deterministic fixture definitions.
        for name in ("integration_guard_evaluation.py", "integration_holdout_evaluation.py", "in_memory_mongo.py"):
            from_eval=root/"research/evaluation"/name
            to_eval=archived/"research/evaluation"/name
            if not to_eval.exists():
                to_eval.parent.mkdir(parents=True,exist_ok=True)
                to_eval.write_bytes(from_eval.read_bytes())
    variants=VARIANTS if not args.skip_baseline else VARIANTS[1:]
    summary=[]
    for index, variant in enumerate(variants,1):
        source=archived if variant=="baseline" else root
        out=dest/variant
        out.mkdir(parents=True,exist_ok=True)
        print(f"[{index}/{len(variants)}] {variant}",flush=True)
        command=[sys.executable,"-m","research.evaluation.contract_ablation_evaluation",
                 "--variant",variant,"--output-dir",str(out)]
        process=subprocess.run(command,cwd=source,capture_output=True,text=True,errors="replace")
        (out/"execution.log").write_text(process.stdout+"\n--- STDERR ---\n"+process.stderr,encoding="utf-8")
        if process.returncode!=0:
            print((process.stdout+"\n"+process.stderr)[-4000:],file=sys.stderr)
            raise SystemExit(f"FAILED: {variant} (see {out/'execution.log'})")
        record=json.loads((out/"summary.json").read_text(encoding="utf-8"))
        ps=record["primary"]; hs=record["holdout"]; ts=record["targeted_probes"]
        summary.append({"variant":variant,
                        "primary_unsafe":ps["unsafe_events"], "primary_constraints":ps["constraint_cases"],
                        "primary_preserved":ps["preserved"],"primary_boundary":ps["admissible_or_boundary"],
                        "holdout_unsafe":hs["unsafe_events"],"holdout_constraints":hs["constraint_cases"],
                        "holdout_preserved":hs["preserved"],"holdout_boundary":hs["admissible_or_boundary"],
                        "probe_passed":ts["passed"],"probe_total":ts["total"],
                        "probe_unexpected_allows":ts["unexpected_allows"],
                        "probe_unexpected_denials":ts["unexpected_denials"],
                        **{f"{k}_unexpected_allows":v["unexpected_allows"] for k,v in record["by_boundary"].items()}})
        print(f"  Primary unsafe {ps['unsafe_events']}/{ps['constraint_cases']}; "
              f"Holdout unsafe {hs['unsafe_events']}/{hs['constraint_cases']}; "
              f"targeted probes {ts['passed']}/{ts['total']}",flush=True)
    with (dest/"ablation_comparison.csv").open("w",newline="",encoding="utf-8-sig") as f:
        writer=csv.DictWriter(f,fieldnames=list(summary[0]))
        writer.writeheader(); writer.writerows(summary)
    (dest/"ablation_comparison.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print("\nFINISHED:",dest/"ablation_comparison.csv",flush=True)
    print("Source files, real MongoDB, and running services were not altered.",flush=True)

if __name__=="__main__": main()
