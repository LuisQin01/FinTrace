"""Real HTTP + real provider + fictional Relate workflow probe.

Run against an explicitly configured local FinTrace server. Results are software
checks on fictional data, never human-scored financial task quality.
"""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import signal
import time

import httpx

CASES = [
    ('path', '虚构乙到虚构星品牌有哪些关系路径？', 'supported'),
    ('conflict', '虚构甲到虚构星品牌有哪些关系路径？', 'conflicting_evidence'),
    ('ambiguity', '同名主体持有哪些公司？', 'needs_clarification'),
    ('missing', '虚构甲是否与虚构孤立公司存在关系？', 'insufficient_evidence'),
    ('unsupported', '预测虚构甲的股价', 'unsupported'),
    ('incoming', '哪些主体直接持有虚构丙？', 'supported'),
]


PENDING = {'queued', 'running', 'cancelling'}
TERMINAL = {'completed', 'failed', 'cancelled', 'interrupted'}
DATA_ERRORS = (ValueError, TypeError, KeyError, AttributeError)


def failure(exc, stage):
    code = 'invalid_data'
    error = {'stage': stage, 'message': str(exc)}
    if isinstance(exc, httpx.HTTPStatusError):
        code = 'http_error'
        error['http_status'] = exc.response.status_code
    elif isinstance(exc, httpx.RequestError):
        code = 'network_error'
    error['code'] = code
    return {'state': 'unresolved', 'checks_passed': False, 'checks': {}, 'error': error}


def get_run(client, rid, **kwargs):
    response = client.get('/api/investigations/' + rid, **kwargs)
    response.raise_for_status()
    run = response.json()
    if not isinstance(run, dict) or run.get('run_id') != rid or run.get('status') not in PENDING | TERMINAL:
        raise ValueError('Invalid run identity or status')
    return run


def inspect_run(client, entry, run):
    result = run.get('result') or {}
    checks = {'completed': run['status'] == 'completed',
              'outcome': result.get('outcome') == entry['expected_outcome'],
              'fixture_label': result.get('mode') == 'fixture_model' and result.get('dataset_kind') == 'fixture',
              'model_called': result.get('usage', {}).get('model_calls', 0) > 0}
    rid = entry['run_id']
    if run['status'] == 'completed':
        export = client.get(f'/api/investigations/{rid}/export?format=json')
        checks['json_export'] = export.status_code == 200 and export.json() == result
        md = client.get(f'/api/investigations/{rid}/export?format=md')
        checks['markdown'] = md.status_code == 200 and 'fixture_model' in md.text and '虚构' in md.text
        if entry['case_id'] == 'path':
            checks['path'] = any(p['entity_ids'] == ['B', 'C', 'D'] for p in result['paths'])
            checks['evidence'] = {e['id'] for e in result['evidence']} == {'ev2', 'ev3'}
        if entry['case_id'] == 'incoming':
            checks['direction'] = {a['id'] for a in result['assertions']} == {'a2'}
        if entry['case_id'] == 'ambiguity':
            checks['candidates'] = any(
                {entity['id'] for entity in group['entities']} == {'A', 'E'}
                for group in result.get('candidates', []))
        if entry['case_id'] == 'conflict':
            checks['conflict_paths'] = any(
                path['entity_ids'] == ['A', 'B', 'C', 'D'] for path in result['paths'])
            evidence_ids = {e['id'] for e in result['evidence']}
            checks['conflict_evidence'] = {'ev1', 'ev4'} <= evidence_ids
            assertions = {a['id']: a for a in result['assertions']}
            checks['conflict_assertions'] = all(
                aid in assertions and assertions[aid].get('conflict_group_id') == 'equity-A-B'
                and eid in assertions[aid].get('evidence_ids', []) and eid in evidence_ids
                for aid, eid in [('a1', 'ev1'), ('a4', 'ev4')])
    return {'run': run, 'state': 'pending' if run['status'] in PENDING else 'terminal',
            'checks': checks, 'checks_passed': all(checks.values())}


