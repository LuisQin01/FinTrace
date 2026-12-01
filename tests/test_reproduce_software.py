"""Control-flow tests use synthetic files/processes, not a full reproduction."""
import importlib.util
import json
import os
import signal
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/reproduce_software.py'


def tool():
    assert SCRIPT.is_file(), 'portable reproduction tool is not implemented'
    spec = importlib.util.spec_from_file_location('reproduction_under_test', SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_snapshot_does_not_open_excluded_files(tmp_path, monkeypatch):
    module = tool()
    source = tmp_path / 'source with spaces'
    source.mkdir()
    allowed = ['backend/app.py', 'frontend/package.json', 'fixtures/demo/example.json',
               'pyproject.toml', 'uv.lock', 'evaluation/fixture-questions.jsonl']
    excluded = ['.env', 'backend/.env.local', 'frontend/.npmrc', 'scripts/private.pem',
                'scripts/credentials.json', 'scripts/.credentials.json', 'scripts/id_rsa',
                'backend/__pycache__/cached.pyc',
                'frontend/node_modules/pkg/a.js', 'frontend/dist/app.js',
                'data/candidates/synthetic.json', 'artifacts/old.json',
                'runtime/active.json', 'evaluation/candidate-questions.jsonl']
    for name in allowed + excluded:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('synthetic nonsecret placeholder')
    original = Path.open
    forbidden = {source / name for name in excluded}

    def guarded_open(path, *args, **kwargs):
        assert path not in forbidden, f'excluded path opened: {path}'
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', guarded_open)
    manifest = module.snapshot(source, tmp_path / 'copy', tmp_path / 'evidence')
    assert {row['path'] for row in manifest} == set(allowed)
    assert module.manifest(source) == manifest


def synthetic_source(tmp_path):
    source = tmp_path / 'synthetic source'
    source.mkdir()
    for name in ('backend/app.py', 'frontend/package.json', 'frontend/package-lock.json',
                 'fixtures/demo/manifest.json', 'pyproject.toml', 'uv.lock',
                 'evaluation/fixture-questions.jsonl'):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{}')
    return source


def fake_uv(tmp_path, body):
    directory = tmp_path / 'fake tools'
    directory.mkdir()
    executable = directory / 'uv'
    executable.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' -c ' + shlex.quote(body) + ' "$@"\n')
    executable.chmod(0o700)
    return directory


def cli(source, work, output):
    return [sys.executable, str(SCRIPT), '--source', str(source),
            '--work-dir', str(work), '--output-dir', str(output), '--timeout', '3']


def test_failed_install_has_unique_report_no_retry_and_sanitized_environment(tmp_path):
    source = synthetic_source(tmp_path)
    binary = fake_uv(tmp_path, "import os, sys\nprint('synthetic uv failure', flush=True)\n"
                     "assert 'LLM_API_KEY' not in os.environ\n"
                     "assert 'PYTHONPATH' not in os.environ\n"
                     "assert os.environ['PYTHON_DOTENV_DISABLED'] == '1'\n"
                     "sys.exit(23)\n")
    output = tmp_path / 'existing output with spaces'
    output.mkdir()
    sentinel = output / 'report.json'
    sentinel.write_text('preserve existing artifact')
    env = dict(PATH=str(binary) + os.pathsep + os.defpath,
               LLM_API_KEY='SYNTHETIC-NONSECRET-SENTINEL', PYTHONPATH='invalid synthetic path')
    for _ in range(2):
        result = subprocess.run(cli(source, tmp_path / 'work with spaces', output),
                                env=env, capture_output=True, text=True, timeout=15)
        assert result.returncode == 1, result.stdout + result.stderr
    reports = sorted(output.glob('*/report.json'))
    assert len(reports) == 2
    assert sentinel.read_text() == 'preserve existing artifact'
    for path in reports:
        report = json.loads(path.read_text())
        assert report['passed'] is False
        assert report['commands'][0]['exit_code'] == 23
        assert len(report['commands']) == 1
        assert report['gates']['cleanup'] is True
        assert report['gates']['evidence'] is True
        assert report['gates']['workflow'] is False
        log = (path.parent / 'logs/uv-sync.log').read_text()
        assert 'synthetic uv failure' in log
        assert 'SYNTHETIC-NONSECRET-SENTINEL' not in path.read_text() + log
        assert Path(report['work_dir']).is_dir()
        assert (path.parent / 'software-snapshot.tar.gz').is_file()


