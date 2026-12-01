#!/usr/bin/env python3
"""Reproduce Fintrace software and fictional fixtures in fresh local environments.

Uses only the Python standard library before installing the locked project.
See docs/software-reproduction.md for evidence and isolation boundaries.
"""
from pathlib import Path
import argparse
import datetime as dt
import platform
import signal
import subprocess
import sys
import tempfile
import time
import traceback
import hashlib
import json
import os
import stat
import tarfile
import socket
import re
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from typing import Any

DIRECTORIES = ('backend', 'tests', 'scripts', 'fixtures', 'frontend')
FILES = ('pyproject.toml', 'uv.lock', 'README.md', 'LICENSE',
         'THIRD_PARTY_NOTICES.md', 'REUSE_MANIFEST.md', 'AI_USAGE.md',
         'evaluation/fixture-questions.jsonl', 'evaluation/model-fixture-20.jsonl',
         'evaluation/README.md', 'docs/software-reproduction.md')
SKIP = {'.venv', 'venv', 'node_modules', 'dist', 'build', '__pycache__',
        '.pytest_cache', '.git', '.DS_Store', '.ruff_cache', '.mypy_cache',
        '.cache', '.npm', '.uv', '.config', '.ssh', '.aws', '.azure',
        'runtime', 'artifacts', 'data', 'coverage', '.coverage', 'htmlcov',
        'secrets', 'credentials', '.npmrc', '.pypirc', '.netrc'}


def excluded(name):
    lower = name.lower()
    return (name in SKIP or lower.startswith(('.env', '.credentials', '.secrets',
                                             'credentials', 'secrets', 'id_rsa', 'id_ed25519', 'id_ecdsa'))
            or lower.endswith(('.pyc', '.pyo', '.tsbuildinfo', '.pem', '.key',
                               '.p12', '.pfx', '.keystore', '.egg-info')))


def software_files(source):
    """Never descend into excluded trees; reject all selected symlinks."""
    source = Path(source)
    result = []

    def visit(path):
        if excluded(path.name):
            return
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f'software symlink rejected: {path.relative_to(source)}')
        if stat.S_ISDIR(info.st_mode):
            for child in sorted(path.iterdir()):
                visit(child)
        elif stat.S_ISREG(info.st_mode):
            result.append(path.relative_to(source))
        else:
            raise ValueError(f'nonregular software file: {path.relative_to(source)}')

    for name in DIRECTORIES:
        path = source / name
        if path.exists() or path.is_symlink():
            visit(path)
    for name in FILES:
        path = source / name
        # Check every ancestor as well as the selected file before opening it.
        for part in path.relative_to(source).parents:
            if (source / part).is_symlink():
                raise ValueError(f'software symlink rejected: {part}')
        if path.exists() or path.is_symlink():
            if path.is_dir() and not path.is_symlink():
                raise ValueError(f'expected software file: {name}')
            visit(path)
    return sorted(set(result))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def manifest(source):
    rows = []
    for relative in software_files(source):
        data = (source / relative).read_bytes()
        rows.append(dict(path=relative.as_posix(), size=len(data), sha256=digest(data)))
    return rows


def snapshot(source, destination, evidence):
    destination.mkdir(parents=True, exist_ok=False)
    evidence.mkdir(parents=True, exist_ok=True)
    rows = []
    for relative in software_files(source):
        data = (source / relative).read_bytes()
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        rows.append(dict(path=relative.as_posix(), size=len(data), sha256=digest(data)))
    save(evidence / 'software-manifest.json', rows)
    with tarfile.open(evidence / 'software-snapshot.tar.gz', 'x:gz') as archive:
        for row in rows:
            archive.add(destination / row['path'], arcname=row['path'], recursive=False)
    return rows