def validate_entry(entry):
    if not isinstance(entry, dict):
        raise ValueError('Case must be an object')
    rid = entry.get('run_id')
    if not isinstance(rid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', rid):
        raise ValueError('Missing or invalid run_id; no investigation will be created')
    expected = {case_id: outcome for case_id, _, outcome in CASES}
    if entry.get('case_id') not in expected or entry.get('expected_outcome') != expected[entry['case_id']]:
        raise ValueError('Missing or invalid case_id / expected_outcome')


def collect(args):
    summary = {'source': str(args.collect), 'started_at': datetime.now(timezone.utc).isoformat(), 'errors': []}
    report, cases = {}, []
    try:
        loaded = json.loads(args.collect.read_text(encoding='utf-8'))
        report = loaded if isinstance(loaded, dict) else {'source_report': loaded}
        if not isinstance(report.get('cases'), list) or not report['cases']:
            raise ValueError('Report must contain a nonempty cases list')
        cases = report['cases']
    except (OSError, *DATA_ERRORS) as exc:
        summary['errors'].append(failure(exc, 'input')['error'])
    if 'collection' in report:
        summary['previous'] = report['collection']
    report['collection'] = summary
    with httpx.Client(base_url=args.url, timeout=args.request_timeout, trust_env=False) as client:
        for index, entry in enumerate(cases):
            previous = entry.get('collection') if isinstance(entry, dict) else None
            has_previous = isinstance(entry, dict) and 'collection' in entry
            run = None
            try:
                validate_entry(entry)
                run = get_run(client, entry['run_id'])
                entry['collection'] = inspect_run(client, entry, run)
            except (httpx.HTTPError, *DATA_ERRORS) as exc:
                observation = failure(exc, 'collect')
                summary['errors'].append({'case_index': index, **observation['error']})
                if isinstance(entry, dict):
                    entry['collection'] = observation
                    if run is not None:
                        entry['collection']['run'] = run
            if has_previous:
                entry['collection']['previous'] = previous
    summary['all_checks_passed'] = not summary['errors'] and bool(report['cases']) and all(
        c['collection']['checks_passed'] for c in report['cases'])
    summary['finished_at'] = datetime.now(timezone.utc).isoformat()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps({'output': str(args.output), **report['collection']}, ensure_ascii=False))
    return 0 if report['collection']['all_checks_passed'] else 1


def poll_run(client, entry, seconds, request_timeout):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = get_run(client, entry['run_id'], timeout=min(request_timeout, max(0.001, deadline - time.monotonic())))
        entry['run'] = run
        if run['status'] in TERMINAL:
            return run
        time.sleep(min(0.2, max(0, deadline - time.monotonic())))
    return None


def cancel_and_read(client, entry, args):
    cancellation = {'attempted': True, 'confirmed_terminal': False}
    entry['cancellation'] = cancellation
    try:
        response = client.post('/api/investigations/' + entry['run_id'] + '/cancel',
                               timeout=min(args.request_timeout, args.cancel_timeout))
        cancellation['http_status'] = response.status_code
        response.raise_for_status()
    except (httpx.HTTPError, *DATA_ERRORS) as exc:
        cancellation['error'] = failure(exc, 'cancel')['error']
    # A cancel response can race completion or lie about resource release.
    # Always GET the authoritative run, even when cancellation failed.
    try:
        run = poll_run(client, entry, args.cancel_timeout, args.request_timeout)
        if run is not None:
            cancellation['confirmed_terminal'] = True
            entry.update(inspect_run(client, entry, run))
            return
    except (httpx.HTTPError, *DATA_ERRORS) as exc:
        cancellation['readback_error'] = failure(exc, 'cancel_readback')['error']
    entry.update(state='unresolved', checks_passed=False)


