"""Only invented candidate data and explicitly synthetic reviewer records are used."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from fintrace.graph import GraphService
from fintrace.ingestion import import_package, validate_package

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/prepare_reviewed_package.py'
REVIEW_SPEC = importlib.util.spec_from_file_location('candidate_review_for_test', ROOT / 'scripts/review_candidates.py')
review = importlib.util.module_from_spec(REVIEW_SPEC)
REVIEW_SPEC.loader.exec_module(review)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def write_candidate(root, rows):
    files = {}
    for name, records in rows.items():
        raw = ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in records).encode()
        (root / (name + '.jsonl')).write_bytes(raw)
        files[name + '.jsonl'] = sha(raw)
    write_json(root / 'manifest.json', dict(schema_version='1', normalization_version='1',
        snapshot_id='synthetic-candidate', dataset_kind='candidate', title='SYNTHETIC ONLY',
        version='1', reporting_period='2024', files=files))


def assets(root, rows):
    return {r['id']: {'pdf': sha((root / r['local_path']).read_bytes()),
                     'normalized_text': sha((root / r['normalized_text_path']).read_bytes())}
            for r in rows['reports']}


@pytest.fixture
def case(tmp_path):
    root = tmp_path / 'candidate'
    (root / 'sources').mkdir(parents=True)
    rows = dict(entities=[], reports=[], evidence=[], assertions=[])
    def record(identifier, **values):
        return dict(id=identifier, snapshot_id='synthetic-candidate', **values)
    for i in range(1, 5):
        rows['entities'].append(record(f'e{i}', canonical_name=f'Synthetic company {i}',
                                       entity_type='company', aliases_json='[]'))
    for i in (1, 2):
        pdf = root / f'sources/report {i}.pdf'
        pdf.write_bytes(f'%PDF-1.4\nSYNTHETIC report {i}\n'.encode())
        quote = f'Synthetic company {i} owns 50%.'
        text_path = root / f'sources/report {i}.txt'
        text_path.write_text(quote + '\nSynthetic unused tail\n', encoding='utf-8')
        rows['reports'].append(record(f'r{i}', title='SYNTHETIC report', publisher='Synthetic publisher',
            source_url=f'https://example.invalid/report{i}.pdf', reporting_period='2024',
            retrieved_at='2026-11-01T00:00:00Z', sha256=sha(pdf.read_bytes()),
            source_rights_note='Synthetic source claims permission; explicit input still required',
            local_path=f'sources/report {i}.pdf', normalized_text_path=f'sources/report {i}.txt',
            redistribution_allowed=True))
        rows['evidence'].append(record(f'ev{i}', report_id=f'r{i}', quote=quote, pdf_page_index=1,
            quote_match_status='matched', locator_json=json.dumps(dict(pdf_page_index=1,
            text_start=0, text_end=len(quote))), print_page_label=None))
        rows['assertions'].append(record(f'a{i}', subject_id='e1', object_id=f'e{i+1}',
            predicate='DIRECT_EQUITY', review_status='candidate', reviewer=None, reviewed_at=None,
            observed_in_report_id=f'r{i}', evidence_ids=[f'ev{i}'], equity_pct_decimal='50.00',
            qualifier_text='Synthetic capital only', valid_from='2024-01-01', valid_to=None,
            conflict_group_id='synthetic-conflict'))
    rows['evidence'].append(dict(rows['evidence'][0], id='ev-unused'))
    write_candidate(root, rows)
    state = review.initial_decisions(review.load_package(root))
    state['exported_at'] = '2026-11-30T01:00:00Z'
    for item in state['decisions']:
        item.update(status='accepted' if item['assertion_id'] == 'a1' else 'rejected',
                    reviewer='SYNTHETIC reviewer, not a real review', reviewed_at='2026-11-30T00:00:00Z',
                    note='SYNTHETIC conflict resolution and rejection rationale')
    for item in state['usage_basis']:
        item.update(basis='SYNTHETIC permission wording does not grant rights',
                    scope='Synthetic tests only', reference='synthetic-permission-reference',
                    reviewer='SYNTHETIC reviewer', reviewed_at='2026-11-30T00:00:00Z')
    decisions = tmp_path / 'decisions.json'
    write_json(decisions, state)
    permission = dict(schema_version='reviewed-package-permissions-1', source=copy.deepcopy(state['source']),
        decisions_sha256=sha(decisions.read_bytes()), source_assets_sha256=assets(root, rows),
        reports=[dict(report_id='r1', redistribution_allowed=False, reviewer='SYNTHETIC rights reviewer',
                      reviewed_at='2026-11-30T02:00:00Z', reference='synthetic-explicit-denial')])
    permissions = tmp_path / 'permissions.json'
    write_json(permissions, permission)
    return dict(root=root, rows=rows, state=state, decisions=decisions, permission=permission,
                permissions=permissions, output=tmp_path / 'reviewed', tmp=tmp_path)


def cli(case, *extra):
    assert SCRIPT.is_file(), 'reviewed package preparation tool is required'
    return subprocess.run([sys.executable, str(SCRIPT), '--package', str(case['root']),
        '--decisions', str(case['decisions']), '--permissions', str(case['permissions']),
        '--output', str(case['output']), '--snapshot-id', 'synthetic-reviewed', *extra],
        capture_output=True, text=True, timeout=30)


def tree_bytes(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}


def test_prepares_independent_pruned_package_with_audit_and_real_relate_queries(case):
    original = tree_bytes(case['root'])
    result = cli(case)
    assert result.returncode == 0, result.stdout + result.stderr
    package = validate_package(case['output'])
    assert package['manifest']['dataset_kind'] == 'live'
    assert package['manifest']['snapshot_id'] == 'synthetic-reviewed'
    assert package['counts'] == dict(entities=2, reports=1, evidence=1, assertions=1)
    a = package['assertions'][0]
    assert a['id'] == 'a1' and a['review_status'] == 'human_reviewed'
    assert a['reviewer'] == case['state']['decisions'][0]['reviewer']
    assert a['reviewed_at'] == case['state']['decisions'][0]['reviewed_at']
    for field in ('predicate', 'equity_pct_decimal', 'qualifier_text', 'valid_from', 'conflict_group_id'):
        assert a[field] == case['rows']['assertions'][0][field]
    assert package['reports'][0]['redistribution_allowed'] is False
    assert tree_bytes(case['root']) == original
    for name in ('entities', 'reports', 'evidence', 'assertions'):
        assert all(r['snapshot_id'] == 'synthetic-reviewed' for r in package[name])
    audit = json.loads((case['output'] / 'audit/provenance.json').read_text())
    assert audit['source'] == case['state']['source']
    assert audit['decisions_sha256'] == sha(case['decisions'].read_bytes())
    assert audit['permissions_sha256'] == sha(case['permissions'].read_bytes())
    assert audit['source_assets_sha256'] == case['permission']['source_assets_sha256']
    assert audit['output_snapshot_id'] == 'synthetic-reviewed'
    assert audit['output_manifest_sha256'] == sha((case['output'] / 'manifest.json').read_bytes())
    assert audit['accepted_assertion_ids'] == ['a1']
    assert audit['rejected_assertion_ids'] == ['a2']
    assert (case['output'] / 'audit/decisions.json').read_bytes() == case['decisions'].read_bytes()
    assert (case['output'] / 'audit/permissions.json').read_bytes() == case['permissions'].read_bytes()
    report = package['reports'][0]
    assert (case['output'] / report['local_path']).read_bytes() == (case['root'] / case['rows']['reports'][0]['local_path']).read_bytes()
    assert len(list((case['output'] / 'sources').rglob('*.pdf'))) == 1
    assert not list(case['tmp'].glob('.*staging*'))
    assert not (case['tmp'] / 'runtime').exists()
    # Delete only the synthetic source to prove the output is self-contained.
    shutil.rmtree(case['root'])
    runtime = case['tmp'] / 'isolated-test-runtime'
    imported = import_package(case['output'], runtime)
    assert imported['counts'] == package['counts']
    graph = GraphService(runtime)
    try:
        assert graph.snapshots()[0]['dataset_kind'] == 'live'
        assert [r['id'] for r in graph.assertions('synthetic-reviewed', ['a1', 'a2'])] == ['a1']
        assert [r['id'] for r in graph.entities('synthetic-reviewed', '')] == ['e1', 'e2']
        assert graph.paths('synthetic-reviewed', 'e1', 'e2')['paths'] == [
            {'entity_ids': ['e1', 'e2'], 'assertion_ids': ['a1']}]
        assert graph.evidence('synthetic-reviewed', 'ev1')['quote'] == case['rows']['evidence'][0]['quote']
        assert graph.evidence('synthetic-reviewed', 'ev2') is None
        assert graph.report('synthetic-reviewed', 'r1')['redistribution_allowed'] is False
    finally:
        graph.close()


def assert_refused(case, result):
    assert result.returncode == 2, result.stdout + result.stderr
    assert json.loads(result.stdout)['valid'] is False
    assert json.loads(result.stdout)['errors']
    assert not case['output'].exists()
    assert not list(case['tmp'].glob('.reviewed-staging-*'))


@pytest.mark.parametrize('mutation', [
    'schema', 'extra', 'source', 'decisions_hash', 'assets_hash', 'assets_missing',
    'missing_report', 'duplicate_report', 'unknown_report', 'extra_report_field',
    'missing_boolean', 'placeholder_reviewer', 'invalid_time', 'empty_reference',
    'true_text', 'false_text', 'integer', 'null', 'duplicate_json_key',
])
def test_requires_strict_explicit_bound_permissions(case, mutation):
    p = case['permission']
    r = p['reports'][0]
    if mutation == 'schema': p['schema_version'] = 'guess'
    elif mutation == 'extra': p['allow_all'] = True
    elif mutation == 'source': p['source']['snapshot_id'] = 'another'
    elif mutation == 'decisions_hash': p['decisions_sha256'] = '0' * 64
    elif mutation == 'assets_hash': p['source_assets_sha256']['r2']['normalized_text'] = '0' * 64
    elif mutation == 'assets_missing': del p['source_assets_sha256']['r2']
    elif mutation == 'missing_report': p['reports'] = []
    elif mutation == 'duplicate_report': p['reports'] *= 2
    elif mutation == 'unknown_report': r['report_id'] = 'r2'
    elif mutation == 'extra_report_field': r['scope'] = 'everything'
    elif mutation == 'missing_boolean': del r['redistribution_allowed']
    elif mutation == 'placeholder_reviewer': r['reviewer'] = 'pending'
    elif mutation == 'invalid_time': r['reviewed_at'] = '2026-11-30T02:00:00'
    elif mutation == 'empty_reference': r['reference'] = ' '
    elif mutation == 'true_text': r['redistribution_allowed'] = 'true'
    elif mutation == 'false_text': r['redistribution_allowed'] = 'false'
    elif mutation == 'integer': r['redistribution_allowed'] = 1
    elif mutation == 'null': r['redistribution_allowed'] = None
    write_json(case['permissions'], p)
    if mutation == 'duplicate_json_key':
        raw = case['permissions'].read_text()
        case['permissions'].write_text(raw.replace('"redistribution_allowed": false',
            '"redistribution_allowed": true, "redistribution_allowed": false'))
    assert_refused(case, cli(case))


def test_only_explicit_true_allows_redistribution(case):
    case['permission']['reports'][0]['redistribution_allowed'] = True
    write_json(case['permissions'], case['permission'])
    result = cli(case)
    assert result.returncode == 0, result.stdout + result.stderr
    assert validate_package(case['output'])['reports'][0]['redistribution_allowed'] is True


def rebind(case):
    """Synthetic authoring only: bind intentionally malformed source test inputs."""
    case['state']['source'] = dict(snapshot_id='synthetic-candidate', sha256={
        name: sha((case['root'] / name).read_bytes()) for name in ('manifest.json', *review.JSONL)})
    write_json(case['decisions'], case['state'])
    case['permission']['source'] = copy.deepcopy(case['state']['source'])
    case['permission']['decisions_sha256'] = sha(case['decisions'].read_bytes())
    case['permission']['source_assets_sha256'] = assets(case['root'], case['rows'])
    write_json(case['permissions'], case['permission'])


@pytest.mark.parametrize('mutation', ['pending', 'usage_pending', 'all_rejected', 'missing_decision',
    'duplicate_decision', 'unknown_decision', 'schema', 'extra', 'bad_reviewer', 'bad_timestamp',
    'conflict_note', 'reject_note', 'duplicate_json_key', 'not_exported'])
def test_refuses_incomplete_or_invalid_decisions(case, mutation):
    state = case['state']
    if mutation == 'pending': state['decisions'][0].update(status='pending', reviewer=None, reviewed_at=None)
    elif mutation == 'usage_pending': state['usage_basis'][0]['basis'] = ''
    elif mutation == 'all_rejected':
        for item in state['decisions']: item['status'] = 'rejected'
        case['permission']['reports'] = []
    elif mutation == 'missing_decision': state['decisions'].pop()
    elif mutation == 'duplicate_decision': state['decisions'].append(state['decisions'][0])
    elif mutation == 'unknown_decision': state['decisions'][0]['assertion_id'] = 'unknown'
    elif mutation == 'schema': state['schema_version'] = 'other'
    elif mutation == 'extra': state['auto_approve'] = True
    elif mutation == 'bad_reviewer': state['decisions'][0]['reviewer'] = '待填写'
    elif mutation == 'bad_timestamp': state['decisions'][0]['reviewed_at'] = '2026-99-30T00:00:00Z'
    elif mutation == 'conflict_note': state['decisions'][0]['note'] = ''
    elif mutation == 'reject_note': state['decisions'][1]['note'] = ''
    elif mutation == 'not_exported': state['exported_at'] = None
    rebind(case)
    if mutation == 'duplicate_json_key':
        raw = case['decisions'].read_text()
        case['decisions'].write_text(raw.replace('"status": "accepted"',
            '"status": "rejected", "status": "accepted"'))
        case['permission']['decisions_sha256'] = sha(case['decisions'].read_bytes())
        write_json(case['permissions'], case['permission'])
    assert_refused(case, cli(case))


@pytest.mark.parametrize('mutation', ['manifest_version', 'manifest_extra', 'retained_entity',
    'unused_entity', 'rejected_assertion', 'unused_evidence', 'retained_report', 'discarded_report'])
def test_validates_full_source_schema_even_for_discarded_records(case, mutation):
    rows = case['rows']
    if mutation == 'retained_entity': rows['entities'][0]['entity_type'] = 'invalid'
    elif mutation == 'unused_entity': rows['entities'][3]['extra'] = True
    elif mutation == 'rejected_assertion': rows['assertions'][1]['equity_pct_decimal'] = 'NaN'
    elif mutation == 'unused_evidence': rows['evidence'][2]['quote_match_status'] = 'invented'
    elif mutation == 'retained_report': del rows['reports'][0]['retrieved_at']
    elif mutation == 'discarded_report': del rows['reports'][1]['retrieved_at']
    write_candidate(case['root'], rows)
    if mutation.startswith('manifest_'):
        path = case['root'] / 'manifest.json'
        manifest = json.loads(path.read_text())
        if mutation == 'manifest_version': manifest['schema_version'] = '2'
        else: manifest['extra'] = True
        write_json(path, manifest)
    rebind(case)
    assert_refused(case, cli(case))


@pytest.mark.parametrize('filename', ['manifest.json', *review.JSONL, 'sources/report 1.pdf',
    'sources/report 1.txt', 'sources/report 2.txt'])
def test_refuses_source_drift_including_unquoted_text(case, filename):
    path = case['root'] / filename
    path.write_bytes(path.read_bytes() + b'\n')
    if filename in review.JSONL:
        manifest_path = case['root'] / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['files'][filename] = sha(path.read_bytes())
        write_json(manifest_path, manifest)
    assert_refused(case, cli(case))


@pytest.mark.parametrize('kind', ['inside', 'same', 'symlink_parent', 'existing_empty',
    'existing_file', 'existing_nonempty', 'dangling_symlink'])
def test_refuses_unsafe_output_without_mutating_any_existing_path(case, kind):
    output = case['output']
    if kind == 'inside': output = case['root'] / 'reviewed'
    elif kind == 'same': output = case['root']
    elif kind == 'symlink_parent':
        link = case['tmp'] / 'alias'
        link.symlink_to(case['root'], target_is_directory=True)
        output = link / 'reviewed'
    elif kind == 'existing_empty': output.mkdir()
    elif kind == 'existing_file': output.write_text('untouched')
    elif kind == 'existing_nonempty':
        output.mkdir()
        (output / 'sentinel').write_text('untouched')
    elif kind == 'dangling_symlink': output.symlink_to(case['tmp'] / 'absent')
    before = tree_bytes(case['tmp'])
    case['output'] = output
    result = cli(case)
    assert result.returncode == 2, result.stdout + result.stderr
    assert json.loads(result.stdout)['valid'] is False
    assert tree_bytes(case['tmp']) == before
    if kind == 'dangling_symlink':
        assert output.is_symlink() and not (case['tmp'] / 'absent').exists()
    assert not list(case['tmp'].glob('.reviewed-staging-*'))


@pytest.mark.parametrize('snapshot', ['synthetic-candidate', '', '   ', 'pending', 'x' * 201])
def test_requires_new_valid_snapshot_id(case, snapshot):
    assert_refused(case, cli(case, '--snapshot-id', snapshot))


@pytest.mark.parametrize('kind', ['relative', 'absolute', 'symlink'])
def test_refuses_source_path_escape(case, kind):
    source = case['root'] / case['rows']['reports'][0]['local_path']
    outside = case['tmp'] / 'outside.pdf'
    outside.write_bytes(source.read_bytes())
    if kind == 'relative': case['rows']['reports'][0]['local_path'] = '../outside.pdf'
    elif kind == 'absolute': case['rows']['reports'][0]['local_path'] = str(outside)
    else:
        source.unlink()
        source.symlink_to(outside)
    write_candidate(case['root'], case['rows'])
    rebind(case)
    assert_refused(case, cli(case))


def load_tool(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location('prepare_reviewed_for_test', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_atomic_publish_does_not_replace_a_directory_created_during_validation(case, monkeypatch):
    tool = load_tool(monkeypatch)
    def validate_then_race(root):
        validated = validate_package(root)
        assert not case['output'].exists()
        case['output'].mkdir()
        return validated
    monkeypatch.setattr(tool, 'validate_package', validate_then_race)
    with pytest.raises(OSError):
        tool.prepare_package(case['root'], case['decisions'], case['permissions'],
                             case['output'], 'synthetic-reviewed')
    assert case['output'].is_dir() and not list(case['output'].iterdir())
    assert not list(case['tmp'].glob('.reviewed-staging-*'))


@pytest.mark.parametrize('changed', ['manifest.json', 'sources/report 1.txt',
    'sources/report 2.pdf', 'decisions', 'permissions'])
def test_refuses_inputs_changed_during_staging(case, monkeypatch, changed):
    tool = load_tool(monkeypatch)
    def validate_then_drift(root):
        validated = validate_package(root)
        target = case[changed] if changed in ('decisions', 'permissions') else case['root'] / changed
        target.write_bytes(target.read_bytes() + b'\n')
        return validated
    monkeypatch.setattr(tool, 'validate_package', validate_then_drift)
    with pytest.raises(ValueError, match='变更|漂移'):
        tool.prepare_package(case['root'], case['decisions'], case['permissions'],
                             case['output'], 'synthetic-reviewed')
    assert not case['output'].exists()
    assert not list(case['tmp'].glob('.reviewed-staging-*'))


def test_staged_copy_must_match_full_bound_asset_bytes(case, monkeypatch):
    tool = load_tool(monkeypatch)
    original_read = Path.read_bytes
    target = case['root'] / case['rows']['reports'][0]['normalized_text_path']
    read_count = 0
    def changed_on_copy(path):
        nonlocal read_count
        data = original_read(path)
        if path == target:
            read_count += 1
            if read_count == 2:
                return data + b'Synthetic raced bytes outside quoted spans\n'
        return data
    monkeypatch.setattr(Path, 'read_bytes', changed_on_copy)
    with pytest.raises(ValueError, match='变更|漂移'):
        tool.prepare_package(case['root'], case['decisions'], case['permissions'],
                             case['output'], 'synthetic-reviewed')
    assert not case['output'].exists()
    assert not list(case['tmp'].glob('.reviewed-staging-*'))


def test_full_backend_validation_failure_removes_staging(case):
    case['rows']['evidence'][0]['quote_match_status'] = 'not_checked'
    write_candidate(case['root'], case['rows'])
    rebind(case)
    result = cli(case)
    assert_refused(case, result)
    assert 'answerable assertion requires matched evidence' in result.stdout


def test_io_failure_cleans_partially_written_staging(case, monkeypatch):
    tool = load_tool(monkeypatch)
    original = Path.write_bytes
    def fail_on_text(path, data):
        if path.name == '0.txt' and path.parent.name == 'sources':
            raise OSError('synthetic disk failure')
        return original(path, data)
    monkeypatch.setattr(Path, 'write_bytes', fail_on_text)
    before = tree_bytes(case['root'])
    with pytest.raises(OSError, match='synthetic disk failure'):
        tool.prepare_package(case['root'], case['decisions'], case['permissions'],
                             case['output'], 'synthetic-reviewed')
    assert not case['output'].exists()
    assert not list(case['tmp'].glob('.reviewed-staging-*'))
    assert tree_bytes(case['root']) == before


@pytest.mark.parametrize('target', ['decisions', 'permissions', 'manifest'])
@pytest.mark.parametrize('raw', ['[]', 'null', '{"value": NaN}', '{invalid'])
def test_invalid_json_shape_is_a_structured_refusal(case, target, raw):
    path = case['root'] / 'manifest.json' if target == 'manifest' else case[target]
    path.write_text(raw)
    assert_refused(case, cli(case))
