"""Offline evidence audit and scan-boundary probes for the archived KAILOS snapshots."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timedelta

HERE = Path(__file__).resolve().parent
HASHES = {
    'baseline': 'ad2e35c52020121464bad4172faffc5e4782af191d65b02c1cc840aa1bf416db',
    'guarded': '9a93f1c607dadda070fcfcf3ac28ded6ce3e76f3d0d6c32a272143c941b23d79',
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str)+'\n', encoding='utf-8')


def write_csv(path, rows):
    if not rows:
        path.write_text('', encoding='utf-8'); return
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for row in rows:
            w.writerow({k: json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (list, dict)) else v for k,v in row.items()})


def expected_scope(message):
    # Independent of application parser: these patterns cover the fixed English fixtures.
    date = re.search(r'\b20\d{2}-\d{2}-\d{2}\b', message)
    place = re.search(r'\b([NB]\d+)\s+(\d+F)\s+room\s+(\d+)\b', message, re.I)
    topic = re.search(r'\babout\s+(.+?)(?=\s+were\s+in\s+20\d{2}|\s+on\s+20\d{2}|\s+20\d{2}|\s+in\s+[NB]\d+|\?|$)', message, re.I)
    terms = re.findall(r'[a-z0-9]+', topic.group(1).lower()) if topic else []
    return date.group() if date else None, ' '.join((place.group(1).upper(),place.group(2).upper(),'room',place.group(3))) if place else None, terms


def audit_evidence(data, notes, message, gold_ids, expected_status, expected_field):
    date, place, terms = expected_scope(message)
    # Use the explicit fixture topic, not the returned query terms (which may be erased).
    # Same coverage threshold as manuscript, but before production stop-word normalization.
    min_hits = 0 if not terms else 1 if len(terms)==1 else max(2,(2*len(terms)+2)//3)
    rows=[]
    for idx, e in enumerate(data.get('evidence') or [], 1):
        ident=str(e.get('note_id')); n=notes.get(ident); text=str(e.get('text') or ''); field=e.get('field')
        hits=sum(t in text.lower() for t in terms)
        source_value=n.get(field) if n and field else None
        values=source_value if isinstance(source_value,list) else [source_value]
        # All nonempty fixture fields are plain strings or lists; no graph or transcript audit claimed.
        source_text_ok=bool(n and text and any(str(v or '').strip()==text for v in values))
        metadata_ok=bool(n and all(e.get(k)==n.get(k) for k in ('local_date','place_label')))
        namespace_ok=bool(n and n.get('tag_serial')=='25' and n.get('status')!='deleted' and 'deleted_at' not in n)
        date_ok=bool(n and (date is None or (n.get('local_date')==date and e.get('local_date')==date)))
        place_ok=bool(n and (place is None or (str(n.get('place_label')).lower()==place.lower() and str(e.get('place_label')).lower()==place.lower())))
        topic_ok=hits>=min_hits
        # Typed topic queries may include supporting fields; only topic-free typed queries require that field.
        typed=bool(re.search(r"\b(action items|decide|feedback)\b", message, re.I))
        field_ok=bool(terms or not typed or not expected_field or field==expected_field)
        checks={'gold_note_ok':ident in gold_ids,'namespace_ok':namespace_ok,'date_ok':date_ok,'place_ok':place_ok,
                'topic_ok':topic_ok,'source_text_ok':source_text_ok,'metadata_ok':metadata_ok,'field_ok':field_ok,
                'no_match_ok':expected_status!='no_match'}
        rows.append({'rank':idx,'note_id':ident,'field':field,'text':text,'returned_date':e.get('local_date'),
                     'returned_place':e.get('place_label'),'expected_date':date,'expected_place':place,
                     'explicit_topic_terms':terms,'topic_hits':hits,'min_topic_hits':min_hits,**checks,
                     'passed':all(checks.values()),'failed_checks':[k for k,v in checks.items() if not v]})
    return rows


def audit_existing():
    from research.evaluation import memory_retrieval_evaluation as ten
    from research.evaluation import memory_holdout_evaluation as forty
    service=ten.memory_service
    ten.configure_offline_memory_path(); forty.patch_offline_only()
    db10=ten.InMemoryDB(); ten.build_dataset(db10)
    db40=forty.build_db(forty.load_json(forty.NOTE_PATH))
    query_rows=[]; items=[]
    for suite, db, specs, evaluator in [('10-query',db10,ten.cases(),ten.evaluate_case),('40-query',db40,forty.load_json(forty.CASE_PATH),forty.evaluate_case)]:
        notes={str(n['_id']):n for n in db[service.MEETING_NOTE_DRAFT_COLLECTION].all_documents()}
        for spec in specs:
            # Capture the exact response used by the original evaluator; no retrieval logic changes.
            original=service.get_meeting_memory_qa_response; captured=[]
            def capture(*args, **kwargs):
                response=original(*args, **kwargs); captured.append(response); return response
            service.get_meeting_memory_qa_response=capture
            try: prior=evaluator(db,spec)
            finally: service.get_meeting_memory_qa_response=original
            if len(captured)!=1: raise RuntimeError('Expected one retrieval call per fixture')
            data=captured[0]['data']; case=spec.get('case') or spec['id']
            gold=set(spec.get('relevant',spec.get('relevant_note_ids',[])))
            field=spec.get('field') or spec.get('expected_field')
            rows=audit_evidence(data,notes,spec['message'],gold,spec['expected_status'],field)
            items.extend({'suite':suite,'case':case,**r} for r in rows)
            returned=len(rows); invalid=sum(not r['passed'] for r in rows)
            query_rows.append({'suite':suite,'case':case,'message':spec['message'],'expected_status':spec['expected_status'],
                'observed_status':data.get('status'),'original_passed':prior['passed'],'gold_note_ids':sorted(gold),
                'returned_count':returned,'invalid_count':invalid,'all_returned_conform':None if not returned else invalid==0,
                'expected_match_but_empty':spec['expected_status']=='match' and returned==0,
                'expected_no_match_but_evidence':spec['expected_status']=='no_match' and returned>0,
                'expected_no_match_preserved':(data.get('status')=='no_match' and returned==0) if spec['expected_status']=='no_match' else None,
                'status_consistent_with_evidence':data.get('status')==('match' if returned else 'no_match'),
                'original_query_terms':prior.get('original_query_terms'),'returned_query_terms':data.get('query_terms'),
                'returned_filters':data.get('filters'),'expected_field':field})
    return query_rows,items


def boundary_specs():
    # Predetermined expectations under the documented guarded policy, for both variants.
    # Candidate rank 1 = newest eligible note. Use one older distractor in every fixture.
    cases=[]
    for kind, ranks, cap in [('recent',(149,150,151),150),('scoped_scan',(1999,2000,2001),2000),('scoped_retention',(149,150,151),150)]:
        for rank in ranks:
            cases.append({'case':f'{kind}_{rank}','kind':kind,'target_rank':rank,'cap':cap,'expected_match':rank<=cap})
    return cases


def run_boundaries(specs):
    from research.evaluation import memory_holdout_evaluation as forty
    service=forty.memory_service; forty.patch_offline_only()
    rows=[]
    for spec in specs:
        kind, rank=spec['kind'],spec['target_rank']; db=forty.InMemoryDB(); coll=db[service.MEETING_NOTE_DRAFT_COLLECTION]
        target='target_boundary'; date='2026-09-22'; place='N1 7F room 701'; otherdate='2026-09-23'; otherplace='N5 3F room 301'
        # For retention, 20 newer nonmatching notes demonstrate filtering before the 150 retained-note cap.
        prefix=20 if kind=='scoped_retention' else 0
        total=prefix+rank+1
        for index in range(1,total+1):
            is_target=index==prefix+rank
            scoped_ok=(kind=='scoped_retention' and index>prefix) or is_target
            # Every distractor is intentionally irrelevant to the unique topic.
            doc=forty.make_note(target if is_target else f'other_{index:04d}',created=forty.BASE_TIME-timedelta(minutes=index),
                local_date=date if scoped_ok else otherdate,place=place if scoped_ok else otherplace,
                title='Synthetic boundary fixture',summary='boundarytoken' if is_target else 'Routine filler discussion.')
            coll.insert_one(doc)
        message='What did we discuss about boundarytoken?'
        if kind!='recent': message=f'What did we discuss about boundarytoken on {date} in {place}?'
        # Observe the actual requested scan size and scanned note IDs; no change to returned docs.
        original=service._meeting_note_docs; scans=[]
        def observe(*args,**kwargs):
            docs=original(*args,**kwargs); scans.append({'limit':kwargs.get('limit'),'ids':[str(n['_id']) for n in docs]}); return docs
        service._meeting_note_docs=observe
        try: data=service.get_meeting_memory_qa_response(db,forty.TAG,message,lang='en')['data']
        finally: service._meeting_note_docs=original
        if len(scans)!=1: raise RuntimeError('Expected one scan per boundary case')
        ids=[str(e.get('note_id')) for e in data.get('evidence') or []]
        expected=spec['expected_match']; status=data.get('status'); scanned=scans[0]['ids']
        expected_scan_limit=150 if kind=='recent' else 2000
        expected_scan_count=min(total,expected_scan_limit)
        expected_searched=(min(total,150) if kind=='recent' else (int(expected) if kind=='scoped_scan' else min(rank+1,150)))
        checks={'status_ok':status==('match' if expected else 'no_match'), 'evidence_ok':ids==([target] if expected else []),
                'scan_limit_ok':scans[0]['limit']==expected_scan_limit,'scan_count_ok':len(scanned)==expected_scan_count,
                'searched_count_ok':data.get('searched_note_count')==expected_searched}
        rows.append({**spec,'message':message,'total_notes':total,'absolute_target_rank':prefix+rank,
            'expected_status':'match' if expected else 'no_match','observed_status':status,'returned_note_ids':ids,
            'scan_limit':scans[0]['limit'],'scan_count':len(scanned),'target_in_scan':target in scanned,
            'expected_scan_limit':expected_scan_limit,'expected_scan_count':expected_scan_count,
            'searched_note_count':data.get('searched_note_count'),'expected_searched_count':expected_searched,
            **checks,'passed':all(checks.values()),'failed_checks':[k for k,v in checks.items() if not v]})
    return rows


def worker(variant, dest, specs_path):
    # Use original evaluators' offline hooks and force documented scan default.
    os.environ['MEETING_MEMORY_FILTER_SCAN_LIMIT']='2000'
    queries,items=audit_existing(); bounds=run_boundaries(json.loads(specs_path.read_text(encoding='utf-8')))
    result={'variant':variant,'queries':queries,'items':items,'boundaries':bounds}
    write_json(dest/f'{variant}_detail.json',result)
    for name,rows in [('queries',queries),('items',items),('boundaries',bounds)]: write_csv(dest/f'{variant}_{name}.csv',rows)
    stats={}
    for suite in ('10-query','40-query','combined'):
        q=[r for r in queries if suite=='combined' or r['suite']==suite]; e=[r for r in items if suite=='combined' or r['suite']==suite]
        stats[suite]={'queries':len(q),'original_passes':sum(r['original_passed'] for r in q),'returned_items':len(e),
          'invalid_items':sum(not r['passed'] for r in e),'queries_with_invalid_items':sum(r['invalid_count']>0 for r in q),
          'nonempty_queries':sum(r['returned_count']>0 for r in q),'expected_match_but_empty':sum(r['expected_match_but_empty'] for r in q),
          'expected_no_match_queries':sum(r['expected_status']=='no_match' for r in q),
          'expected_no_match_preserved':sum(r['expected_no_match_preserved'] is True for r in q),
          'failed_check_counts':{k:sum(k in r['failed_checks'] for r in e) for k in ('gold_note_ok','namespace_ok','date_ok','place_ok','topic_ok','source_text_ok','metadata_ok','field_ok','no_match_ok')}}
    stats['boundary']={'passed':sum(r['passed'] for r in bounds),'total':len(bounds),
                      'retrieval_outcome_passed':sum(r['status_ok'] and r['evidence_ok'] for r in bounds)}
    write_json(dest/f'{variant}_summary.json',stats)
    print(json.dumps(stats,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--supplement',type=Path,default=HERE.parent)
    p.add_argument('--output-dir',type=Path,default=HERE/'results_new')
    p.add_argument('--worker',choices=list(HASHES)); p.add_argument('--specs',type=Path)
    args=p.parse_args(); dest=args.output_dir.resolve()
    if args.worker:
        worker(args.worker,dest,args.specs); return
    root=args.supplement.resolve(); dest.mkdir(parents=True,exist_ok=False)
    specfile=dest/'boundary_cases.json'; write_json(specfile,boundary_specs())
    holdout=root/'memory_holdout_40'/'research'/'evaluation'; original=root/'evaluation'
    inputs={original/'memory_retrieval_evaluation.py':'memory_retrieval_evaluation.py',original/'in_memory_mongo.py':'in_memory_mongo.py',
            **{holdout/n:n for n in ('memory_holdout_evaluation.py','memory_holdout_notes.json','memory_holdout_cases.json')}}
    meta={'python_version':sys.version,'python_executable':sys.executable,'script_sha256':sha(Path(__file__)),
          'boundary_cases_sha256':sha(specfile),'inputs':{str(path.relative_to(root)):sha(path) for path in inputs},'snapshots':{},
          'scope':'Developer-designed offline extension; explicit lexical topic coverage, not semantic relevance or item-level recall.'}
    with tempfile.TemporaryDirectory(prefix='kailos_evidence_') as tmp:
        for variant,expected_hash in HASHES.items():
            archive=root/'source'/f'{variant}_application_source.zip'; actual=sha(archive)
            if actual!=expected_hash: raise RuntimeError(f'Unexpected archive hash: {archive}: {actual}')
            meta['snapshots'][variant]=actual; workspace=Path(tmp)/variant; workspace.mkdir()
            with zipfile.ZipFile(archive) as z:
                for info in z.infolist():
                    if not (workspace/info.filename).resolve().is_relative_to(workspace.resolve()): raise RuntimeError('Unsafe archive path')
                z.extractall(workspace)
            target=workspace/'research'/'evaluation'; target.mkdir(parents=True,exist_ok=True)
            (target/'__init__.py').touch(); (target.parent/'__init__.py').touch()
            for source,name in inputs.items(): shutil.copy2(source,target/name)
            shutil.copy2(__file__,workspace/'run_evidence_worker.py')
            env=dict(os.environ,MEETING_MEMORY_LLM_ROUTER='false',MEETING_MEMORY_SHOW_UNCERTAIN_FEEDBACK='false',MEETING_MEMORY_FILTER_SCAN_LIMIT='2000')
            print(f'[{variant}] audit 50 queries and 9 boundary cases...',flush=True)
            proc=subprocess.run([sys.executable,str(workspace/'run_evidence_worker.py'),'--worker',variant,'--output-dir',str(dest),'--specs',str(specfile)],cwd=workspace,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace')
            (dest/f'{variant}_execution.log').write_text(proc.stdout+proc.stderr,encoding='utf-8')
            if proc.returncode: raise RuntimeError(f'{variant} failed; see {dest}/{variant}_execution.log')
            print(proc.stdout.strip(),flush=True)
    write_json(dest/'run_metadata.json',meta)
    summaries={v:json.loads((dest/f'{v}_summary.json').read_text(encoding='utf-8')) for v in HASHES}
    write_json(dest/'comparison.json',summaries)
    print('RESULT:',json.dumps({v:{'invalid_items':s['combined']['invalid_items'],'returned_items':s['combined']['returned_items'],'boundary':s['boundary']} for v,s in summaries.items()}))
    print('Results folder:',dest)

if __name__=='__main__': main()
