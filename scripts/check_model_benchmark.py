"""Check fictional benchmark structure against frozen cases; never human-grade."""
import argparse
import json
from pathlib import Path

from fintrace.model import validate_claims
from review_candidates import read_json


def rows(path):
    return [read_json(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def unique(items):
    result = {}
    for item in items:
        identifier = item.get('case_id')
        if not isinstance(identifier, str) or not identifier.strip() or identifier in result:
            raise ValueError('Missing or duplicate case_id')
        result[identifier] = item
    return result


def check(case, record):
    if record is None:
        return {'observed': False}
    run = record['run']
    result = run.get('result') or {}
    facts = {a['id']: a for a in result.get('assertions', [])}
    evidence = {e['id']: e for e in result.get('evidence', [])}
    claims = result.get('claims', [])
    calls = result.get('usage', {}).get('model_calls')
    checks = {
        'frozen_input': record['input'] == case,
        'run_identity': run['question'] == case['question'] and run['snapshot_id'] == case['snapshot_id'],
        'completed': run['status'] == 'completed',
        'outcome': result.get('outcome') == case['expected_outcome'],
        'provenance': run['mode'] == result.get('mode') == 'fixture_model'
            and result.get('dataset_kind') == 'fixture' and result.get('model_execution') == 'remote'
            and result.get('snapshot_id') == case['snapshot_id'],
        'model_called': type(calls) is int and calls > 0,
        'citations': validate_claims(claims, list(facts.values()), list(evidence.values()))
            if result.get('outcome') == 'supported' else not claims,
        'evidence_links': all(a['evidence_ids'] and set(a['evidence_ids']) <= evidence.keys() for a in facts.values()),
    }
    paths = result.get('paths', [])
    checks['path_integrity'] = all(
        1 <= len(p['assertion_ids']) <= 3
        and len(p['entity_ids']) == len(p['assertion_ids']) + 1
        and len(set(p['entity_ids'])) == len(p['entity_ids'])
        and all(aid in facts and facts[aid]['subject_id'] == p['entity_ids'][i]
                and facts[aid]['object_id'] == p['entity_ids'][i + 1]
                for i, aid in enumerate(p['assertion_ids'])) for p in paths)
    if 'expected_path' in case:
        checks['expected_path'] = any(p['entity_ids'] == case['expected_path'] for p in paths)
    for kind in ('assertion', 'evidence', 'entity'):
        actual = {a['id'] for a in result.get({'assertion': 'assertions', 'evidence': 'evidence', 'entity': 'entities'}[kind], [])}
        exact, required = f'expected_{kind}_ids', f'required_{kind}_ids'
        if exact in case:
            checks[exact] = actual == set(case[exact])
        if required in case:
            checks[required] = set(case[required]) <= actual
    if 'expected_candidate_ids' in case:
        checks['candidates'] = any({e['id'] for e in g['entities']} == set(case['expected_candidate_ids'])
                                   for g in result.get('candidates', []))
    if 'expected_max_depth' in case:
        plans = [e for e in run.get('events', []) if e['tool'] == 'query_plan']
        checks['max_depth'] = bool(plans) and plans[-1].get('max_depth') == case['expected_max_depth']
        checks['path_depth'] = all(len(p['assertion_ids']) <= case['expected_max_depth'] for p in paths)
    return checks


def analyze(cases_path, results_path):
    cases, records = unique(rows(cases_path)), unique(rows(results_path))
    if not cases or records.keys() - cases.keys():
        raise ValueError('Empty cases or unknown result case_id')
    if any(c.get('dataset_kind') != 'fixture' for c in cases.values()):
        raise ValueError('This checker only accepts explicitly fictional cases')
    output = []
    for cid, case in cases.items():
        try:
            checks = check(case, records.get(cid))
            output.append({'case_id': cid, 'checks': checks, 'checks_passed': all(checks.values())})
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            output.append({'case_id': cid, 'checks_passed': False, 'error': f'Invalid record: {exc}'})
    return {'scope': 'mechanical_checks_fictional_data_only', 'expected_cases': len(cases),
            'observed_cases': len(records), 'missing_case_ids': sorted(cases.keys() - records.keys()),
            'mechanical_passed': sum(r['checks_passed'] for r in output), 'human_scored': 0,
            'note': 'This checker does not score human judgments or certify answer semantics.',
            'all_checks_passed': all(r['checks_passed'] for r in output), 'cases': output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, required=True)
    parser.add_argument('--results', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        report = analyze(args.cases, args.results)
        code = 0 if report['all_checks_passed'] else 1
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        report, code = {'all_checks_passed': False, 'error': str(exc), 'human_scored': 0}, 2
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(text + '\n')
    print(text)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