def probe(args):
    def interrupt(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    interrupted = False
    report = {'scope': 'real_model_fictional_data_only', 'started_at': datetime.now(timezone.utc).isoformat(),
              'human_scored': 0, 'cases': [], 'requested_cases': args.limit, 'all_checks_passed': False}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)

    def save():
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    with httpx.Client(base_url=args.url, timeout=args.request_timeout, trust_env=False) as client:
        response = client.get('/api/health')
        response.raise_for_status()
        report['health'] = response.json()
        if not report['health']['model_configured']:
            raise SystemExit('Model is not configured; no investigations created.')
        save()
        for case_id, question, expected in CASES[:args.limit]:
            entry = {'case_id': case_id, 'question': question, 'expected_outcome': expected,
                     'human_judgment': None, 'judged_by': None, 'checks_passed': False, 'state': 'pending'}
            report['cases'].append(entry)
            save()
            known_run = False
            try:
                response = client.post('/api/investigations', json={
                    'question': question, 'snapshot_id': 'fixture-2025', 'mode': 'fixture_model'})
                entry['http_status'] = response.status_code
                response.raise_for_status()
                if response.status_code != 202:
                    raise ValueError('Expected 202 when creating an investigation')
                entry['run_id'] = response.json()['run_id']
                validate_entry(entry)
                known_run = True
                save()
                run = poll_run(client, entry, args.deadline, args.request_timeout)
                if run is None:
                    entry['stop_reason'] = 'deadline'
                    save()
                    cancel_and_read(client, entry, args)
                else:
                    entry.update(inspect_run(client, entry, run))
            except KeyboardInterrupt:
                interrupted = True
                entry.update(stop_reason='interrupted', state='unresolved', checks_passed=False)
                save()
                if known_run and entry.get('run', {}).get('status') not in TERMINAL:
                    cancel_and_read(client, entry, args)
            except (httpx.HTTPError, *DATA_ERRORS) as exc:
                entry.update(failure(exc, 'probe'))
                entry['stop_reason'] = 'error'
                save()
                if known_run and entry.get('run', {}).get('status') not in TERMINAL:
                    cancel_and_read(client, entry, args)
            save()
            observed = entry.get('run', {})
            result = observed.get('result') or {}
            print(json.dumps({'case_id': case_id, 'status': observed.get('status', entry['state']),
                              'outcome': result.get('outcome') if isinstance(result, dict) else None,
                              'checks': entry.get('checks', {}),
                              'error': entry.get('error') or observed.get('error')}, ensure_ascii=False), flush=True)
            if entry.get('stop_reason'):
                break
    report['finished_at'] = datetime.now(timezone.utc).isoformat()
    report['all_checks_passed'] = len(report['cases']) == args.limit and all(
        c['checks_passed'] and not c.get('stop_reason') for c in report['cases'])
    save()
    print(json.dumps({'output': str(args.output), 'all_checks_passed': report['all_checks_passed']}, ensure_ascii=False))
    return 130 if interrupted else (0 if report['all_checks_passed'] else 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8000')
    parser.add_argument('--limit', type=int, choices=range(1, len(CASES) + 1), default=len(CASES))
    parser.add_argument('--output', type=Path, default=Path('artifacts/model-workflow.json'))
    parser.add_argument('--collect', '--reconcile', type=Path, help='Read existing runs from a report; GET only.')
    parser.add_argument('--deadline', type=float, default=100, help='Seconds to poll each newly created run.')
    parser.add_argument('--cancel-timeout', type=float, default=5, help='Seconds for cancellation and again for terminal readback.')
    parser.add_argument('--request-timeout', type=float, default=15, help='HTTP timeout in seconds.')
    args = parser.parse_args()
    for option in ('deadline', 'cancel_timeout', 'request_timeout'):
        value = getattr(args, option)
        if not math.isfinite(value) or value <= 0:
            parser.error('--' + option.replace('_', '-') + ' must be finite and greater than zero')
    if args.output.exists():
        raise SystemExit('Output exists; choose a new path to preserve previous attempts.')
    raise SystemExit(collect(args) if args.collect else probe(args))


if __name__ == '__main__':
    main()