def child_environment(work):
    """Inherit named nonsecret settings only, never enumerate the environment."""
    env = {key: os.environ[key] for key in ('PATH', 'LANG', 'LC_ALL', 'SYSTEMROOT')
           if key in os.environ}
    home, temporary = work / 'home', work / 'tmp'
    home.mkdir()
    temporary.mkdir()
    user_config, global_config = home / 'npm-user.conf', home / 'npm-global.conf'
    user_config.touch(exist_ok=False)
    global_config.touch(exist_ok=False)
    original_home = Path.home()
    uv_cache = (original_home / 'Library/Caches/uv' if sys.platform == 'darwin'
                else original_home / '.cache/uv')
    env.update(HOME=str(home), TMPDIR=str(temporary), TMP=str(temporary), TEMP=str(temporary),
               PATH=env.get('PATH', os.defpath), PYTHON_DOTENV_DISABLED='1',
               NO_PROXY='127.0.0.1,localhost', CI='1', UV_LINK_MODE='copy',
               UV_CACHE_DIR=str(uv_cache), UV_PYTHON_DOWNLOADS='never', UV_NO_CONFIG='1',
               UV_HTTP_RETRIES='0', NPM_CONFIG_CACHE=str(original_home / '.npm'),
               NPM_CONFIG_USERCONFIG=str(user_config), NPM_CONFIG_GLOBALCONFIG=str(global_config),
               NPM_CONFIG_FETCH_RETRIES='0', NPM_CONFIG_FETCH_TIMEOUT='20000',
               NPM_CONFIG_AUDIT='false', NPM_CONFIG_FUND='false')
    return env


def group_alive(pid):
    try:
        os.killpg(pid, 0)
        return True
    except ProcessLookupError:
        return False


def stop_process(proc):
    """Terminate only the process group started by this runner."""
    if group_alive(proc.pid):
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass
    deadline = time.monotonic() + 1
    while group_alive(proc.pid) and time.monotonic() < deadline:
        time.sleep(.05)
    if group_alive(proc.pid):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait(timeout=3)
    deadline = time.monotonic() + 2
    while group_alive(proc.pid) and time.monotonic() < deadline:
        time.sleep(.05)
    return not group_alive(proc.pid)


