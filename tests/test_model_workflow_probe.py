"""CLI contracts against a synthetic local HTTP API, never a real model."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import subprocess
import sys
import threading

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/probe_model_workflow.py'


@contextmanager
def api_server(respond):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def handle_request(self):
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length)) if length else None
            requests.append((self.command, self.path, body))
            reply = respond(self.command, self.path, body)
            if reply is None:
                self.close_connection = True
                return
            status, payload = reply
            data = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_request

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def cli(url, output, *args):
    return subprocess.run([sys.executable, str(SCRIPT), '--url', url, '--output', str(output), *args],
                          capture_output=True, text=True, timeout=10)


def completed_run(run_id='existing'):
    return {'run_id': run_id, 'status': 'completed', 'error': None, 'result': {
        'outcome': 'supported', 'mode': 'fixture_model', 'dataset_kind': 'fixture',
        'usage': {'model_calls': 1}, 'paths': [{'entity_ids': ['B', 'C', 'D']}],
        'evidence': [{'id': 'ev2'}, {'id': 'ev3'}], 'assertions': [{'id': 'a2'}],
    }}


def result_api(run):
    def respond(method, path, body):
        if path.endswith('export?format=json'):
            return 200, run['result']
        if path.endswith('export?format=md'):
            return 200, 'fixture_model 虚构'
        return 200, run
    return respond


def test_collect_reads_existing_runs_preserves_original_fields_and_file(tmp_path):
    source = tmp_path / 'original.json'
    original = {'scope': 'real_model_fictional_data_only', 'human_scored': 0,
                'custom': {'keep': True}, 'all_checks_passed': False, 'cases': [
        {'case_id': 'path', 'run_id': 'existing', 'expected_outcome': 'supported',
         'question': 'original question', 'human_judgment': None, 'checks_passed': False,
         'run': {'status': 'running'}, 'custom': ['preserve']}]}
    source.write_text(json.dumps(original))
    before = source.read_bytes()
    output = tmp_path / 'collected.json'
    with api_server(result_api(completed_run())) as (url, requests):
        proc = cli(url, output, '--collect', str(source))
    assert proc.returncode == 0, proc.stderr
    report = json.loads(output.read_text())
    for key, value in original.items():
        if key != 'cases':
            assert report[key] == value
    for key, value in original['cases'][0].items():
        assert report['cases'][0][key] == value
    assessment = report['cases'][0]['collection']
    assert assessment['run'] == completed_run()
    assert assessment['checks_passed'] is True
    assert assessment['checks'] == dict(completed=True, outcome=True, fixture_label=True,
                                       model_called=True, json_export=True, markdown=True,
                                       path=True, evidence=True)
    assert report['collection']['all_checks_passed'] is True
    assert [(m, p) for m, p, _ in requests] == [
        ('GET', '/api/investigations/existing'),
        ('GET', '/api/investigations/existing/export?format=json'),
        ('GET', '/api/investigations/existing/export?format=md')]
    assert source.read_bytes() == before


@pytest.mark.parametrize('reply,code', [
    (None, 'network_error'),
    ((404, {'error': {'code': 'run_not_found'}}), 'http_error'),
    ((200, 'not json'), 'invalid_data'),
    ((200, []), 'invalid_data'),
    ((200, {'run_id': 'bad', 'status': 'invented'}), 'invalid_data'),
    ((200, {'run_id': 'different', 'status': 'completed', 'result': {}}), 'invalid_data'),
    ((200, {'run_id': 'bad', 'status': 'completed', 'result': {'usage': []}}), 'invalid_data'),
])
def test_collect_structured_failure_continues_to_next_run(tmp_path, reply, code):
    source = tmp_path / 'original.json'
    source.write_text(json.dumps({'cases': [
        {'case_id': 'path', 'run_id': rid, 'expected_outcome': 'supported'}
        for rid in ['bad', 'existing']]}))
    before = source.read_bytes()
    output = tmp_path / 'collected.json'
    good = result_api(completed_run())
    with api_server(lambda m, p, b: reply if p == '/api/investigations/bad' else good(m, p, b)) as (url, requests):
        proc = cli(url, output, '--collect', str(source))
    assert proc.returncode == 1, proc.stderr
    assert 'Traceback' not in proc.stderr
    report = json.loads(output.read_text())
    failure = report['cases'][0]['collection']
    assert failure['error']['code'] == code
    assert failure['state'] == 'unresolved'
    assert failure['checks_passed'] is False
    assert report['cases'][1]['collection']['checks_passed'] is True
    assert report['collection']['all_checks_passed'] is False
    assert all(method == 'GET' for method, _, _ in requests)
    assert source.read_bytes() == before


@pytest.mark.parametrize('status', ['queued', 'running', 'cancelling', 'failed', 'cancelled', 'interrupted'])
def test_collect_pending_or_failed_never_passes_even_with_stale_success(tmp_path, status):
    source = tmp_path / 'original.json'
    source.write_text(json.dumps({'all_checks_passed': True, 'cases': [
        {'case_id': 'path', 'run_id': 'existing', 'expected_outcome': 'supported', 'checks_passed': True}]}))
    output = tmp_path / 'collected.json'
    run = completed_run()
    run['status'] = status
    with api_server(result_api(run)) as (url, requests):
        proc = cli(url, output, '--reconcile', str(source))
    assert proc.returncode == 1, proc.stderr
    report = json.loads(output.read_text())
    observation = report['cases'][0]['collection']
    assert observation['state'] == ('pending' if status in {'queued', 'running', 'cancelling'} else 'terminal')
    assert observation['checks']['completed'] is False
    assert observation['checks_passed'] is False
    assert report['collection']['all_checks_passed'] is False
    assert [(m, p) for m, p, _ in requests] == [('GET', '/api/investigations/existing')]


@pytest.mark.parametrize('cases', [[], [{'case_id': 'path'}], [{'run_id': '../health'}], [None]])
def test_collect_invalid_entries_fail_structurally_without_requests(tmp_path, cases):
    source = tmp_path / 'original.json'
    source.write_text(json.dumps({'cases': cases}))
    output = tmp_path / 'collected.json'
    with api_server(result_api(completed_run())) as (url, requests):
        proc = cli(url, output, '--collect', str(source))
    assert proc.returncode == 1, proc.stderr
    assert 'Traceback' not in proc.stderr
    assert requests == []
    report = json.loads(output.read_text())
    assert report['collection']['all_checks_passed'] is False
    assert report['collection']['errors']


@pytest.mark.parametrize('existing_output', ['source', 'other'])
def test_collect_refuses_overwriting_any_existing_file(tmp_path, existing_output):
    source = tmp_path / 'original.json'
    source.write_text(json.dumps({'cases': []}))
    output = source if existing_output == 'source' else tmp_path / 'other.json'
    if output != source:
        output.write_text('keep me')
    before = output.read_bytes()
    with api_server(result_api(completed_run())) as (url, requests):
        proc = cli(url, output, '--collect', str(source))
    assert proc.returncode != 0
    assert output.read_bytes() == before
    assert requests == []


@pytest.mark.parametrize('final_status,cancel_reply', [
    ('cancelled', 200), ('running', 200), ('running', 503), ('completed', 200),
])
def test_probe_deadline_cancels_reads_back_and_stops_new_runs(tmp_path, final_status, cancel_reply):
    cancelled = False

    def respond(method, path, body):
        nonlocal cancelled
        if path == '/api/health':
            return 200, {'model_configured': True}
        if method == 'POST' and path == '/api/investigations':
            assert body['mode'] == 'fixture_model'
            return 202, {'run_id': 'existing', 'status': 'queued'}
        if path.endswith('/cancel'):
            cancelled = True
            return cancel_reply, {'run_id': 'existing', 'status': 'cancelled'}
        run = completed_run()
        run['status'] = final_status if cancelled else 'running'
        return result_api(run)(method, path, body)

    output = tmp_path / 'probe.json'
    with api_server(respond) as (url, requests):
        proc = cli(url, output, '--limit', '2', '--deadline', '0.1', '--cancel-timeout', '0.2')
    assert proc.returncode == 1, proc.stderr
    report = json.loads(output.read_text())
    assert len(report['cases']) == 1
    entry = report['cases'][0]
    assert entry['stop_reason'] == 'deadline'
    assert entry['run']['status'] == final_status
    assert entry['state'] == ('unresolved' if final_status == 'running' else 'terminal')
    assert entry['cancellation']['confirmed_terminal'] is (final_status != 'running')
    assert report['all_checks_passed'] is False  # The requested two-case batch was not completed.
    assert sum(m == 'POST' and p == '/api/investigations' for m, p, _ in requests) == 1
    index = next(i for i, (m, p, _) in enumerate(requests) if p.endswith('/cancel'))
    assert requests[index][0] == 'POST'
    assert requests[index + 1][:2] == ('GET', '/api/investigations/existing')


def test_probe_and_collect_share_all_completed_response_checks(tmp_path):
    run = completed_run()
    run['result']['evidence'] = [{'id': 'wrong'}]

    def respond(method, path, body):
        if path == '/api/health':
            return 200, {'model_configured': True}
        if method == 'POST':
            return 202, {'run_id': 'existing', 'status': 'queued'}
        return result_api(run)(method, path, body)

    output = tmp_path / 'probe.json'
    collected = tmp_path / 'collected.json'
    with api_server(respond) as (url, requests):
        probe = cli(url, output, '--limit', '1')
        recovery = cli(url, collected, '--collect', str(output))
    assert probe.returncode == recovery.returncode == 1
    original = json.loads(output.read_text())['cases'][0]
    observed = json.loads(collected.read_text())['cases'][0]['collection']
    assert original['checks'] == observed['checks']
    assert original['checks']['evidence'] is False
    assert original['state'] == observed['state'] == 'terminal'
    summary = json.loads(probe.stdout.splitlines()[0])
    assert set(summary) == {'case_id', 'status', 'outcome', 'checks', 'error'}
    assert summary['status'] == 'completed'
    assert 'run' not in summary


@pytest.mark.parametrize('signum', [signal.SIGINT, signal.SIGTERM])
def test_probe_interrupt_cancels_persisted_run_and_reads_terminal_state(tmp_path, signum):
    polled = threading.Event()
    cancelled = False

    def respond(method, path, body):
        nonlocal cancelled
        if path == '/api/health':
            return 200, {'model_configured': True}
        if path == '/api/investigations':
            return 202, {'run_id': 'existing', 'status': 'queued'}
        if path.endswith('/cancel'):
            cancelled = True
        else:
            polled.set()
        return 200, {'run_id': 'existing', 'status': 'cancelled' if cancelled else 'running', 'result': None}

    output = tmp_path / 'probe.json'
    with api_server(respond) as (url, requests):
        proc = subprocess.Popen([sys.executable, str(SCRIPT), '--url', url, '--output', str(output)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            assert polled.wait(5), 'CLI did not begin polling'
            assert json.loads(output.read_text())['cases'][0]['run_id'] == 'existing'
            proc.send_signal(signum)
            _, stderr = proc.communicate(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    assert proc.returncode == 130, stderr
    report = json.loads(output.read_text())
    entry = report['cases'][0]
    assert entry['stop_reason'] == 'interrupted'
    assert entry['run']['status'] == 'cancelled'
    assert entry['cancellation']['confirmed_terminal'] is True
    assert report['all_checks_passed'] is False
    assert [(m, p) for m, p, _ in requests][-2:] == [
        ('POST', '/api/investigations/existing/cancel'), ('GET', '/api/investigations/existing')]


@pytest.mark.parametrize('candidate_groups,passed', [
    ([], False), ([{'entities': [{'id': 'A'}]}], False),
    ([{'entities': [{'id': 'A'}]}, {'entities': [{'id': 'E'}]}], False),
    ([{'name': '同名主体', 'entities': [{'id': 'A'}, {'id': 'E'}]}], True),
])
def test_ambiguity_requires_actual_same_name_candidate_group(tmp_path, candidate_groups, passed):
    run = completed_run()
    run['result'].update(outcome='needs_clarification', candidates=candidate_groups)
    source = tmp_path / 'original.json'
    source.write_text(json.dumps({'cases': [{'case_id': 'ambiguity', 'expected_outcome': 'needs_clarification',
                                          'run_id': 'existing'}]}))
    output = tmp_path / 'collected.json'
    with api_server(result_api(run)) as (url, _):
        proc = cli(url, output, '--collect', str(source))
    assert proc.returncode == (0 if passed else 1), proc.stderr
    checks = json.loads(output.read_text())['cases'][0]['collection']['checks']
    assert checks['candidates'] is passed


@pytest.mark.parametrize('removed', [None, 'paths', 'evidence', 'assertions'])
def test_conflict_requires_paths_and_both_conflicting_assertions_with_evidence(tmp_path, removed):
    run = completed_run()
    run['result'].update(outcome='conflicting_evidence',
        paths=[{'entity_ids': ['A', 'B', 'C', 'D'], 'assertion_ids': ['a1', 'a2', 'a3']},
               {'entity_ids': ['A', 'B', 'C', 'D'], 'assertion_ids': ['a4', 'a2', 'a3']}],
        evidence=[{'id': 'ev1'}, {'id': 'ev2'}, {'id': 'ev3'}, {'id': 'ev4'}],
        assertions=[{'id': 'a1', 'conflict_group_id': 'equity-A-B', 'evidence_ids': ['ev1']},
                    {'id': 'a4', 'conflict_group_id': 'equity-A-B', 'evidence_ids': ['ev4']}])
    if removed:
        run['result'][removed] = []
    source = tmp_path / 'original.json'
    source.write_text(json.dumps({'cases': [{'case_id': 'conflict', 'expected_outcome': 'conflicting_evidence',
                                          'run_id': 'existing'}]}))
    output = tmp_path / 'collected.json'
    with api_server(result_api(run)) as (url, _):
        proc = cli(url, output, '--collect', str(source))
    assert proc.returncode == (0 if removed is None else 1), proc.stderr
    checks = json.loads(output.read_text())['cases'][0]['collection']['checks']
    assert checks['conflict_paths'] is (removed != 'paths')
    assert checks['conflict_evidence'] is (removed != 'evidence')
    assert checks['conflict_assertions'] is (removed not in {'assertions', 'evidence'})


def test_collect_preserves_previous_collection_observations(tmp_path):
    source = tmp_path / 'original.json'
    prior = {'all_checks_passed': False, 'custom': 'previous attempt'}
    previous_entry = {'state': 'pending', 'run': {'status': 'running'}}
    source.write_text(json.dumps({'collection': prior, 'cases': [
        {'case_id': 'path', 'run_id': 'existing', 'expected_outcome': 'supported', 'collection': previous_entry}]}))
    output = tmp_path / 'collected.json'
    with api_server(result_api(completed_run())) as (url, _):
        proc = cli(url, output, '--collect', str(source))
    assert proc.returncode == 0, proc.stderr
    report = json.loads(output.read_text())
    assert report['collection']['previous'] == prior
    assert report['cases'][0]['collection']['previous'] == previous_entry


@pytest.mark.parametrize('reply', [None, (202, {'run_id': '../health'})])
def test_probe_unknown_create_result_never_retries_or_cancels_unknown_run(tmp_path, reply):
    def respond(method, path, body):
        if path == '/api/health':
            return 200, {'model_configured': True}
        return reply
    output = tmp_path / 'probe.json'
    with api_server(respond) as (url, requests):
        proc = cli(url, output)
    assert proc.returncode == 1, proc.stderr
    assert 'Traceback' not in proc.stderr
    assert [(m, p) for m, p, _ in requests] == [('GET', '/api/health'), ('POST', '/api/investigations')]
    entry = json.loads(output.read_text())['cases'][0]
    assert entry['state'] == 'unresolved'
    assert entry['checks_passed'] is False


@pytest.mark.parametrize('source_text', ['not json', '[]', '{}', '{"cases": {}}'])
def test_collect_invalid_report_is_structured_without_network(tmp_path, source_text):
    source = tmp_path / 'original.json'
    source.write_text(source_text)
    output = tmp_path / 'collected.json'
    with api_server(result_api(completed_run())) as (url, requests):
        proc = cli(url, output, '--collect', str(source))
    assert proc.returncode == 1
    assert 'Traceback' not in proc.stderr
    assert requests == []
    report = json.loads(output.read_text())
    assert report['collection']['errors'][0]['code'] == 'invalid_data'
    assert report['collection']['all_checks_passed'] is False
    assert source.read_text() == source_text


@pytest.mark.parametrize('option,value', [('--deadline', '0'), ('--deadline', 'nan'),
    ('--deadline', 'inf'), ('--cancel-timeout', '-1'), ('--request-timeout', '0')])
def test_invalid_time_budgets_are_rejected_before_network(tmp_path, option, value):
    with api_server(result_api(completed_run())) as (url, requests):
        proc = cli(url, tmp_path / 'report.json', option, value)
    assert proc.returncode == 2, proc.stderr
    assert requests == []