@pytest.mark.parametrize('backend,frontend', [
    ('<testsuites><testsuite tests="0" failures="0" errors="0" skipped="0"/></testsuites>',
     {'success': True, 'numTotalTests': 1, 'numPassedTests': 1, 'numFailedTests': 0, 'numPendingTests': 0}),
    ('<testsuites><testsuite tests="1" failures="1" errors="0" skipped="0"/></testsuites>',
     {'success': True, 'numTotalTests': 1, 'numPassedTests': 1, 'numFailedTests': 0, 'numPendingTests': 0}),
    ('<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0"><testcase name="ok"/></testsuite></testsuites>',
     {'success': True, 'numTotalTests': 2, 'numPassedTests': 1, 'numFailedTests': 0, 'numPendingTests': 0}),
])
def test_test_evidence_rejects_empty_failed_or_inconsistent_results(tmp_path, backend, frontend):
    module = tool()
    run = module.Reproduction(synthetic_source(tmp_path), tmp_path / 'work', tmp_path / 'out')
    (run.output / 'backend-junit.xml').write_text(backend)
    (run.output / 'frontend-tests.json').write_text(json.dumps(frontend))
    assert callable(getattr(run, 'verify_test_results', None)), 'test evidence verifier missing'
    with pytest.raises(ValueError):
        run.verify_test_results()


def test_workflow_runs_locked_installs_full_tests_build_and_smoke(tmp_path, monkeypatch):
    module = tool()
    run = module.Reproduction(synthetic_source(tmp_path), tmp_path / 'work', tmp_path / 'out')
    calls = []

    def fake_command(name, argv, cwd=None, timeout=None):
        calls.append((name, [str(arg) for arg in argv]))
        if name == 'pytest':
            (run.output / 'backend-junit.xml').write_text(
                '<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0">'
                '<testcase name="synthetic"/></testsuite></testsuites>')
        if name == 'npm-test':
            (run.output / 'frontend-tests.json').write_text(json.dumps({
                'success': True, 'numTotalTests': 1, 'numPassedTests': 1, 'numFailedTests': 0,
                'numPendingTests': 0, 'testResults': [{'assertionResults': [{'status': 'passed'}]}]}))
        return {}

    monkeypatch.setattr(run, 'command', fake_command)
    monkeypatch.setattr(run, 'http_smoke', lambda: calls.append(('http-smoke', [])), raising=False)
    run.workflow()
    names = [name for name, _ in calls]
    assert {'uv-sync', 'npm-ci', 'pytest', 'npm-test', 'npm-build', 'http-smoke'} <= set(names)
    assert calls[0][1][:5] == ['uv', 'sync', '--extra', 'dev', '--locked']
    interpreter = calls[0][1][calls[0][1].index('--python') + 1]
    assert Path(interpreter).is_absolute() and Path(interpreter).is_file(), 'isolated HOME needs explicit bootstrap Python'
    pytest_argv = next(argv for name, argv in calls if name == 'pytest')
    assert '-m' in pytest_argv and 'pytest' in pytest_argv
    assert not any(arg.startswith('tests/') for arg in pytest_argv)
    assert run.report['backend']['tests'] == 1
    assert run.report['frontend']['numPassedTests'] == 1


def test_real_fixture_http_and_relate_reopen_in_new_runtime(tmp_path):
    """Real local protocol/Relate check; existing dependencies, synthetic HTML.

    This intentionally is NOT clean-install/full-product reproduction evidence.
    """
    module = tool()
    run = module.Reproduction(SCRIPT.parents[1], tmp_path / 'work', tmp_path / 'out', timeout=30)
    assert callable(getattr(run, 'http_smoke', None)), 'HTTP smoke workflow missing'
    module.snapshot(run.source, run.repo, run.output)
    dist = run.repo / 'frontend/dist'
    (dist / 'assets').mkdir(parents=True)
    (dist / 'assets/synthetic.css').write_text('body { color: black; }')
    (dist / 'index.html').write_text('<html><link href="/assets/synthetic.css"></html>')
    # Explicit test-only import override; production child_environment never inherits PYTHONPATH.
    run.env['PYTHONPATH'] = str(run.repo / 'backend')
    run.http_smoke(python=sys.executable)
    smoke = json.loads((run.output / 'http-smoke.json').read_text())
    assert smoke['passed'] is True
    assert len(smoke['cases']) == 6
    assert smoke['server_reaped'] and smoke['port_closed']
    assert smoke['relate_contents_identical_after_reopen'] is True
    assert smoke['mode_isolation'] is True
    assert smoke['candidates_verified'] == ['A', 'E']
    assert smoke['depth_two_excluded_three_hop_path'] is True
    assert all(proc.poll() is not None for proc in run.processes)
    original_smoke = (run.output / 'http-smoke.json').read_bytes()
    (run.output / 'http-smoke.json').write_text('changed after HTTP validation')
    with pytest.raises(ValueError, match='evidence changed'):
        run.verify_evidence()
    # Retain actual captured responses for inspection after the tamper regression.
    (run.output / 'http-smoke.json').write_bytes(original_smoke)


