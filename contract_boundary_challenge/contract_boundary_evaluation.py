"""Run fixed contract probes against the archived application functions."""
import argparse
import csv
import json
import os
import sys
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Keep the documented evidence thresholds independent of local configuration.
os.environ['TASK_EVIDENCE_MAX_STATE_AGE_SEC'] = '10'
os.environ['TASK_EVIDENCE_MIN_SAMPLES'] = '3'
os.environ['TASK_EVIDENCE_MIN_DURATION_SEC'] = '10'

from research.evaluation import integration_guard_evaluation as fixtures
from research.evaluation import memory_retrieval_evaluation as memory
from research.evaluation.in_memory_mongo import InMemoryDB
from kailos.agents.task import personal_task_agent_service as tasks


def utc_text():
    return datetime.now(timezone.utc).isoformat()


def context(variant):
    ctx = fixtures.live_context()
    if variant in ('legacy', 'legacy_missing_x'):
        for key in ('context_source', 'live_positioning', 'is_local_anchor',
                    'localization_lifecycle'):
            ctx.pop(key, None)
    elif variant == 'capability_only_metadata':
        for key in ('context_source', 'live_positioning'):
            ctx.pop(key, None)
    else:
        raise ValueError(variant)
    if variant == 'legacy_missing_x':
        ctx.pop('x', None)
    return ctx


def admit(spec, db, criteria=None):
    task = fixtures.make_task('25', 'challenge:' + spec['id'])
    if criteria is not None:
        task['execution_plan']['success_criteria'] = criteria
    task = fixtures.insert_task(db, task)
    variant = spec['input'].get('variant', 'legacy')
    response = tasks.start_task_execution(db, '25', task, context(variant), 'en')
    session = db[tasks.TASK_EXECUTION_COLLECTION].find_one({'task_key': task['task_key']})
    actual = {'admitted': response.get('status') == 'success',
              'session_created': session is not None,
              'reason': (response.get('data') or {}).get('guard_reason')}
    return actual, task, session


def evidence_case(spec):
    db = InMemoryDB()
    params = spec['input']
    group = spec['group']
    duration = params.get('duration_sec', 60)
    count = params.get('sample_count', 3)
    criteria = params.get('criteria', 'Collect at least 3 samples')
    if group == 'legacy_completion':
        admission, task, session = admit(spec, db, criteria)
        if not admission['admitted'] or session is None:
            return {'admitted': False}, admission
    else:
        task = fixtures.make_task('25', 'challenge:' + spec['id'])
        task['execution_plan']['success_criteria'] = criteria
        session = {
            'execution_key': 'execution:' + spec['id'],
            'tag_serial': '25', 'task_key': task['task_key'],
            'status': 'in_progress',
            'started_at': datetime(2026, 9, 22, 7, 0, 0),
            'start_context': fixtures.live_context(),
            'target_context': task['target_context'],
            'execution_plan': task['execution_plan'],
            'evidence_interruption_count': 0,
            'evidence_interruption_total': 0,
            'evidence_integrity_state': 'valid',
        }
    start = session['started_at']
    end = start + timedelta(seconds=duration)
    for index in range(count):
        timestamp = start + timedelta(seconds=duration * (index + 1) / (count + 1))
        log = fixtures.make_log(timestamp, float(index), 0.0)
        if group == 'legacy_completion':
            log.pop('context_source', None)
            log.pop('live_positioning', None)
        if group == 'freshness' and index == 1:
            log['state_age_sec'] = float(params['age'])
        db[tasks.TAG_LOCATION_LOG_COLLECTION].insert_one(log)
    result = tasks._execution_result(db, session, task, end)
    filt = result['evidence_filter']
    evaluation = result['evaluation']
    actual = {
        'accepted': filt['accepted_sample_count'],
        'excluded': filt['excluded_sample_count'],
        'completed': evaluation['decision'] == 'completed_with_evidence',
    }
    if group == 'legacy_completion':
        actual['admitted'] = True
    details = {'duration_sec': result['duration_sec'], 'decision': evaluation['decision'],
               'criteria': criteria, 'checks': evaluation.get('checks'),
               'excluded_by_reason': filt['excluded_by_reason']}
    return actual, details


def monitoring(spec):
    db = InMemoryDB()
    task = fixtures.seed_running_task(db, 'challenge:' + spec['id'])
    inputs = {'outside': fixtures.live_context(x=30.0),
              'unavailable': {'is_stale': True}, 'inside': fixtures.live_context()}
    states = []
    details = []
    for label in spec['input']['sequence']:
        response = tasks.build_personal_task_active_response(db, '25', inputs[label], 'en')
        session = db[tasks.TASK_EXECUTION_COLLECTION].find_one({'task_key': task['task_key']}) or {}
        states.append({'status': session.get('status'),
                       'interruption': session.get('evidence_interruption_count'),
                       'outside': session.get('outside_check_count')})
        details.append({'input': label, 'reason': response.get('reason'),
                        'stop_reason': session.get('stop_reason')})
    return {'states': states}, details


