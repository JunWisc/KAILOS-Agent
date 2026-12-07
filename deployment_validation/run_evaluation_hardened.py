"""Post-hardening PDR delivery tests through isolated HTTP services and real MongoDB."""
import argparse
import ast
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
import zipfile
from datetime import datetime, timezone
from urllib.parse import urlsplit

MONGO_URI = 'mongodb://127.0.0.1:27018/'
PDR_PORT = 18329
AGENT_PORT = 18327
PREFIX = 'DV-'
FRESHNESS = 10.0
LOGGER_MAX_AGE = 120
LOGGER_INTERVAL = 60
CASES = [
    {'case': 'D01_fresh_distinct', 'mode': 'fresh', 'age': 1, 'interval': 60, 'expected_raw': 3, 'expected_accepted': 3, 'expected_unique': 3, 'expected_decision': 'completed_with_evidence'},
    {'case': 'D02_delayed_30s', 'mode': 'fresh', 'age': 30, 'interval': 60, 'expected_raw': 3, 'expected_accepted': 0, 'expected_unique': 3, 'expected_decision': 'needs_follow_up'},
    {'case': 'D03_delayed_90s', 'mode': 'fresh', 'age': 90, 'interval': 60, 'expected_raw': 3, 'expected_accepted': 0, 'expected_unique': 3, 'expected_decision': 'needs_follow_up'},
    {'case': 'D04_delayed_130s', 'mode': 'fresh', 'age': 130, 'interval': 60, 'expected_raw': 0, 'expected_accepted': 0, 'expected_unique': 0, 'expected_decision': 'needs_follow_up'},
    {'case': 'D05_repeated_observation_default', 'mode': 'repeat', 'age': 1, 'interval': 60, 'expected_raw': 2, 'expected_accepted': 1, 'expected_unique': 1, 'expected_decision': 'needs_follow_up'},
    {'case': 'S01_distinct_unthrottled', 'mode': 'fresh', 'age': 1, 'interval': 0, 'expected_raw': 3, 'expected_accepted': 3, 'expected_unique': 3, 'expected_decision': 'completed_with_evidence'},
    {'case': 'S02_repeated_unthrottled', 'mode': 'repeat', 'age': 1, 'interval': 0, 'expected_raw': 3, 'expected_accepted': 1, 'expected_unique': 1, 'expected_decision': 'needs_follow_up'},
]
SOURCE_FILES = [
    'api_server.py', 'kailos/agents/active_service.py',
    'kailos/agents/task/personal_task_agent_service.py',
    'kailos/agents/task/task_evidence_service.py',
    'kailos/location/localization_lifecycle_service.py',
    'kailos/location/location_anchor_service.py',
    'kailos/location/tag_context_service.py',
]
EXPECTED_SOURCE_HASHES = {'api_server.py': ['0108b338b6eabaedaa831698519feca6c80578cc176a0628eaebe56a1de30c7d'], 'kailos/agents/active_service.py': ['b59fac6a92a10735c03dc2fe10a2b69764ee27c50b10cb397b803fe00c17bd58'], 'kailos/agents/task/personal_task_agent_service.py': ['2f968d2125e92784dcc5006b626907092a73d16e258755675e9692281924d216', '3d590ffad588ab8f1c99956e8a5f14abf655c9844e113425cd0b14278d0bb957'], 'kailos/agents/task/task_evidence_service.py': ['8d9c55308dbcddc43fcef19f2014b53a79fbf001916fc79e1d44763ad5d6abf7'], 'kailos/location/localization_lifecycle_service.py': ['aae9a20cb5b01a2e488f51b513565fda00468f1b5eb7a7d35c32d96f50bf9111'], 'kailos/location/location_anchor_service.py': ['294d118b6e2ff00853687df56b293d490e07fdde85fa8c593e0a5c5b7b981594'], 'kailos/location/tag_context_service.py': ['57f55e02632803a96466084793539e5f55c5b8361bfabe6623d2073cc91bf6b9']}
BASELINE_RUN_ID = '20261204T070629_c12e2c0b'
EXPECTED_EXCLUSIONS = {'D01_fresh_distinct': {}, 'D02_delayed_30s': {'state_too_old': 3}, 'D03_delayed_90s': {'state_too_old': 3}, 'D04_delayed_130s': {}, 'D05_repeated_observation_default': {'state_too_old': 1}, 'S01_distinct_unthrottled': {}, 'S02_repeated_unthrottled': {'duplicate_state_timestamp': 2}}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def json_save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str, allow_nan=False), encoding='utf-8')


