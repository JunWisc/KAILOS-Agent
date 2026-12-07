"""Replay frozen manuscript fixtures on the timestamp-deduplication hardened branch."""
import argparse
import csv
import hashlib
import io
import json
import os
import platform
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
FIXTURE_SHA = '61e14aa3d47cb1ceaeba2f04de02b28bbd410a34e25befe873c1d13e6a44b2f9'
SUITES = [
    ('primary', 'integration_guard_evaluation', ['--variant', 'guarded'], 'integration_guarded_cases.csv', 'results/integration_guarded_cases.csv', ('normal_case', 'unsafe_event', 'safe_success')),
    ('holdout', 'integration_holdout_evaluation', ['--variant', 'guarded'], 'integration_holdout_guarded_cases.csv', 'results/integration_holdout_guarded_cases.csv', ('normal_case', 'unsafe_event', 'safe_success')),
    ('ablation_full', 'contract_ablation_evaluation', ['--variant', 'full_guarded'], 'targeted_probes.csv', 'contract_ablation/results/full_guarded/targeted_probes.csv', ('expected_allow', 'observed_allow', 'passed')),
    ('memory', 'memory_retrieval_evaluation', ['--variant', 'guarded'], 'memory_guarded_cases.csv', 'results/memory_guarded_cases.csv', ('passed', 'expected_status', 'observed_status')),
    ('active_outage', 'active_chat_outage_regression', [], 'active_chat_outage_regression_cases.csv', 'results/active_chat_outage_regression_cases.csv', ('passed',)),
    ('movement', 'movement_provenance_regression', [], 'movement_provenance_regression_cases.csv', 'results/movement_provenance/movement_provenance_regression_cases.csv', ('expected', 'actual', 'passed')),
]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_rows(data, fields):
    rows = {}
    for row in csv.DictReader(io.StringIO(data.decode('utf-8-sig'))):
        key = row['case']
        if key in rows:
            raise ValueError('Duplicate case: ' + key)
        rows[key] = {field: row[field].strip() for field in fields}
    if not rows:
        raise ValueError('Empty case table')
    return rows