class Reproduction:
    def __init__(self, source, work_parent, output_parent, timeout=300):
        self.source = Path(source).resolve(strict=True)
        work_parent, output_parent = Path(work_parent).resolve(), Path(output_parent).resolve()
        for parent in (work_parent, output_parent):
            if any(parent.is_relative_to(self.source / name) for name in DIRECTORIES):
                raise ValueError('work/output parent must be outside software whitelist trees')
            parent.mkdir(parents=True, exist_ok=True)
        self.work = Path(tempfile.mkdtemp(prefix='fintrace-reproduce-', dir=work_parent))
        self.repo = self.work / 'software'
        self.output = Path(tempfile.mkdtemp(prefix='software-reproduction-', dir=output_parent))
        self.logs = self.output / 'logs'
        self.logs.mkdir()
        self.timeout = timeout
        self.env = child_environment(self.work)
        self.processes = []
        self.rows = None
        self.evidence_hashes = {}
        self.report: dict[str, Any] = dict(
            schema_version=1, passed=False, source=str(self.source), work_dir=str(self.work),
            software_dir=str(self.repo), evidence_dir=str(self.output),
            started_at=dt.datetime.now(dt.timezone.utc).isoformat(), commands=[],
            host=dict(system=platform.system(), machine=platform.machine(),
                      platform=platform.platform(), bootstrap_python=sys.version),
            boundaries=dict(same_host=True, cross_platform_verified=False,
                            platform_scope='This run only; other hosts/platforms untested',
                            package_caches_allowed=True, cache_reuse_measured=False,
                            fresh_venv=True, fresh_node_modules=True, fresh_runtime=True,
                            real_model_calls=False, real_candidate_data=False,
                            dotenv_disabled=True, environment='nonsecret allowlist; isolated HOME',
                            no_automatic_command_retry=True, synthetic_tests_are_not_live_acceptance=True),
            gates=dict(workflow=False, source=False, copied_source=False,
                       snapshot=False, cleanup=False, evidence=False))
        self.checkpoint()

    def checkpoint(self):
        save(self.output / 'report.json', self.report)

    def command(self, name, argv, cwd=None, timeout=None):
        rec: dict[str, Any] = dict(name=name, argv=[str(arg) for arg in argv], cwd=str(cwd or self.repo),
                   log=f'logs/{name}.log', exit_code=None, timeout=False)
        self.report['commands'].append(rec)
        started = time.monotonic()
        proc = None
        try:
            with (self.output / rec['log']).open('x', encoding='utf-8') as stream:
                proc = subprocess.Popen(rec['argv'], cwd=rec['cwd'], env=self.env,
                                        stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
                self.processes.append(proc)
                rec['pid'] = proc.pid
                self.checkpoint()
                try:
                    rec['exit_code'] = proc.wait(timeout=timeout or self.timeout)
                except subprocess.TimeoutExpired:
                    rec.update(exit_code=124, timeout=True)
                    raise RuntimeError(f'command timed out: {name}') from None
        except BaseException as exc:
            rec['error'] = type(exc).__name__ + ': ' + str(exc)
            if rec['exit_code'] is None:
                rec['exit_code'] = 130 if isinstance(exc, KeyboardInterrupt) else 127
            raise
        finally:
            if proc is not None:
                rec['process_group_closed'] = stop_process(proc)
                rec['actual_exit_code'] = proc.returncode
            rec['seconds'] = round(time.monotonic() - started, 3)
            if (self.output / rec['log']).is_file():
                rec['log_sha256'] = digest((self.output / rec['log']).read_bytes())
                self.evidence_hashes[rec['log']] = rec['log_sha256']
            self.checkpoint()
        if rec['exit_code'] != 0 or not rec['process_group_closed']:
            raise RuntimeError(f'command failed: {name} (exit {rec["exit_code"]})')
        return rec

    def workflow(self):
        if sys.version_info[:2] != (3, 11):
            raise RuntimeError('launch this reproduction tool with Python 3.11')
        self.command('uv-sync', ['uv', 'sync', '--extra', 'dev', '--locked', '--no-config',
                                '--python', Path(sys.executable).resolve()])
        self.command('npm-ci', ['npm', 'ci'], cwd=self.repo / 'frontend')
        py = self.repo / '.venv/bin/python'
        self.env['PATH'] = str(py.parent) + os.pathsep + self.env['PATH']
        for name, argv in (
            ('uv-version', ['uv', '--version']), ('node-version', ['node', '--version']),
            ('npm-version', ['npm', '--version']), ('python-version', [py, '--version']),
            ('python-packages', ['uv', 'pip', 'list', '--python', py, '--format', 'json'])):
            self.command(name, argv)
        self.command('frontend-packages', ['npm', 'ls', '--depth=0', '--json'], cwd=self.repo / 'frontend')
        self.command('pytest', [py, '-m', 'pytest', '-q',
                     '--junitxml=' + str(self.output / 'backend-junit.xml'),
                     '--basetemp=' + str(self.work / 'pytest-tmp')])
        self.command('npm-test', ['npm', 'test', '--', '--reporter=default', '--reporter=json',
                     '--outputFile=' + str(self.output / 'frontend-tests.json')], cwd=self.repo / 'frontend')
        self.verify_test_results()
        self.command('npm-build', ['npm', 'run', 'build'], cwd=self.repo / 'frontend')
        self.http_smoke()

    def verify_test_results(self):
        root = ET.parse(self.output / 'backend-junit.xml').getroot()
        suites = list(root.iter('testsuite'))
        backend = {key: sum(int(s.attrib.get(key, 0)) for s in suites)
                   for key in ('tests', 'failures', 'errors', 'skipped')}
        cases = list(root.iter('testcase'))
        if (not suites or backend['tests'] <= 0 or len(cases) != backend['tests']
                or any(backend[key] != 0 for key in ('failures', 'errors', 'skipped'))
                or any(list(case) and any(child.tag in {'failure', 'error', 'skipped'} for child in case)
                       for case in cases)):
            raise ValueError('backend JUnit empty, failed, skipped or inconsistent')
        frontend = json.loads((self.output / 'frontend-tests.json').read_text())
        assertions = [item for suite in frontend.get('testResults', [])
                      for item in suite.get('assertionResults', [])]
        total = frontend.get('numTotalTests', 0)
        if (frontend.get('success') is not True or not isinstance(total, int) or total <= 0
                or frontend.get('numPassedTests') != total
                or frontend.get('numFailedTests') != 0 or frontend.get('numPendingTests') != 0
                or frontend.get('numTodoTests', 0) != 0 or len(assertions) != total
                or any(item.get('status') != 'passed' for item in assertions)):
            raise ValueError('frontend JSON empty, failed, skipped or inconsistent')
        self.report['backend'] = backend
        self.report['frontend'] = {key: frontend[key] for key in (
            'success', 'numTotalTests', 'numPassedTests', 'numFailedTests', 'numPendingTests')}
        for name in ('backend-junit.xml', 'frontend-tests.json'):
            self.evidence_hashes.setdefault(name, digest((self.output / name).read_bytes()))

    def http_smoke(self, python=None):
        py = python or self.repo / '.venv/bin/python'
        runtime = self.work / 'runtime-http'
        smoke: dict[str, Any] = dict(passed=False, runtime=str(runtime), requests=[], cases=[])
        self.report['http_smoke'] = smoke

        def require(condition, message):
            if not condition:
                raise ValueError(message)

        def persist():
            save(self.output / 'http-smoke.json', smoke)
            self.checkpoint()

        def cli(name, *args):
            self.command(name, [py, '-m', 'fintrace', *args, '--store', runtime])
            return json.loads((self.logs / (name + '.log')).read_text())

        require(not runtime.exists(), 'HTTP runtime already exists')
        cli('doctor-empty', 'doctor')
        cli('validate-fixture', 'validate-data', '--input', 'fixtures/demo')
        cli('import-fixture', 'import-data', '--input', 'fixtures/demo')
        active = json.loads((runtime / 'active.json').read_text())
        before = cli('graph-before', 'graph-check')
        require(before['relate_version'] == '1.4.0' and before['status'] == 'ready', 'Relate not ready')
        cli('import-fixture-repeat', 'import-data', '--input', 'fixtures/demo')
        require(json.loads((runtime / 'active.json').read_text()) == active, 'repeat import changed generation')
        smoke['repeated_import_identical_active'] = True
        # Capture physical node payloads and edges through the dedicated Relate thread.
        probe = '''import json, sys
from pathlib import Path
from fintrace.graph import GraphService
graph = GraphService(Path(sys.argv[1]))
def contents():
    result = {}
    for label in ('Snapshot', 'Entity', 'Assertion', 'Evidence', 'Report'):
        result[label] = graph._rows(f'MATCH (n:{label}) RETURN n.payload AS payload ORDER BY n.id')
    for relation in ('SUBJECT_OF', 'OBJECT', 'SUPPORTED_BY', 'IN_REPORT'):
        result[relation] = graph._rows(f'MATCH (a)-[:{relation}]->(b) RETURN a.id AS a, b.id AS b ORDER BY a.id, b.id')
    return result
try:
    print(json.dumps(graph._call(contents), ensure_ascii=False, sort_keys=True))
finally:
    graph.close()
'''
        (self.output / 'relate-content-probe.py').write_text(probe, encoding='utf-8')
        self.command('relate-before', [py, self.output / 'relate-content-probe.py', runtime])
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        smoke['base_url'] = base
        # Do not use parent proxy settings; requests stay on our own loopback listener.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def request(route, payload=None, expected=200) -> Any:
            entry: dict[str, Any] = dict(route=route, method='GET' if payload is None else 'POST', request=payload)
            smoke['requests'].append(entry)
            req = urllib.request.Request(base + route,
                data=None if payload is None else json.dumps(payload).encode(),
                headers={} if payload is None else {'Content-Type': 'application/json'})
            try:
                try:
                    response = opener.open(req, timeout=min(5, self.timeout))
                except urllib.error.HTTPError as exc:
                    response = exc
                with response:
                    body = response.read().decode('utf-8')
                    entry.update(status=response.status, response=body, headers=dict(response.headers))
                require(entry['status'] == expected, f'HTTP {route}: expected {expected}, got {entry["status"]}')
                try:
                    return json.loads(body)
                except json.JSONDecodeError:
                    return body
            except BaseException as exc:
                entry['error'] = type(exc).__name__ + ': ' + str(exc)
                raise
            finally:
                persist()

        argv = [str(py), '-m', 'fintrace', 'serve', '--host', '127.0.0.1',
                '--port', str(port), '--store', str(runtime)]
        with (self.logs / 'http-server.log').open('x', encoding='utf-8') as stream:
            proc = subprocess.Popen(argv, cwd=self.repo, env=self.env, stdout=stream,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            self.processes.append(proc)
            smoke.update(server_pid=proc.pid, server_argv=argv)
            persist()
            try:
                deadline = time.monotonic() + min(30, self.timeout)
                while True:
                    require(proc.poll() is None, 'HTTP server exited before readiness')
                    try:
                        health = request('/api/health')
                        break
                    except (urllib.error.URLError, ConnectionError):
                        require(time.monotonic() < deadline, 'HTTP readiness timed out')
                        time.sleep(.1)
                require(health['storage_status'] == 'ready' and health['model_configured'] is False
                        and health['relate_version'] == '1.4.0', 'unexpected health')
                page = request('/')
                require(isinstance(page, str) and '<html' in page, 'production HTML not served')
                assets = re.findall(r'(?:src|href)="(/assets/[^\"]+)"', page)
                require(bool(assets), 'HTML has no linked build assets')
                for asset in assets:
                    request(asset)
                snapshots = request('/api/snapshots')['snapshots']
                require(len(snapshots) == 1 and snapshots[0]['dataset_kind'] == 'fixture', 'snapshot isolation failed')
                entities = request('/api/entities?snapshot_id=fixture-2025')['entities']
                require({e['id'] for e in entities} == {'A', 'B', 'C', 'D', 'E', 'F'}, 'fixture entities differ')
                graph = request('/api/graph?snapshot_id=fixture-2025&entity_id=B')
                require(graph['assertions'] and graph['evidence'], 'graph evidence missing')
                cases = [json.loads(line) for line in
                         (self.repo / 'evaluation/fixture-questions.jsonl').read_text().splitlines() if line.strip()]
                require({case['case_id'] for case in cases} == {
                    'fixture-path', 'fixture-conflict', 'fixture-ambiguity', 'fixture-missing', 'fixture-unsupported'}
                    and len(cases) == 5, 'expected five unique fictional fixture cases')
                cases.append(dict(case_id='http-depth-two', snapshot_id='fixture-2025',
                                  question='虚构甲到虚构星品牌最多两段有哪些关系路径？',
                                  expected_outcome='insufficient_evidence'))
                three_hop_seen = False
                for case in cases:
                    created = request('/api/investigations', dict(question=case['question'],
                                      snapshot_id=case['snapshot_id'], mode='fixture'), expected=202)
                    route = '/api/investigations/' + created['run_id']
                    deadline = time.monotonic() + min(30, self.timeout)
                    while True:
                        run = request(route)
                        if run['status'] not in {'queued', 'running'}:
                            break
                        require(time.monotonic() < deadline, 'fixture investigation timed out')
                        time.sleep(.05)
                    require(run['status'] == 'completed', 'fixture investigation failed')
                    result = run['result']
                    require(result['outcome'] == case['expected_outcome'], f'wrong outcome: {case["case_id"]}')
                    require(result['mode'] == 'fixture' and result['dataset_kind'] == 'fixture'
                            and result['usage']['model_calls'] == 0, 'fixture mode/model isolation failed')
                    if case['case_id'] == 'fixture-path':
                        require(any(p['entity_ids'] == ['B', 'C', 'D'] and p['assertion_ids'] == ['a2', 'a3']
                                    for p in result['paths']), 'expected supported path absent')
                    elif case['case_id'] == 'fixture-conflict':
                        require({'a1', 'a4'} <= {a['id'] for a in result['assertions']}
                                and {'ev1', 'ev4'} <= {e['id'] for e in result['evidence']}, 'conflict evidence absent')
                        three_hop_seen = any(p['entity_ids'] == ['A', 'B', 'C', 'D']
                                             and len(p['assertion_ids']) == 3 for p in result['paths'])
                        require(three_hop_seen, 'three-hop positive control absent')
                    elif case['case_id'] == 'fixture-ambiguity':
                        require(any({e['id'] for e in group.get('entities', [])} == {'A', 'E'}
                                    for group in result['candidates']), 'same-name candidates A/E absent')
                        smoke['candidates_verified'] = ['A', 'E']
                    elif case['case_id'] == 'http-depth-two':
                        require(three_hop_seen and result['paths'] == [], 'two-hop boundary failed')
                        smoke['depth_two_excluded_three_hop_path'] = True
                    require(request(route + '/export?format=json') == result, 'JSON export differs')
                    md = request(route + '/export?format=md')
                    require(isinstance(md, str) and 'fixture' in md, 'export missing fixture marker')
                    for evidence in result['evidence']:
                        ev = request('/api/evidence/' + evidence['id'] + '?snapshot_id=fixture-2025')
                        require(ev['quote'] == evidence['quote'], 'physical evidence quote differs')
                        require(evidence['id'] in md and evidence['quote'] in md, 'export evidence missing')
                    save(self.output / (case['case_id'] + '-run.json'), run)
                    (self.output / (case['case_id'] + '-export.md')).write_text(md, encoding='utf-8')
                    smoke['cases'].append(dict(case_id=case['case_id'], run_id=run['run_id'],
                                               outcome=result['outcome'], passed=True))
                for mode, expected in [('live', 'mode_mismatch'), ('fixture_model', 'model_not_configured')]:
                    error = request('/api/investigations', dict(question='q', snapshot_id='fixture-2025', mode=mode), 409)
                    require(error['error']['code'] == expected, 'mode isolation error differs')
                smoke['mode_isolation'] = True
                require(proc.poll() is None, 'HTTP server exited during smoke')
            finally:
                smoke['server_running_before_shutdown'] = proc.poll() is None
                smoke['server_reaped'] = stop_process(proc)
                smoke['server_exit_code'] = proc.returncode
                with socket.socket() as probe_socket:
                    probe_socket.settimeout(1)
                    smoke['port_closed'] = probe_socket.connect_ex(('127.0.0.1', port)) != 0
                persist()
        require(smoke['server_reaped'] and smoke['port_closed'] and smoke['server_running_before_shutdown']
                and smoke['server_exit_code'] in (0, -signal.SIGTERM), 'HTTP shutdown failed')
        after = cli('graph-after', 'graph-check')
        require(before == after, 'Relate statistics changed after reopen')
        self.command('relate-after', [py, self.output / 'relate-content-probe.py', runtime])
        require(json.loads((self.logs / 'relate-before.log').read_text()) ==
                json.loads((self.logs / 'relate-after.log').read_text()), 'Relate physical contents changed')
        smoke['relate_contents_identical_after_reopen'] = True
        smoke['passed'] = True
        persist()
        names = ['http-smoke.json', 'relate-content-probe.py', 'logs/http-server.log']
        names.extend(case['case_id'] + suffix for case in smoke['cases']
                     for suffix in ('-run.json', '-export.md'))
        for name in names:
            self.evidence_hashes.setdefault(name, digest((self.output / name).read_bytes()))

    def verify_snapshot(self):
        if self.rows is None:
            return
        self.report['gates']['source'] = manifest(self.source) == self.rows
        copied = []
        original_paths = {row['path'] for row in self.rows}
        copied_paths = {path.as_posix() for path in software_files(self.repo)}
        copied.extend(sorted(copied_paths - original_paths))
        for row in self.rows:
            path = self.repo / row['path']
            if (any((self.repo / part).is_symlink() for part in Path(row['path']).parents)
                    or path.is_symlink() or not path.is_file()):
                copied.append(row['path'])
                continue
            data = path.read_bytes()
            if len(data) != row['size'] or digest(data) != row['sha256']:
                copied.append(row['path'])
        self.report['copied_source_changed'] = copied
        self.report['gates']['copied_source'] = not copied
        archived = []
        with tarfile.open(self.output / 'software-snapshot.tar.gz', 'r:gz') as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    raise ValueError('snapshot contains a nonregular member')
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError('snapshot missing member bytes')
                data = stream.read()
                archived.append(dict(path=member.name, size=len(data), sha256=digest(data)))
        self.report['gates']['snapshot'] = (
            archived == self.rows and json.loads((self.output / 'software-manifest.json').read_text()) == self.rows)
        self.report['snapshot'] = dict(file_count=len(self.rows),
            manifest_sha256=digest((self.output / 'software-manifest.json').read_bytes()),
            archive_sha256=digest((self.output / 'software-snapshot.tar.gz').read_bytes()))

    def verify_evidence(self):
        self.report['gates']['evidence'] = False
        for relative, expected in self.evidence_hashes.items():
            path = self.output / relative
            if path.is_symlink() or not path.is_file() or digest(path.read_bytes()) != expected:
                raise ValueError(f'evidence changed after collection: {relative}')
        rows = []
        for path in sorted(self.output.rglob('*')):
            if path.name in {'report.json', 'report.json.tmp', 'evidence-manifest.json'}:
                continue
            if path.is_symlink():
                raise ValueError('evidence symlink rejected')
            if path.is_file():
                data = path.read_bytes()
                rows.append(dict(path=path.relative_to(self.output).as_posix(),
                                 size=len(data), sha256=digest(data)))
        save(self.output / 'evidence-manifest.json', rows)
        recorded = json.loads((self.output / 'evidence-manifest.json').read_text())
        valid = recorded == rows and all(
            (self.output / row['path']).stat().st_size == row['size']
            and digest((self.output / row['path']).read_bytes()) == row['sha256'] for row in rows)
        self.report['evidence_manifest_sha256'] = digest((self.output / 'evidence-manifest.json').read_bytes())
        self.report['gates']['evidence'] = valid

    def run(self):
        print('REPORT=' + str(self.output / 'report.json'), flush=True)
        interrupted = False
        try:
            if os.name != 'posix':
                raise RuntimeError('POSIX process-group cleanup required; this platform is unsupported')
            self.rows = snapshot(self.source, self.repo, self.output)
            self.workflow()
            self.report['gates']['workflow'] = True
        except BaseException as exc:
            interrupted = isinstance(exc, KeyboardInterrupt)
            self.report['error'] = type(exc).__name__ + ': ' + str(exc)
            (self.logs / 'reproduction-error.log').write_text(traceback.format_exc(), encoding='utf-8')
        finally:
            handlers = {sig: signal.signal(sig, signal.SIG_IGN) for sig in (signal.SIGTERM, signal.SIGINT)}
            try:
                cleanup = []
                for proc in self.processes:
                    try:
                        closed = stop_process(proc)
                        cleanup.append(closed)
                        self.report.setdefault('process_cleanup', []).append(
                            dict(pid=proc.pid, exit_code=proc.returncode, process_group_closed=closed))
                    except BaseException as exc:
                        cleanup.append(False)
                        self.report.setdefault('verification_errors', []).append('cleanup: ' + str(exc))
                self.report['gates']['cleanup'] = all(cleanup)
                for verification in (self.verify_snapshot, self.verify_evidence):
                    try:
                        verification()
                    except BaseException as exc:
                        self.report.setdefault('verification_errors', []).append(type(exc).__name__ + ': ' + str(exc))
                self.report['passed'] = (not self.report.get('error') and not self.report.get('verification_errors')
                                         and all(self.report['gates'].values()))
                self.report['finished_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
                self.checkpoint()
            finally:
                for sig, previous in handlers.items():
                    signal.signal(sig, previous)
        return 0 if self.report['passed'] else (130 if interrupted else 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1],
                        help='project source root (default: parent of scripts/)')
    parser.add_argument('--work-dir', type=Path, default=None,
                        help='parent for a fresh unique work directory (default: TMPDIR/tempfile)')
    parser.add_argument('--output-dir', type=Path, default=None,
                        help='parent for unique retained evidence (default: SOURCE/artifacts)')
    parser.add_argument('--timeout', type=float, default=300,
                        help='positive per-command timeout in seconds (default: 300)')
    args = parser.parse_args(argv)
    if not 0 < args.timeout < float('inf'):
        parser.error('--timeout must be finite and positive')
    try:
        run = Reproduction(args.source, args.work_dir or tempfile.gettempdir(),
                           args.output_dir or args.source / 'artifacts', args.timeout)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    previous = signal.getsignal(signal.SIGTERM)

    def interrupt(signum, frame):
        raise KeyboardInterrupt(f'signal {signum}')

    signal.signal(signal.SIGTERM, interrupt)
    try:
        return run.run()
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == '__main__':
    sys.exit(main())