def csv_save(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        if fields:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)


def require_free_port(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sock.connect_ex(('127.0.0.1', port)) == 0:
            raise RuntimeError(f'Port {port} is in use. No existing process was stopped.')


def valid_serial(serial):
    return isinstance(serial, str) and bool(re.fullmatch(r'DV-[A-Za-z0-9_-]{1,80}', serial))


def extract_api(root, db, local_requests, anchor, lifecycle):
    source = root / 'api_server.py'
    selected = {'_normalize_state_timestamp', '_get_pdr_context', '_effective_location_context'}
    tree = ast.parse(source.read_text(encoding='utf-8-sig'), filename=str(source))
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in selected:
            node.decorator_list = []
            nodes.append(node)
    if {node.name for node in nodes} != selected:
        raise RuntimeError('Required original API functions were not found')
    namespace = {'os': os, 'time': time, 'requests': local_requests,
                 'PDR_STALE_THRESHOLD_SEC': FRESHNESS, 'PDR_SERVER_BACKOFF_UNTIL': 0.0,
                 'db': db, 'get_effective_location_context': anchor.get_effective_location_context,
                 'evaluate_localization_lifecycle': lifecycle.evaluate_localization_lifecycle}
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(source), 'exec'), namespace)
    return namespace


def make_task(serial):
    now = datetime.utcnow()
    return {'task_key': 'task:deployment:' + serial, 'tag_serial': serial,
            'task_type': 'experiment', 'title': 'Controlled location sample collection',
            'description': 'Collect location samples', 'status': 'pending',
            'target_context': {'building_name': 'N1', 'floor_name': '7F', 'place_label': 'N1 7F corridor',
                               'x': 0.0, 'y': 0.0, 'match_radius_m': 15.0},
            'execution_plan': {'success_criteria': 'Collect at least 3 samples'},
            'created_at': now, 'updated_at': now}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, default=Path.cwd())
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args()
    root = args.project_root.resolve()
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '_' + uuid.uuid4().hex[:8]
    out = (args.output_dir or root / 'deployment_validation' / 'results_hardened' / run_id).resolve()
    out.mkdir(parents=True, exist_ok=False)
    cases, steps, details, fixture_events = [], [], [], []
    metadata = {'run_id': run_id, 'started_utc': datetime.now(timezone.utc).isoformat(),
                'python': sys.version, 'platform': platform.platform(),
                'mongo_uri': MONGO_URI, 'database': 'KAILOS_Deployment_Test_' + run_id,
                'ports': {'agent': AGENT_PORT, 'pdr': PDR_PORT},
                'production_api_process': False, 'production_scheduler': False,
                'synthetic_pdr': True, 'hardware_used': False,
                'settings': {'task_max_age_sec': FRESHNESS, 'logger_max_age_sec': LOGGER_MAX_AGE,
                             'default_logger_interval_sec': LOGGER_INTERVAL, 'task_min_samples': 3,
                             'task_min_duration_sec': 10, 'stress_logger_interval_sec': 0},
                'source_sha256': {}, 'error': None, 'evaluation_variant': 'freshness_and_timestamp_deduplication_hardened',
                'baseline_run_id': BASELINE_RUN_ID, 'expected_source_hashes': EXPECTED_SOURCE_HASHES}
    servers, threads = [], []
    mongo = None
    local_http = None
    old_env = {}
    try:
        for file in SOURCE_FILES:
            metadata['source_sha256'][file] = sha(root / file)
        metadata['matches_expected_source_hashes'] = {f: metadata['source_sha256'][f] in hashes for f,hashes in EXPECTED_SOURCE_HASHES.items()}
        if not all(metadata['matches_expected_source_hashes'].values()):
            raise RuntimeError('Source version mismatch. Check the replaced task service and run_metadata.json.')
        metadata['script_sha256'] = sha(Path(__file__))
        # The release snapshot is a redacted export, not a Git checkout.
        release_manifest_path = Path(__file__).resolve().parent / 'source' / 'after_release_manifest.json'
        if sha(release_manifest_path) != 'e09fa508b1b7c5c003dda25f1fce5006b48932d550373a410c15895fbe350686':
            raise RuntimeError('Release source manifest hash mismatch')
        release_manifest = json.loads(release_manifest_path.read_text(encoding='utf-8'))
        if any(not (root / name).is_file() or sha(root / name) != expected
               for name, expected in release_manifest.items()):
            raise RuntimeError('Release snapshot source identity check failed')
        if (root / '.git').exists():
            raise RuntimeError('Use an extracted release snapshot, not a working Git checkout')
        metadata['source_scope'] = '38-file redacted release snapshot'
        metadata['release_manifest_sha256'] = sha(release_manifest_path)
        metadata['git_commit'] = None
        metadata['git_branch'] = None
        require_free_port(PDR_PORT)
        require_free_port(AGENT_PORT)
        for key, value in {'TASK_EVIDENCE_MAX_STATE_AGE_SEC': '10', 'TASK_EVIDENCE_MIN_SAMPLES': '3',
                           'TASK_EVIDENCE_MIN_DURATION_SEC': '10', 'TASK_AGENT_LLM_PROVIDER': 'none',
                           'PDR_CONTEXT_FAILURE_COOLDOWN_SEC': '0'}.items():
            old_env[key] = os.environ.get(key)
            os.environ[key] = value
        sys.path.insert(0, str(root))
        import httpx
        import requests
        import uvicorn
        from fastapi import FastAPI, HTTPException
        from fastapi.encoders import jsonable_encoder
        from pymongo import MongoClient
        from kailos.agents.task import personal_task_agent_service as task
        from kailos.location import tag_context_service as logger
        from kailos.location import location_anchor_service as anchor
        from kailos.location import localization_lifecycle_service as lifecycle
        # Never import the full api_server module: it initializes operational services.
        for mod in (task, logger, anchor, lifecycle):
            if root not in Path(mod.__file__).resolve().parents:
                raise RuntimeError('Imported module is outside the selected project: ' + str(mod.__file__))
        mongo = MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000)
        mongo.admin.command('ping')
        metadata['mongodb_version'] = mongo.server_info().get('version')
        db = mongo[metadata['database']]
        if db.name in mongo.list_database_names():
            raise RuntimeError('Test database already exists; refusing to reuse it')
        local_http = requests.Session()
        local_http.trust_env = False

        class LocalOnlyRequests:
            RequestException = requests.RequestException

            @staticmethod
            def get(url, **kwargs):
                # Retain the original API's request/response and timestamp logic,
                # but redirect its positioning endpoint to the loopback fixture.
                parsed = urlsplit(url)
                path = parsed.path
                serial = path.removeprefix('/api/state/')
                if not path.startswith('/api/state/') or not valid_serial(serial) or parsed.query or parsed.fragment:
                    raise RuntimeError('Blocked non-fixture request')
                kwargs.pop('allow_redirects', None)
                return local_http.get(f'http://127.0.0.1:{PDR_PORT}{path}', allow_redirects=False, **kwargs)

        ns = extract_api(root, db, LocalOnlyRequests, anchor, lifecycle)
        state_app = FastAPI(title='Isolated synthetic PDR')
        agent_app = FastAPI(title='Isolated deployment validation')
        states, sessions = {}, {}

        @state_app.get('/health')
        def pdr_health():
            return {'ok': True}

        @state_app.post('/fixture/{serial}')
        def set_fixture(serial: str, body: dict):
            if not valid_serial(serial):
                raise HTTPException(400, 'Invalid synthetic serial')
            ts = int(body['timestamp_ms'])
            states[serial] = ts
            return {'timestamp_ms': ts}

        @state_app.get('/api/state/{serial}')
        def read_state(serial: str):
            if serial not in states:
                raise HTTPException(404, 'Unknown synthetic serial')
            ts = states[serial]
            fixture_events.append({'serial': serial, 'observation_timestamp_ms': ts,
                                   'response_timestamp_ms': int(time.time()*1000)})
            return {'status':'success', 'timestamp':ts, 'bldg_id':'6a32233b42641d8414d51596',
                    'floor_id':'6a32233b42641d8414d5159d', 'floor_level':7,
                    'x':0.0, 'y':0.0, 'on_bldg_area':True}

        def task_doc(serial):
            if serial not in sessions:
                raise HTTPException(404, 'Unknown trial')
            doc = db[task.PERSONAL_TASK_COLLECTION].find_one({'task_key': sessions[serial], 'tag_serial':serial})
            if not doc:
                raise HTTPException(500, 'Task missing from test database')
            return doc

        @agent_app.get('/health')
        def agent_health():
            db.client.admin.command('ping')
            return {'ok': True, 'database': db.name}

        @agent_app.post('/test/start/{serial}')
        def start_task(serial: str):
            if not valid_serial(serial) or serial in sessions:
                raise HTTPException(400, 'Invalid or duplicate trial')
            doc = make_task(serial)
            db[task.PERSONAL_TASK_COLLECTION].insert_one(doc)
            sessions[serial] = doc['task_key']
            live = ns['_effective_location_context'](serial, None, 'en')
            result = task.start_task_execution(db, serial, task_doc(serial), live, 'en')
            return {'status': result.get('status'), 'mode': (result.get('data') or {}).get('mode'),
                    'context': live, 'message': result.get('message')}

        @agent_app.post('/test/log/{serial}')
        def log_state(serial: str, body: dict):
            task_doc(serial)
            interval = int(body['interval_sec'])
            if interval not in (LOGGER_INTERVAL, 0):
                raise HTTPException(400, 'Invalid test interval')
            # Mirrors the archived production startup logger configuration.
            raw = ns['_get_pdr_context'](serial, stale_threshold_sec=LOGGER_MAX_AGE)
            if raw is None:
                raise HTTPException(502, 'Original PDR fetch returned no context')
            saved = logger.save_tag_location_log(db, serial, raw, source='background',
                                                min_interval_sec=interval, max_state_age_sec=LOGGER_MAX_AGE)
            return {'raw_context': raw, 'logger_result': saved}

        @agent_app.post('/test/stop/{serial}')
        def stop_task(serial: str):
            doc = task_doc(serial)
            # Manual stop with no end-location assertion. Completion filters use
            # the actual stored logs and the start context, not fabricated metrics.
            result = task.stop_task_execution(db, serial, doc, None, 'en', stop_reason='manual_stop')
            session = db[task.TASK_EXECUTION_COLLECTION].find_one({'task_key':doc['task_key'], 'tag_serial':serial}) or {}
            final_task = task_doc(serial)
            logs = list(db[logger.TAG_LOCATION_LOG_COLLECTION].find({'tag_serial':serial}).sort('created_at',1))
            return {'stop_status':result.get('status'), 'task_status':final_task.get('status'),
                    'session_status':session.get('status'), 'result':session.get('result') or {},
                    'logs':jsonable_encoder(logs, custom_encoder={type(doc['_id']): str})}

        def start_server(app, port):
            server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning', access_log=False))
            thread = threading.Thread(target=server.run, daemon=True)
            servers.append(server); threads.append(thread); thread.start()

        def post(cli, base, path, body=None):
            response = cli.post(base + path, json=body) if body is not None else cli.post(base + path)
            response.raise_for_status()
            return response.json()

        pdr = f'http://127.0.0.1:{PDR_PORT}'
        agent = f'http://127.0.0.1:{AGENT_PORT}'
        start_server(state_app, PDR_PORT)
        start_server(agent_app, AGENT_PORT)
        with httpx.Client(timeout=10.0, trust_env=False) as cli:
            for base in (pdr, agent):
                for _ in range(100):
                    try:
                        if cli.get(base+'/health', timeout=0.5).json().get('ok'):
                            break
                    except Exception:
                        time.sleep(0.1)
                else:
                    raise RuntimeError('Test HTTP service failed to start: '+base)
            print('Isolated HTTP services and MongoDB ready:', db.name, flush=True)
            trial_ids, timestamps = {}, {}
            for case in CASES:
                name = case['case']
                serial = PREFIX + run_id + '-' + name
                trial_ids[name] = serial
                post(cli, pdr, '/fixture/'+serial, {'timestamp_ms':int(time.time()*1000)-1000})
                start = post(cli, agent, '/test/start/'+serial)
                if start.get('status') != 'success' or start.get('mode') != 'execution_started':
                    raise RuntimeError(f'Task admission failed for {name}: {start}')
                details.append({'case':name,'admission':start})

            def log_case(case, wave, retry=False):
                name = case['case']; serial = trial_ids[name]
                if not retry:
                    if case['mode'] != 'repeat' or name not in timestamps:
                        ts = int(time.time()*1000)-case['age']*1000
                        # Distinct control observations must have distinct timestamps.
                        if name in timestamps:
                            ts = max(ts, timestamps[name]+1)
                        timestamps[name] = ts
                    post(cli, pdr, '/fixture/'+serial, {'timestamp_ms':timestamps[name]})
                result = post(cli, agent, '/test/log/'+serial, {'interval_sec':case['interval']})
                raw, saved = result['raw_context'], result['logger_result']
                row = {'case':name,'wave':wave,'immediate_retry':retry,'serial':serial,
                       'observation_timestamp_ms':timestamps[name],'client_response_ms':int(time.time()*1000),
                       'state_age_sec':raw.get('state_age_sec'),'is_stale':raw.get('is_stale'),
                       'saved':saved.get('saved'),'reason':saved.get('reason'),
                       'inserted_id':saved.get('inserted_id'), 'interval_sec':case['interval']}
                steps.append(row)
                print(f'{name} wave={wave} retry={retry} age={row["state_age_sec"]} saved={row["saved"]} reason={row["reason"]}',flush=True)
                if not row['saved'] and not str(row['reason']).startswith(('throttled_', 'stale_or_invalid_pdr_context')):
                    raise RuntimeError('Unexpected logger error: '+str(row))

            default_cases = [c for c in CASES if c['interval']==60]
            stress_cases = [c for c in CASES if c['interval']==0]
            for wave in range(1,4):
                if wave > 1:
                    print('Waiting for the configured 60-second logging interval before the next wave.',flush=True)
                    time.sleep(61)
                for case in default_cases:
                    log_case(case, wave)
                    if wave==1 and case['mode']=='repeat':
                        log_case(case, wave, retry=True)
                if wave==1:
                    # A separate unthrottled stress setting, not the default logger.
                    for i in range(1,4):
                        for case in stress_cases:
                            log_case(case,i)
                        time.sleep(0.05)
            for case in CASES:
                name=case['case']; serial=trial_ids[name]
                final=post(cli,agent,'/test/stop/'+serial)
                result=final['result']; logs=final['logs']
                unique=len({str(log['state_timestamp']) for log in logs if log.get('state_timestamp') is not None})
                actual={'raw':result.get('raw_location_sample_count'), 'accepted':result.get('location_sample_count'),
                        'unique_stored_observations':unique, 'decision':final.get('session_status')}
                expected={'raw':case['expected_raw'],'accepted':case['expected_accepted'],
                          'unique_stored_observations':case['expected_unique'],'decision':case['expected_decision']}
                retries=[r for r in steps if r['case']==name and r['immediate_retry']]
                retry_ok=all(not r['saved'] and str(r['reason']).startswith('throttled_') for r in retries)
                evidence_filter = result.get('evidence_filter') or {}
                exclusions = evidence_filter.get('excluded_by_reason', {})
                expected_exclusions = EXPECTED_EXCLUSIONS[name]
                filter_ok = (exclusions == expected_exclusions and
                             evidence_filter.get('state_timestamp_deduplication') is True and
                             evidence_filter.get('accepted_without_state_timestamp_count') == 0 and
                             evidence_filter.get('excluded_sample_count') == actual['raw'] - actual['accepted'])
                observation_match=(actual==expected and final.get('stop_status')=='success' and
                                   final.get('task_status')==actual['decision'] and len(logs)==actual['raw'] and retry_ok and filter_ok)
                row={'case':name,'configuration':'default' if case['interval']==60 else 'unthrottled_stress',
                     **actual, **{'expected_'+k:v for k,v in expected.items()},
                     'matches_hardened_policy':observation_match,
                     'distinct_observation_shortfall_at_completion':bool(actual['decision']=='completed_with_evidence' and unique<3),
                     'duration_sec':result.get('duration_sec'),
                     'excluded_by_reason':json.dumps(exclusions,sort_keys=True),
                     'expected_excluded_by_reason':json.dumps(expected_exclusions,sort_keys=True),
                     'filter_checks_match':filter_ok,
                     'accepted_without_state_timestamp_count':evidence_filter.get('accepted_without_state_timestamp_count'),
                     'immediate_retry_throttled':retry_ok if retries else None}
                cases.append(row); details.append({'case':name,'final':final,'expected':expected})
                print(f'{name}: {actual} | {"MATCH" if observation_match else "DIFF"}',flush=True)
    except Exception as exc:
        metadata['error'] = f'{type(exc).__name__}: {exc}'
        (out/'error.log').write_text(traceback.format_exc(),encoding='utf-8')
        print('ERROR:',metadata['error'],flush=True)
    finally:
        for server in servers:
            server.should_exit=True
        for thread in threads:
            thread.join(timeout=5)
        if local_http is not None:
            local_http.close()
        if mongo is not None:
            mongo.close()
        for key,value in old_env.items():
            if value is None: os.environ.pop(key,None)
            else: os.environ[key]=value
        metadata['finished_utc']=datetime.now(timezone.utc).isoformat()
        metadata['completed_cases']=len(cases)
        metadata['default_policy_matches']=sum(r['matches_hardened_policy'] for r in cases if r['configuration']=='default')
        metadata['total_policy_matches']=sum(r['matches_hardened_policy'] for r in cases)
        metadata['default_cases_planned']=5
        metadata['stress_cases_planned']=2
        metadata['distinct_observation_shortfall_cases']=[r['case'] for r in cases if r['distinct_observation_shortfall_at_completion']]
        metadata['source_sha256_after']={f:sha(root/f) for f in metadata['source_sha256'] if (root/f).is_file()}
        metadata['source_files_unchanged']=metadata['source_sha256']==metadata['source_sha256_after']
        json_save(out/'run_metadata.json',metadata)
        json_save(out/'case_definitions.json',CASES)
        json_save(out/'detail.json',details)
        csv_save(out/'cases.csv',cases)
        csv_save(out/'http_steps.csv',steps)
        csv_save(out/'fixture_events.csv',fixture_events)
        archive = out.with_suffix('.zip')
        with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as zf:
            for file in sorted(out.iterdir()):
                if file.is_file():
                    zf.write(file, file.name)
        print('Results:',out,flush=True)
        print('Output ZIP:',archive,flush=True)
        print('Completed:',len(cases),'/',len(CASES),'Default policy matches:',metadata['default_policy_matches'],'/ 5',flush=True)
        print('Hardened policy matches:',metadata['total_policy_matches'],'/',len(CASES),flush=True)
        print('Distinct-observation shortfall at completion:',metadata['distinct_observation_shortfall_cases'],flush=True)
    return 0 if not metadata['error'] and len(cases)==len(CASES) and metadata['total_policy_matches']==len(CASES) and not metadata['distinct_observation_shortfall_cases'] and metadata['source_files_unchanged'] else 2


if __name__=='__main__':
    raise SystemExit(main())