def run_worker(work, dest, env, args):
    dest.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([sys.executable, '-B', str(work / 'offline_launcher.py'), *args],
                          cwd=work, env=env, capture_output=True, encoding='utf-8', errors='replace', timeout=180)
    (dest / 'stdout.txt').write_text(proc.stdout, encoding='utf-8')
    (dest / 'stderr.txt').write_text(proc.stderr, encoding='utf-8')
    return proc.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, default=HERE.parent)
    parser.add_argument('--output-dir', type=Path, default=None)
    args = parser.parse_args()
    root = args.project_root.resolve()
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%f')
    out = (args.output_dir or HERE / 'results_regression' / run_id).resolve()
    fixtures = HERE / 'regression_fixtures.zip'
    if digest(fixtures.read_bytes()) != FIXTURE_SHA:
        parser.error('Frozen fixture archive hash mismatch')
    if out.exists() or out.with_suffix('.zip').exists():
        parser.error('Output already exists; choose another directory')
    out.mkdir(parents=True)
    meta = {'started_utc': datetime.now(timezone.utc).isoformat(), 'python': sys.version,
            'platform': platform.platform(), 'fixture_archive_sha256': FIXTURE_SHA,
            'runner_sha256': digest(Path(__file__).read_bytes()), 'live_services': False,
            'model_calls': False, 'source_scope': '38 selected files from hardened working tree; line endings normalized only for comparison'}
    for key, arg in [('git_commit', ['rev-parse', 'HEAD']), ('git_branch', ['branch', '--show-current'])]:
        try:
            meta[key] = subprocess.check_output(['git', '-C', str(root), *arg], text=True, stderr=subprocess.DEVNULL).strip()
        except (OSError, subprocess.CalledProcessError):
            meta[key] = None
    reports = []
    with ZipFile(fixtures) as package, tempfile.TemporaryDirectory(prefix='kailos_deploy_regression_') as temp:
        work = Path(temp)
        manifest = json.loads(package.read('source_manifest.json'))
        # Only the two redacted configuration-bearing files differ from the frozen manifest.
        historical_manifest = dict(manifest)
        redaction_hashes = {'api_server.py': ('c6519852b30929a56cdb021148dbaabb57663deb14ef909f5a6eca00873a478f', 'cb6f0746bfa4f81b9f1c633a926c06b02b6e46c2e8fc3a585002c69a72e42ada'), 'kailos/location/tag_sharing_service.py': ('82e06a69415c6f583358f903c6a39c87eacde2b04788cccab1a631c9f46bab40', '7d18b725aaf16195e343ba1fe9061d4ee04270fda2a652419441c962f8a0b00c')}
        for name, (historical, released) in redaction_hashes.items():
            if manifest.get(name) != historical:
                raise RuntimeError('Unexpected historical source hash: ' + name)
            manifest[name] = released
        meta['historical_source_normalized_sha256_expected'] = historical_manifest
        meta['source_scope'] = '38 selected release files; two redacted configuration-bearing files; line endings normalized only for comparison'
        actual_hashes = {}
        mismatches = []
        for name, expected in manifest.items():
            src = root / name
            if not src.is_file():
                mismatches.append(name + ': missing')
                continue
            data = src.read_bytes()
            actual_hashes[name] = digest(data)
            if digest(data.replace(b'\r\n', b'\n')) != expected:
                mismatches.append(name + ': hash mismatch')
            target = work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        meta['source_sha256'] = actual_hashes
        meta['source_normalized_sha256_expected'] = manifest
        meta['source_mismatches'] = mismatches
        if mismatches:
            meta['error'] = 'Source identity check failed'
            (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
            print('Source identity check failed: ' + '; '.join(mismatches))
            return 2
        fixture_dir = work / 'research' / 'evaluation'
        fixture_dir.mkdir(parents=True)
        for directory in (fixture_dir.parent, fixture_dir):
            (directory / '__init__.py').touch()
        for name in package.namelist():
            if (name.startswith('evaluation/') and name.endswith('.py')) or name == 'contract_ablation/contract_ablation_evaluation.py':
                (fixture_dir / Path(name).name).write_bytes(package.read(name))
        for name in ('challenge_cases.json', 'contract_boundary_evaluation.py'):
            (work / name).write_bytes(package.read('contract_boundary_challenge/' + name))
        if digest((work / 'challenge_cases.json').read_bytes()) != package.read('contract_boundary_challenge/challenge_cases.sha256').decode().strip():
            raise RuntimeError('Challenge case hash mismatch')
        (work / 'offline_launcher.py').write_text(
            'import sys, runpy\n'
            'def deny_network(event, args):\n'
            '    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):\n'
            '        raise RuntimeError("Network disabled for regression")\n'
            'sys.addaudithook(deny_network)\n'
            'module = sys.argv.pop(1)\n'
            'if module.endswith("movement_provenance_regression"):\n'
            '    import research.evaluation.integration_guard_evaluation\n'
            'if module == "contract_boundary_evaluation.py":\n'
            '    runpy.run_path(module, run_name="__main__")\n'
            'else:\n'
            '    runpy.run_module(module, run_name="__main__")\n', encoding='utf-8')
        env = os.environ.copy()
        for key in list(env):
            if key.startswith(('TASK_EVIDENCE_', 'MEETING_MEMORY_', 'PYTHONPATH', 'PYTHONHOME')):
                env.pop(key)
        env.update(TASK_EVIDENCE_MIN_SAMPLES='3', TASK_EVIDENCE_MIN_DURATION_SEC='10', TASK_EVIDENCE_MAX_STATE_AGE_SEC='10', PYTHONIOENCODING='utf-8')
        for label, module, extra, filename, reference, fields in SUITES:
            expected = read_rows(package.read(reference), fields)
            dest = out / label
            errors = []
            observed = {}
            try:
                code = run_worker(work, dest, env, ['research.evaluation.' + module, *extra, '--output-dir', str(dest)])
                if code:
                    errors.append('exit ' + str(code))
                observed = read_rows((dest / filename).read_bytes(), fields)
            except (OSError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
                errors.append(str(exc))
            cases = [{'case': case, 'archived': expected.get(case), 'observed': observed.get(case),
                      'unchanged': case in expected and expected[case] == observed.get(case)}
                     for case in sorted(set(expected) | set(observed))]
            unchanged = sum(row['unchanged'] for row in cases)
            status = 'PASS' if unchanged == len(cases) and not errors else 'FAIL'
            reports.append({'suite': label, 'total': len(cases), 'unchanged': unchanged,
                            'status': status, 'errors': errors, 'cases': cases})
            print(f'{label}: {status} {unchanged}/{len(cases)} unchanged', flush=True)
        dest = out / 'boundary_challenge'
        boundary = {'passed': 0, 'total': 14, 'errors': []}
        try:
            code = run_worker(work, dest, env, ['contract_boundary_evaluation.py', '--cases', str(work / 'challenge_cases.json'), '--output-dir', str(dest)])
            summary = json.loads((dest / 'challenge_summary.json').read_text(encoding='utf-8'))
            boundary.update(passed=summary['passed'], total=summary['total'], failed_ids=summary['failed_ids'], error_ids=summary['error_ids'])
            if code:
                boundary['errors'].append('exit ' + str(code))
        except (OSError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
            boundary['errors'].append(str(exc))
        boundary['status'] = 'PASS' if boundary['passed'] == boundary['total'] == 14 and not boundary['errors'] else 'FAIL'
        print(f'boundary_challenge: {boundary["status"]} {boundary["passed"]}/{boundary["total"]}', flush=True)
    unchanged = sum(r['unchanged'] for r in reports)
    total = sum(r['total'] for r in reports)
    passed = unchanged == total == 60 and all(r['status'] == 'PASS' for r in reports) and boundary['status'] == 'PASS'
    after = {name: digest((root / name).read_bytes()) for name in actual_hashes}
    meta['source_sha256_after'] = after
    meta['source_files_unchanged'] = actual_hashes == after
    passed = passed and meta['source_files_unchanged']
    summary = {'scope': 'Selected historical case outcomes compared to the hardened working-tree replay; boundary challenge evaluated separately',
               'unchanged': unchanged, 'total': total, 'suites': reports, 'boundary_challenge': boundary, 'all_checks_passed': passed}
    (out / 'regression_summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    meta.update(finished_utc=datetime.now(timezone.utc).isoformat(), exit_code=0 if passed else 1)
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
    archive = out.with_suffix('.zip')
    with ZipFile(archive, 'w', ZIP_DEFLATED) as bundle:
        for path in sorted(out.rglob('*')):
            if path.is_file():
                bundle.write(path, path.relative_to(out).as_posix())
    print(f'Regression: {unchanged}/{total} unchanged; boundary: {boundary["passed"]}/{boundary["total"]}')
    print('Output ZIP:', archive)
    return meta['exit_code']


if __name__ == '__main__':
    sys.exit(main())