@pytest.mark.parametrize('mutation,gate', [('source', 'source'), ('copy', 'copied_source'),
                                          ('copy-added', 'copied_source'),
                                          ('archive', 'snapshot'), ('log', 'evidence')])
def test_late_drift_or_evidence_tampering_cannot_report_pass(tmp_path, monkeypatch, mutation, gate):
    module = tool()
    run = module.Reproduction(synthetic_source(tmp_path), tmp_path / 'work', tmp_path / 'out')

    def workflow():
        run.command('synthetic-command', [sys.executable, '-c', "print('synthetic success')"])
        if mutation == 'source':
            (run.source / 'backend/app.py').write_text('changed during run')
        elif mutation == 'copy':
            (run.repo / 'backend/app.py').write_text('changed during run')
        elif mutation == 'copy-added':
            (run.repo / 'backend/added.py').write_text('unexpected software addition')
        elif mutation == 'archive':
            (run.output / 'software-snapshot.tar.gz').write_text('invalid archive')
        else:
            (run.logs / 'synthetic-command.log').write_text('tampered after process exited')

    monkeypatch.setattr(run, 'workflow', workflow)
    assert run.run() == 1
    report = json.loads((run.output / 'report.json').read_text())
    assert report['passed'] is False
    assert report['gates'][gate] is False


@pytest.mark.parametrize('symlink', ['backend', 'backend/link.py', 'evaluation'])
def test_selected_symlink_cannot_escape_whitelist(tmp_path, symlink):
    module = tool()
    source = tmp_path / 'source'
    source.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'fixture-questions.jsonl').write_text('synthetic excluded content')
    link = source / symlink
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        module.snapshot(source, tmp_path / 'copy', tmp_path / 'evidence')


@pytest.mark.parametrize('termination', ['timeout', 'SIGTERM', 'SIGINT'])
def test_interruption_or_timeout_preserves_logs_and_only_closes_owned_processes(tmp_path, termination):
    module = tool()
    source = synthetic_source(tmp_path)
    binary = fake_uv(tmp_path, "import os, time\nprint('started synthetic worker', flush=True)\ntime.sleep(60)\n")
    output = tmp_path / 'out'
    args = cli(source, tmp_path / 'work', output)
    if termination == 'timeout':
        args[-1] = '0.3'
    other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
    proc = subprocess.Popen(args, env={'PATH': str(binary) + os.pathsep + os.defpath},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        report = None
        reports = []
        while time.monotonic() < deadline:
            reports = list(output.glob('*/report.json'))
            if reports:
                report = json.loads(reports[0].read_text())
                if report['commands'] and report['commands'][0].get('pid'):
                    break
            time.sleep(.02)
        assert report and report['commands']
        if termination != 'timeout':
            proc.send_signal(getattr(signal, termination))
        stdout, stderr = proc.communicate(timeout=12)
        assert proc.returncode == (1 if termination == 'timeout' else 130), stdout + stderr
        report = json.loads(reports[0].read_text())
        assert report['passed'] is False and report['gates']['cleanup'] is True
        assert not module.group_alive(report['commands'][0]['pid'])
        assert (reports[0].parent / 'logs/uv-sync.log').is_file()
        assert other.poll() is None
    finally:
        for child in (proc, other):
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)


