"""Mechanical benchmark checks, deliberately separate from human scoring."""
import json
from pathlib import Path
import subprocess
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]


def run_checker(tmp_path, cases, records):
    case_path, records_path = tmp_path / 'cases.jsonl', tmp_path / 'records.jsonl'
    case_path.write_text(''.join(json.dumps(c) + '\n' for c in cases))
    records_path.write_text(''.join(json.dumps(r) + '\n' for r in records))
    proc = subprocess.run([sys.executable, str(ROOT / 'scripts/check_model_benchmark.py'),
                           '--cases', str(case_path), '--results', str(records_path)], capture_output=True, text=True)
    return proc


def sample():
    case = {'case_id': 'depth', 'question': 'synthetic test', 'snapshot_id': 'fixture-2025',
            'dataset_kind': 'fixture', 'expected_outcome': 'insufficient_evidence',
            'expected_assertion_ids': [], 'expected_max_depth': 2}
    run = {'run_id': 'r1', 'status': 'completed', 'question': case['question'], 'snapshot_id': 'fixture-2025',
           'mode': 'fixture_model', 'events': [{'tool': 'query_plan', 'max_depth': 2}],
           'result': {'outcome': 'insufficient_evidence', 'mode': 'fixture_model', 'dataset_kind': 'fixture',
                      'model_execution': 'remote', 'usage': {'model_calls': 1}, 'assertions': [], 'evidence': [],
                      'paths': [], 'claims': [], 'snapshot_id': 'fixture-2025'}}
    return case, {'case_id': 'depth', 'input': case.copy(), 'run': run, 'human_judgment': None, 'judged_by': None}


def test_checker_uses_complete_case_set_and_keeps_human_scores_empty(tmp_path):
    case, record = sample()
    proc = run_checker(tmp_path, [case], [record])
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report['all_checks_passed'] is True
    assert report['human_scored'] == 0
    assert report['mechanical_passed'] == report['expected_cases'] == 1


@pytest.mark.parametrize('mutation', ['depth', 'claim', 'mode', 'question', 'input', 'missing', 'duplicate'])
def test_checker_does_not_pass_label_only_or_invalid_sources(tmp_path, mutation):
    case, record = sample()
    records = [record]
    if mutation == 'depth': record['run']['events'][0]['max_depth'] = 3
    if mutation == 'claim': record['run']['result']['claims'] = [{'text': 'invented', 'assertion_ids': ['absent'], 'evidence_ids': ['missing']}]
    if mutation == 'mode': record['run']['result']['model_execution'] = 'deterministic'
    if mutation == 'question': record['run']['question'] = 'different'
    if mutation == 'input': record['input']['expected_outcome'] = 'unsupported'
    if mutation == 'missing': records = []
    if mutation == 'duplicate': records = [record, record]
    proc = run_checker(tmp_path, [case], records)
    assert proc.returncode != 0
    report = json.loads(proc.stdout)
    assert report['all_checks_passed'] is False