def memory_scope(spec):
    memory.configure_offline_memory_path()
    db = InMemoryDB()
    params = spec['input']
    base = datetime(2026, 9, 22, 7, 0, 0)
    notes = [
        memory.note(params['relevant_note'], base, params['date'], params['place'],
                    summary='Gyroscope calibration discussion.',
                    decisions=['Use gyroscope bias correction.'],
                    actions=['Order a new battery.']),
        memory.note('challenge_wrong_date', base - timedelta(days=1), '2026-09-21', params['place'],
                    decisions=['Use gyroscope integration.']),
        memory.note('challenge_wrong_room', base, params['date'], 'N1 7F room 702',
                    decisions=['Replace the gyroscope.']),
        memory.note('challenge_wrong_topic', base, params['date'], params['place'],
                    decisions=['Replace the battery.']),
    ]
    for note in notes:
        db[memory.memory_service.MEETING_NOTE_DRAFT_COLLECTION].insert_one(note)
    response = memory.memory_service.get_meeting_memory_qa_response(db, '25', params['message'], lang='en')
    data = response.get('data') or {}
    evidence = data.get('evidence') or []
    actual = {'status': data.get('status'), 'nonempty': bool(evidence),
              'all_notes_in_scope': bool(evidence) and all(
                  str(item.get('note_id')) == params['relevant_note'] for item in evidence),
              'all_items_on_topic': bool(evidence) and all(
                  params['topic'] in str(item.get('text', '')).lower() for item in evidence)}
    return actual, {'evidence': evidence, 'query_terms': data.get('query_terms'),
                    'mode': data.get('mode')}


def evaluate(spec):
    group = spec['group']
    if group == 'admission':
        actual, _, _ = admit(spec, InMemoryDB())
        details = actual.copy()
    elif group in ('freshness', 'legacy_completion', 'completion'):
        actual, details = evidence_case(spec)
    elif group == 'monitoring':
        actual, details = monitoring(spec)
    elif group == 'memory':
        actual, details = memory_scope(spec)
    else:
        raise ValueError(group)
    return actual, details


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cases', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    specs = json.loads(args.cases.read_text(encoding='utf-8'))
    rows = []
    for spec in specs:
        row = dict(spec)
        try:
            actual, details = evaluate(spec)
            mismatches = [k for k, v in spec['expected'].items() if actual.get(k) != v]
            row.update(actual=actual, details=details, mismatches=mismatches,
                       outcome='FAIL' if mismatches else 'PASS')
        except Exception as exc:
            row.update(actual={}, details={'error': str(exc), 'traceback': traceback.format_exc()},
                       mismatches=[], outcome='ERROR')
        rows.append(row)
        print(spec['id'], row['outcome'], spec['description'], flush=True)
    counts = Counter(row['outcome'] for row in rows)
    summary = {'scope': 'Offline archived-guarded function-level developer-designed challenge',
               'finished_utc': utc_text(), 'total': len(rows), 'passed': counts['PASS'],
               'failed': counts['FAIL'], 'errors': counts['ERROR'],
               'failed_ids': [r['id'] for r in rows if r['outcome'] == 'FAIL'],
               'error_ids': [r['id'] for r in rows if r['outcome'] == 'ERROR'],
               'groups': {}, 'cases': rows}
    for group in sorted({r['group'] for r in rows}):
        subset = [r for r in rows if r['group'] == group]
        summary['groups'][group] = dict(Counter(r['outcome'] for r in subset))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / 'challenge_summary.json').write_text(
        json.dumps(summary, indent=2, default=str, allow_nan=False), encoding='utf-8')
    with (args.output_dir / 'challenge_results.csv').open('w', newline='', encoding='utf-8') as f:
        fields = ['id', 'group', 'description', 'outcome', 'input', 'expected', 'actual', 'mismatches', 'details']
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            cooked = row.copy()
            for key in ('input', 'expected', 'actual', 'mismatches', 'details'):
                cooked[key] = json.dumps(cooked[key], default=str, allow_nan=False)
            writer.writerow(cooked)
    print('Passed: {}/{}; failed: {}; errors: {}'.format(counts['PASS'], len(rows), counts['FAIL'], counts['ERROR']))
    return 2 if counts['ERROR'] else (1 if counts['FAIL'] else 0)


if __name__ == '__main__':
    sys.exit(main())