def test_final_cleanup_error_still_publishes_failed_report(tmp_path, monkeypatch):
    module = tool()
    run = module.Reproduction(synthetic_source(tmp_path), tmp_path / 'work', tmp_path / 'out')
    monkeypatch.setattr(run, 'workflow', lambda: run.processes.append(object()))

    def broken_cleanup(proc):
        raise OSError('synthetic cleanup failure')

    monkeypatch.setattr(module, 'stop_process', broken_cleanup)
    assert run.run() == 1
    report = json.loads((run.output / 'report.json').read_text())
    assert report['passed'] is False and report['gates']['cleanup'] is False
    assert report['finished_at']
    assert 'cleanup' in str(report['verification_errors'])


def test_copied_parent_symlink_is_rejected_without_reading_target(tmp_path, monkeypatch):
    module = tool()
    run = module.Reproduction(synthetic_source(tmp_path), tmp_path / 'work', tmp_path / 'out')
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'app.py').write_text('{}')

    def workflow():
        (run.repo / 'backend/app.py').unlink()
        (run.repo / 'backend').rmdir()
        (run.repo / 'backend').symlink_to(outside, target_is_directory=True)

    original_open = Path.open

    def guarded_open(path, *args, **kwargs):
        assert not path.is_relative_to(run.repo / 'backend') or not (run.repo / 'backend').is_symlink(), 'read escaped copy'
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', guarded_open)
    monkeypatch.setattr(run, 'workflow', workflow)
    assert run.run() == 1
    report = json.loads((run.output / 'report.json').read_text())
    assert report['passed'] is False
    assert report['gates']['copied_source'] is False
    assert not any('read escaped copy' in error for error in report.get('verification_errors', []))


def test_default_paths_follow_relocated_script_and_tmpdir(tmp_path):
    source = synthetic_source(tmp_path)
    script = source / 'scripts/reproduce_software.py'
    script.parent.mkdir()
    script.write_bytes(SCRIPT.read_bytes())
    scratch = tmp_path / 'chosen scratch'
    scratch.mkdir()
    binary = fake_uv(tmp_path, "import sys\nprint('synthetic fail')\nsys.exit(24)\n")
    result = subprocess.run([sys.executable, str(script)], cwd=tmp_path,
                            env={'PATH': str(binary) + os.pathsep + os.defpath, 'TMPDIR': str(scratch)},
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 1, result.stdout + result.stderr
    reports = list((source / 'artifacts').glob('*/report.json'))
    assert len(reports) == 1
    report = json.loads(reports[0].read_text())
    assert Path(report['source']) == source
    assert Path(report['work_dir']).parent == scratch


def test_test_result_bytes_are_bound_before_later_build_steps(tmp_path, monkeypatch):
    module = tool()
    run = module.Reproduction(synthetic_source(tmp_path), tmp_path / 'work', tmp_path / 'out')

    def workflow():
        (run.output / 'backend-junit.xml').write_text(
            '<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0">'
            '<testcase name="synthetic"/></testsuite></testsuites>')
        (run.output / 'frontend-tests.json').write_text(json.dumps({
            'success': True, 'numTotalTests': 1, 'numPassedTests': 1, 'numFailedTests': 0,
            'numPendingTests': 0, 'testResults': [{'assertionResults': [{'status': 'passed'}]}]}))
        run.verify_test_results()
        (run.output / 'backend-junit.xml').write_text('changed after validation')

    monkeypatch.setattr(run, 'workflow', workflow)
    assert run.run() == 1
    report = json.loads((run.output / 'report.json').read_text())
    assert report['gates']['evidence'] is False and report['passed'] is False


def test_synthetic_executable_helper_works_with_spaced_python_path(tmp_path, monkeypatch):
    python = tmp_path / 'Python path with spaces'
    python.symlink_to(sys.executable)
    monkeypatch.setattr(sys, 'executable', str(python))
    binary = fake_uv(tmp_path, "print('synthetic executable works')\n")
    result = subprocess.run([str(binary / 'uv')], capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout.strip() == 'synthetic executable works'


def test_npm_user_and_global_config_are_distinct_empty_files(tmp_path):
    module = tool()
    env = module.child_environment(tmp_path)
    user_config = Path(env['NPM_CONFIG_USERCONFIG'])
    global_config = Path(env['NPM_CONFIG_GLOBALCONFIG'])
    assert user_config != global_config, 'npm rejects double-loading the same configuration path'
    assert user_config.is_relative_to(tmp_path) and global_config.is_relative_to(tmp_path)
    assert user_config.read_bytes() == global_config.read_bytes() == b''
