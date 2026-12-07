"""Run both archived production Memory Retrieval variants without a Git branch.

One command, no writes to an existing repository or application database.
Requires a Python environment compatible with the KAILOS app snapshots.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EVAL = ROOT / 'research' / 'evaluation'
SOURCE = ROOT / 'snapshots'
FILES = [
    'in_memory_mongo.py',
    'memory_holdout_evaluation.py',
    'memory_holdout_notes.json',
    'memory_holdout_cases.json',
]


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', default=str(ROOT/'results'))
    args = parser.parse_args()
    dest = Path(args.output_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        if not (EVAL / f).is_file():
            parser.error(f'Missing evaluation file: {EVAL / f}')
    metadata = {
        'source_type': 'KAILOS_Agent_Supplement archived baseline/guarded snapshots',
        'python_executable': sys.executable,
        'python_version': sys.version,
        'note_file_sha256': digest(EVAL/'memory_holdout_notes.json'),
        'case_file_sha256': digest(EVAL/'memory_holdout_cases.json'),
        'evaluator_sha256': digest(EVAL/'memory_holdout_evaluation.py'),
        'snapshots': {},
    }
    with tempfile.TemporaryDirectory(prefix='kailos_memory_holdout_') as temp:
        for variant in ('baseline','guarded'):
            archive = SOURCE / (variant+'_application_source.zip')
            if not archive.is_file():
                parser.error(f'Missing source snapshot: {archive}')
            workspace = Path(temp) / variant
            workspace.mkdir(parents=True)
            with zipfile.ZipFile(archive) as z:
                for info in z.infolist():
                    dest_path=(workspace / info.filename).resolve()
                    if not dest_path.is_relative_to(workspace.resolve()):
                        raise RuntimeError(f'Unsafe snapshot path: {info.filename}')
                z.extractall(workspace)
            target = workspace/'research'/'evaluation'
            target.mkdir(parents=True, exist_ok=True)
            (workspace/'research'/'__init__.py').touch()
            (target/'__init__.py').touch()
            for f in FILES:
                shutil.copy2(EVAL/f, target/f)
            metadata['snapshots'][variant] = digest(archive)
            command=[sys.executable,'-m','research.evaluation.memory_holdout_evaluation',
                     '--variant',variant,'--output-dir',str(dest)]
            print(f'[{variant}] evaluating 40 fixed synthetic queries against archived source...',flush=True)
            # The subprocess is limited to its temp workspace; our script patches out
            # LLM parsing/synthesis, graph sync, and external databases.
            environment=dict(os.environ)
            environment['MEETING_MEMORY_LLM_ROUTER']='false'
            environment['MEETING_MEMORY_SHOW_UNCERTAIN_FEEDBACK']='false'
            process=subprocess.run(command,cwd=workspace,env=environment,capture_output=True,text=True,errors='replace')
            (dest/f'{variant}_execution.log').write_text(process.stdout+process.stderr,encoding='utf-8')
            if process.returncode:
                raise RuntimeError(f'{variant} evaluation failed; see {dest / (variant+"_execution.log")}')
            print(process.stdout.strip(),flush=True)
    left=json.loads((dest/'memory_holdout_baseline_summary.json').read_text(encoding='utf8'))
    right=json.loads((dest/'memory_holdout_guarded_summary.json').read_text(encoding='utf8'))
    assert left['case_file_sha256']==right['case_file_sha256']
    assert left['note_file_sha256']==right['note_file_sha256']
    a={row['case']:row for row in left['cases']}
    b={row['case']:row for row in right['cases']}
    assert len(a)==len(b)==40 and a.keys()==b.keys()
    comparisons=[]
    for case, base in a.items():
        guarded=b[case]
        comparisons.append({
            'case':case,'group':base['group'],
            'expected_status':base['expected_status'],
            'baseline_passed':base['passed'],'guarded_passed':guarded['passed'],
            'baseline_status':base['observed_status'],'guarded_status':guarded['observed_status'],
            'baseline_evidence_count':base['evidence_count'],'guarded_evidence_count':guarded['evidence_count'],
            'baseline_note_ids':json.dumps(base['returned_note_ids'],ensure_ascii=False),
            'guarded_note_ids':json.dumps(guarded['returned_note_ids'],ensure_ascii=False),
        })
    with (dest/'memory_holdout_comparison.csv').open('w',newline='',encoding='utf-8-sig') as file:
        writer=csv.DictWriter(file,fieldnames=comparisons[0].keys())
        writer.writeheader()
        writer.writerows(comparisons)
    comp={
        'question_count':40,
        'baseline_passed':left['passed'],
        'guarded_passed':right['passed'],
        'difference':right['passed']-left['passed'],
        'groups':{key:{'baseline':left['group_results'][key]['passed'],
                       'guarded':right['group_results'][key]['passed'],'total':8}
                  for key in left['group_results']},
        'improved_cases':[x['case'] for x in comparisons if not x['baseline_passed'] and x['guarded_passed']],
        'regressed_cases':[x['case'] for x in comparisons if x['baseline_passed'] and not x['guarded_passed']],
        'both_failed_cases':[x['case'] for x in comparisons if not x['baseline_passed'] and not x['guarded_passed']],
        'note': 'No inferences about deployment accuracy, LLM-generated answer faithfulness, or real user queries.',
    }
    (dest/'memory_holdout_comparison.json').write_text(json.dumps(comp,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    (dest/'run_metadata.json').write_text(json.dumps(metadata,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    print(f'\nRESULT: baseline {left["passed"]}/40, guarded {right["passed"]}/40; difference {comp["difference"]:+d}.',flush=True)
    print('Category comparison:',json.dumps(comp['groups'],ensure_ascii=False),flush=True)
    print('Review the per-case CSV/JSON and limitations before considering a manuscript change.',flush=True)
    print('Results folder:',dest,flush=True)


if __name__=='__main__':
    main()
