"""Replay existing offline evaluations against the original and freshness-patched snapshots."""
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
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
SOURCE = 'source/guarded_application_source.zip'
TASK = 'kailos/agents/task/personal_task_agent_service.py'
ORIGINAL = '789d3b14f9fcd58104ff92cc19cc32755ef7cc1d434c50818f92f6a5eac0b8c3'
PATCHED = '05c6724b1875e06afe5552cde6499b3bfcde4d7bc6fb57b55ddde3da4ade9465'
OLD = '        if age is None or float(age) > _task_evidence_max_state_age_sec():\n            return "state_too_old"'
NEW = '''        if age is None:
            return "state_too_old"

        age_value = float(age)

        if not math.isfinite(age_value) or age_value < 0:
            return "invalid_state_age"

        if age_value > _task_evidence_max_state_age_sec():
            return "state_too_old"'''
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--supplement', required=True, type=Path)
    parser.add_argument('--output-dir', type=Path, default=HERE / 'results_regression')
    args = parser.parse_args()
    archive = args.supplement.resolve()
    out = args.output_dir.resolve()
    if out.exists():
        parser.error('Output already exists; use --output-dir to choose a new directory.')
    if not archive.is_file():
        parser.error('Supplement not found')
    out.mkdir(parents=True)
    meta = {'started_utc': datetime.now(timezone.utc).isoformat(), 'python': platform.python_version(),
            'platform': platform.platform(), 'supplement_sha256': digest(archive.read_bytes()),
            'runner_sha256': digest(Path(__file__).read_bytes()), 'original_file_sha256': ORIGINAL,
            'patched_file_sha256': PATCHED, 'live_services': False, 'model_calls': False}
    reports = []
    with ZipFile(archive) as package, tempfile.TemporaryDirectory(prefix='kailos_regression_') as temp:
        matches = [name for name in package.namelist() if name.endswith(SOURCE) and 'memory_holdout_40/' not in name]
        if len(matches) != 1:
            raise RuntimeError('Expected one primary guarded source snapshot')
        prefix = matches[0][:-len(SOURCE)]
        raw = package.read(matches[0])
        meta['guarded_source_sha256'] = digest(raw)
        work = Path(temp)
        with ZipFile(io.BytesIO(raw)) as source:
            for member in source.infolist():
                path = PurePosixPath(member.filename)
                if path.is_absolute() or '..' in path.parts or '\\' in member.filename or ':' in member.filename:
                    raise RuntimeError('Unsafe source entry')
                source.extract(member, work)
        task = work / TASK
        original = task.read_bytes()
        if digest(original) != ORIGINAL:
            raise RuntimeError('Original source hash differs from the challenge run')
        text = original.decode('utf-8')
        nl = '\r\n' if '\r\n' in text else '\n'
        old = OLD.replace('\n', nl)
        if text.count(old) != 1:
            raise RuntimeError('Expected exactly one original guard')
        patched = text.replace(old, NEW.replace('\n', nl), 1).encode('utf-8')
        if digest(patched) != PATCHED:
            raise RuntimeError('Patched source hash differs from the successful challenge run')
        compile(patched, str(task), 'exec')
        fixtures = work / 'research' / 'evaluation'
        fixtures.mkdir(parents=True, exist_ok=True)
        for directory in (fixtures.parent, fixtures):
            (directory / '__init__.py').touch()
        meta['fixture_sha256'] = {}
        for name in package.namelist():
            if name.startswith(prefix + 'evaluation/') and name.endswith('.py') or name == prefix + 'contract_ablation/contract_ablation_evaluation.py':
                data = package.read(name)
                file = fixtures / PurePosixPath(name).name
                file.write_bytes(data)
                meta['fixture_sha256'][file.name] = digest(data)
        launcher = work / 'offline_launcher.py'
        launcher.write_text('import sys, runpy\n'
                            'def deny_network(event, args):\n'
                            '    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):\n'
                            '        raise RuntimeError("Network disabled for regression")\n'
                            'sys.addaudithook(deny_network)\n'
                            'module = sys.argv.pop(1)\n'
                            'if module.endswith("movement_provenance_regression"):\n'
                            '    import research.evaluation.integration_guard_evaluation\n'
                            'runpy.run_module(module, run_name="__main__")\n', encoding='utf-8')
        env = os.environ.copy()
        for key in list(env):
            if key.startswith(('TASK_EVIDENCE_', 'MEETING_MEMORY_', 'PYTHONPATH', 'PYTHONHOME')):
                env.pop(key)
        env.update(TASK_EVIDENCE_MIN_SAMPLES='3', TASK_EVIDENCE_MIN_DURATION_SEC='10', TASK_EVIDENCE_MAX_STATE_AGE_SEC='10')
        for label, module, extra, filename, reference, fields in SUITES:
            expected = read_rows(package.read(prefix + reference), fields)
            observed = {}
            errors = []
            for variant, data in [('original', original), ('hardened', patched)]:
                task.write_bytes(data)
                dest = out / variant / label
                dest.mkdir(parents=True)
                proc = subprocess.run([sys.executable, '-B', str(launcher), 'research.evaluation.' + module, *extra, '--output-dir', str(dest)], cwd=work, env=env, capture_output=True, encoding='utf-8', errors='replace')
                (dest / 'stdout.txt').write_text(proc.stdout, encoding='utf-8')
                (dest / 'stderr.txt').write_text(proc.stderr, encoding='utf-8')
                if proc.returncode != 0:
                    errors.append(f'{variant}: exit {proc.returncode}')
                try:
                    observed[variant] = read_rows((dest / filename).read_bytes(), fields)
                except (OSError, KeyError, ValueError) as exc:
                    errors.append(f'{variant}: {exc}')
            comparisons = []
            for case in sorted(set(expected) | set(observed.get('original', {})) | set(observed.get('hardened', {}))):
                ref = expected.get(case)
                before = observed.get('original', {}).get(case)
                after = observed.get('hardened', {}).get(case)
                comparisons.append({'case': case, 'archived': ref, 'original': before, 'hardened': after,
                                    'unchanged': ref is not None and ref == before == after})
            count = sum(row['unchanged'] for row in comparisons)
            report = {'suite': label, 'total': len(comparisons), 'unchanged': count, 'errors': errors,
                      'status': 'PASS' if count == len(comparisons) and not errors else 'FAIL', 'cases': comparisons}
            reports.append(report)
            print(f'{label}: {report["status"]} {count}/{len(comparisons)} unchanged', flush=True)
    total = sum(r['total'] for r in reports)
    unchanged = sum(r['unchanged'] for r in reports)
    passed = all(r['status'] == 'PASS' for r in reports)
    summary = {'scope': 'Selected existing offline suites; archived outcome versus original and patched replay',
               'total': total, 'unchanged': unchanged, 'all_suites_passed': passed, 'suites': reports}
    (out / 'regression_summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    meta['finished_utc'] = datetime.now(timezone.utc).isoformat()
    meta['exit_code'] = 0 if passed else 1
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
    print(f'Total: {unchanged}/{total} unchanged; results: {out}')
    return meta['exit_code']


if __name__ == '__main__':
    sys.exit(main())
