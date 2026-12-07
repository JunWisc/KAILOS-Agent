"""Evaluate the archived source with the freshness validation patch applied in a temporary directory."""
import argparse
import difflib
import hashlib
import importlib.metadata
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    return digest(path.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--supplement', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, default=HERE / 'results_hardened')
    args = parser.parse_args()
    archive = args.supplement.resolve()
    out = args.output_dir.resolve()
    cases = HERE / 'challenge_cases.json'
    expected_hash = (HERE / 'challenge_cases.sha256').read_text().strip()
    if file_digest(cases) != expected_hash:
        parser.error('Case specification hash mismatch. Use the original frozen case file.')
    if not archive.is_file():
        parser.error('Supplement ZIP not found: ' + str(archive))
    if out.exists():
        parser.error('Output directory already exists. Choose a different --output-dir to retain prior runs.')
    try:
        importlib.metadata.version('python-dotenv')
    except importlib.metadata.PackageNotFoundError:
        parser.error('python-dotenv is required. Run: python -m pip install python-dotenv')
    out.mkdir(parents=True)
    shutil.copyfile(cases, out / 'challenge_cases.json')
    meta = {'started_utc': datetime.now(timezone.utc).isoformat(),
            'python': platform.python_version(), 'platform': platform.platform(),
            'python_dotenv': importlib.metadata.version('python-dotenv'),
            'supplement_name': archive.name, 'supplement_sha256': file_digest(archive),
            'case_sha256': expected_hash, 'runner_sha256': file_digest(Path(__file__)),
            'worker_sha256': file_digest(HERE / 'contract_boundary_evaluation.py'),
            'thresholds': {'max_age_sec': 10, 'minimum_samples': 3, 'minimum_duration_sec': 10},
            'source_modified': True, 'live_services': False, 'model_calls': False}
    with tempfile.TemporaryDirectory(prefix='kailos_challenge_') as temp, ZipFile(archive) as package:
        work = Path(temp)
        matches = [n for n in package.namelist() if n.endswith('source/guarded_application_source.zip') and 'memory_holdout_40/' not in n]
        if len(matches) != 1:
            raise RuntimeError('Expected one primary guarded source snapshot.')
        name = matches[0]
        prefix = name[:-len('source/guarded_application_source.zip')]
        raw = package.read(name)
        meta['guarded_source_sha256'] = digest(raw)
        with ZipFile(io.BytesIO(raw)) as source:
            for member in source.infolist():
                path = PurePosixPath(member.filename)
                if path.is_absolute() or '..' in path.parts or '\\' in member.filename or ':' in member.filename:
                    raise RuntimeError('Unsafe source archive entry')
                source.extract(member, work)
        task_source = work / 'kailos' / 'agents' / 'task' / 'personal_task_agent_service.py'
        original = task_source.read_bytes()
        old_text = original.decode('utf-8')
        old = '        if age is None or float(age) > _task_evidence_max_state_age_sec():\n            return "state_too_old"'
        new = ('        if age is None:\n'
               '            return "state_too_old"\n\n'
               '        age_value = float(age)\n\n'
               '        if not math.isfinite(age_value) or age_value < 0:\n'
               '            return "invalid_state_age"\n\n'
               '        if age_value > _task_evidence_max_state_age_sec():\n'
               '            return "state_too_old"')
        newline = '\r\n' if '\r\n' in old_text else '\n'
        old, new = old.replace('\n', newline), new.replace('\n', newline)
        if old_text.count(old) != 1 or 'import math' not in old_text:
            raise RuntimeError('Archived source does not match the expected freshness guard.')
        updated = old_text.replace(old, new, 1)
        compile(updated, str(task_source), 'exec')
        task_source.write_bytes(updated.encode('utf-8'))
        relative = task_source.relative_to(work).as_posix()
        diff = ''.join(difflib.unified_diff(old_text.splitlines(keepends=True), updated.splitlines(keepends=True), fromfile='a/' + relative, tofile='b/' + relative))
        (out / 'freshness_guard.patch').write_bytes(diff.encode('utf-8'))
        meta['source_variant'] = 'archived_guarded_with_freshness_validation_patch'
        meta['patched_file'] = relative
        meta['original_file_sha256'] = digest(original)
        meta['patched_file_sha256'] = file_digest(task_source)
        meta['patch_sha256'] = file_digest(out / 'freshness_guard.patch')
        fixture_dir = work / 'research' / 'evaluation'
        fixture_dir.mkdir(parents=True, exist_ok=True)
        for directory in (fixture_dir.parent, fixture_dir):
            (directory / '__init__.py').touch()
        meta['fixture_sha256'] = {}
        for filename in ('integration_guard_evaluation.py', 'memory_retrieval_evaluation.py', 'in_memory_mongo.py'):
            data = package.read(prefix + 'evaluation/' + filename)
            (fixture_dir / filename).write_bytes(data)
            meta['fixture_sha256'][filename] = digest(data)
        shutil.copyfile(HERE / 'contract_boundary_evaluation.py', work / 'contract_boundary_evaluation.py')
        env = os.environ.copy()
        for key in list(env):
            if key.startswith(('TASK_EVIDENCE_', 'MEETING_MEMORY_', 'PYTHONPATH', 'PYTHONHOME')):
                env.pop(key)
        # Prevent accidental provider or service traffic. The worker uses in-memory fixtures.
        launcher = work / 'offline_launcher.py'
        launcher.write_text('import sys, runpy\n'
                            'def deny_network(event, args):\n'
                            '    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):\n'
                            '        raise RuntimeError("Network access disabled for offline challenge")\n'
                            'sys.addaudithook(deny_network)\n'
                            'runpy.run_path("contract_boundary_evaluation.py", run_name="__main__")\n', encoding='utf-8')
        (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
        proc = subprocess.run([sys.executable, '-B', str(launcher), '--cases', str(out / 'challenge_cases.json'),
                               '--output-dir', str(out)], cwd=work, env=env, capture_output=True,
                              encoding='utf-8', errors='replace')
        (out / 'stdout.txt').write_text(proc.stdout, encoding='utf-8')
        (out / 'stderr.txt').write_text(proc.stderr, encoding='utf-8')
        print(proc.stdout, end='')
        if proc.stderr:
            print(proc.stderr, file=sys.stderr, end='')
        meta['exit_code'] = proc.returncode
        meta['finished_utc'] = datetime.now(timezone.utc).isoformat()
        (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
        print('Results:', out)
        return proc.returncode


if __name__ == '__main__':
    sys.exit(main())
