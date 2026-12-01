"""Review scoping uses invented sources only; no real candidates or review pages."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from fintrace.ingestion import import_package
from test_reviewed_package import (case as reviewed_case, sha, tree_bytes,
                                   write_candidate, write_json, review)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/prepare_review_scope.py'


@pytest.fixture
def case(reviewed_case):
    case = reviewed_case
    for a in case['rows']['assertions']:
        a['conflict_group_id'] = None
    # A same-report assertion excluded from scope: its evidence must remain visible.
    case['rows']['assertions'].append(dict(case['rows']['assertions'][0], id='a3',
        object_id='e4', evidence_ids=['ev-unused']))
    extra = case['rows']['evidence'][-1]
    extra['quote'] = 'Synthetic unused tail'
    text = (case['root'] / 'sources/report 1.txt').read_text()
    start = text.index(extra['quote'])
    extra['locator_json'] = json.dumps(dict(pdf_page_index=1, text_start=start,
                                           text_end=start + len(extra['quote'])))
    write_candidate(case['root'], case['rows'])
    case['output'] = case['tmp'] / 'scope'
    return case


def cli(case, ids=('a1',), snapshot='synthetic-scope'):
    assert SCRIPT.is_file(), 'candidate review scope tool is required'
    args = [sys.executable, str(SCRIPT), '--package', str(case['root']),
            '--output', str(case['output']), '--snapshot-id', snapshot]
    for identifier in ids:
        args.extend(['--assertion-id', identifier])
    return subprocess.run(args, capture_output=True, text=True, timeout=30)


def load_tool(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location('prepare_review_scope_test', SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assert_clean(case):
    assert not case['output'].exists()
    assert not list(case['tmp'].glob('.scope-staging-*'))


def test_refuses_partial_conflict_group_and_lists_every_missing_id(case):
    for a in case['rows']['assertions']:
        a['conflict_group_id'] = 'synthetic-conflict'
    write_candidate(case['root'], case['rows'])
    before = tree_bytes(case['root'])
    result = cli(case)
    assert result.returncode == 2, result.stdout + result.stderr
    error = ' '.join(json.loads(result.stdout)['errors'])
    assert 'synthetic-conflict' in error and 'a2' in error and 'a3' in error
    assert_clean(case)
    assert tree_bytes(case['root']) == before
    result = cli(case, ['a3', 'a2', 'a1'])
    assert result.returncode == 0, result.stdout + result.stderr
    assert [a['id'] for a in review.load_package(case['output'])['assertions']] == ['a1', 'a2', 'a3']


def test_independent_candidate_retains_all_report_evidence_and_exact_fields(case):
    before = tree_bytes(case['root'])
    source = review.load_package(case['root'])
    result = cli(case)
    assert result.returncode == 0, result.stdout + result.stderr
    package = review.load_package(case['output'])
    assert json.loads(result.stdout)['counts'] == dict(entities=2, reports=1, evidence=2, assertions=1)
    assert package['manifest']['dataset_kind'] == 'candidate'
    assert package['assertions'] == [dict(source['assertions'][0], snapshot_id='synthetic-scope')]
    assert package['evidence'] == [dict(e, snapshot_id='synthetic-scope')
                                   for e in source['evidence'] if e['report_id'] == 'r1']
    assert package['entities'] == [dict(e, snapshot_id='synthetic-scope')
                                   for e in source['entities'] if e['id'] in ('e1', 'e2')]
    report = package['reports'][0]
    expected_report = dict(source['reports'][0], snapshot_id='synthetic-scope',
                           local_path=report['local_path'], normalized_text_path=report['normalized_text_path'])
    assert report == expected_report
    for field in ('local_path', 'normalized_text_path'):
        output_asset = case['output'] / report[field]
        source_asset = case['root'] / source['reports'][0][field]
        assert output_asset.read_bytes() == source_asset.read_bytes()
        assert output_asset.stat().st_ino != source_asset.stat().st_ino
    provenance = json.loads((case['output'] / 'audit/provenance.json').read_text())
    assert provenance['schema_version'] == 'candidate-review-scope-1'
    assert provenance['source'] == dict(snapshot_id='synthetic-candidate', sha256=source['sha256'])
    assert provenance['selected_assertion_ids'] == ['a1']
    assert provenance['output_snapshot_id'] == 'synthetic-scope'
    assert provenance['output_manifest_sha256'] == sha((case['output'] / 'manifest.json').read_bytes())
    assert provenance['source_assets_sha256'] == {'r1': {
        'pdf': sha((case['root'] / source['reports'][0]['local_path']).read_bytes()),
        'normalized_text': sha((case['root'] / source['reports'][0]['normalized_text_path']).read_bytes())}}
    assert 'accepted_assertion_ids' not in provenance and 'rejected_assertion_ids' not in provenance
    assert tree_bytes(case['root']) == before
    assert not list(case['tmp'].glob('.scope-staging-*'))
    shutil.rmtree(case['root'])
    assert review.load_package(case['output'])['sha256'] == package['sha256']
    runtime = case['tmp'] / 'candidate-must-not-import'
    with pytest.raises(ValueError):
        import_package(case['output'], runtime)
    assert not runtime.exists()


@pytest.mark.parametrize('ids, message', [([], '非空'), (['a1', 'a1'], '重复'),
    (['a1', 'missing-id'], 'missing-id'), (['a1', ''], '有效'),
    (['a1', 'pending'], '有效'), (['a1', 3], '有效'), ('a1', '列表')])
def test_selection_must_be_explicit_unique_valid_and_known(case, monkeypatch, ids, message):
    tool = load_tool(monkeypatch)
    before = tree_bytes(case['root'])
    with pytest.raises(ValueError, match=message):
        tool.prepare_scope(case['root'], ids, case['output'], 'synthetic-scope')
    assert tree_bytes(case['root']) == before
    assert_clean(case)


@pytest.mark.parametrize('snapshot', ['', '  ', 'pending', 'synthetic-candidate', 's' * 201, None])
def test_requires_different_valid_snapshot(case, monkeypatch, snapshot):
    tool = load_tool(monkeypatch)
    with pytest.raises(ValueError, match='snapshot_id'):
        tool.prepare_scope(case['root'], ['a1'], case['output'], snapshot)
    assert_clean(case)


def test_preserves_literal_ids_and_requested_order_in_provenance(case):
    # Decomposed Unicode and spaces must not be normalized during selection.
    literal = 'a-e\u0301 internal space'
    case['rows']['assertions'][0]['id'] = literal
    write_candidate(case['root'], case['rows'])
    snapshot = 'scope-e\u0301 internal space'
    result = cli(case, ['a3', literal], snapshot)
    assert result.returncode == 0, result.stdout + result.stderr
    package = review.load_package(case['output'])
    assert [a['id'] for a in package['assertions']] == [literal, 'a3']
    assert package['manifest']['snapshot_id'] == snapshot
    provenance = json.loads((case['output'] / 'audit/provenance.json').read_text())
    assert provenance['selected_assertion_ids'] == ['a3', literal]


@pytest.mark.parametrize('option', ['--package', '--assertion-id', '--output', '--snapshot-id'])
def test_cli_requires_every_option_without_real_path_defaults(case, option):
    args = ['--package', str(case['root']), '--assertion-id', 'a1',
            '--output', str(case['output']), '--snapshot-id', 'synthetic-scope']
    index = args.index(option)
    del args[index:index + 2]
    result = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=30)
    assert result.returncode == 2 and option in result.stderr
    assert_clean(case)


@pytest.mark.parametrize('mutation', ['manifest', 'unused_entity', 'unselected_assertion',
    'supplement_entity_id', 'supplement_subject_id', 'supplement_invalid_status',
    'discarded_report', 'malformed_id', 'reviewer', 'status', 'broken_reference',
    'pdf_hash', 'text_span', 'jsonl_hash'])
def test_validates_entire_source_before_scoping(case, mutation):
    rows = case['rows']
    if mutation == 'unused_entity': rows['entities'][-1]['extra'] = True
    elif mutation == 'unselected_assertion': rows['assertions'][1]['equity_pct_decimal'] = 'NaN'
    elif mutation == 'supplement_entity_id': rows['evidence'][-1]['entity_id'] = 'e4'
    elif mutation == 'supplement_subject_id': rows['evidence'][-1]['subject_id'] = 'missing-entity'
    elif mutation == 'supplement_invalid_status': rows['evidence'][-1]['quote_match_status'] = 'invented'
    elif mutation == 'discarded_report': del rows['reports'][1]['retrieved_at']
    elif mutation == 'malformed_id': rows['entities'][-1]['id'] = 'e' * 201
    elif mutation == 'reviewer': rows['assertions'][1]['reviewer'] = 'SYNTHETIC person'
    elif mutation == 'status': rows['assertions'][1]['review_status'] = 'human_reviewed'
    elif mutation == 'broken_reference': rows['assertions'][1]['object_id'] = 'missing-entity'
    elif mutation == 'pdf_hash': rows['reports'][1]['sha256'] = '0' * 64
    elif mutation == 'text_span': rows['evidence'][-1]['quote'] = 'wrong text'
    write_candidate(case['root'], rows)
    if mutation == 'manifest':
        path = case['root'] / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest['normalization_version'] = '999'
        write_json(path, manifest)
    elif mutation == 'jsonl_hash':
        path = case['root'] / 'entities.jsonl'
        path.write_bytes(path.read_bytes() + b'\n')
    before = tree_bytes(case['root'])
    result = cli(case)
    assert result.returncode == 2, result.stdout + result.stderr
    assert json.loads(result.stdout)['valid'] is False
    assert tree_bytes(case['root']) == before
    assert_clean(case)


@pytest.mark.parametrize('kind', ['inside', 'same', 'empty_dir', 'nonempty_dir', 'file',
    'dangling_link', 'output_parent_link', 'source_root_link', 'source_asset_link',
    'source_parent_link', 'source_jsonl_link', 'relative_escape', 'absolute_escape', 'traversal'])
def test_refuses_unsafe_paths_without_changing_existing_files(case, kind):
    root, output = case['root'], case['output']
    asset = root / 'sources/report 2.txt'  # An excluded report must also be safe.
    if kind == 'inside': output = root / 'scope'
    elif kind == 'same': output = root
    elif kind in ('empty_dir', 'nonempty_dir'):
        output.mkdir()
        if kind == 'nonempty_dir': (output / 'sentinel').write_text('untouched')
    elif kind == 'file': output.write_text('untouched')
    elif kind == 'dangling_link': output.symlink_to(case['tmp'] / 'absent')
    elif kind == 'output_parent_link':
        link = case['tmp'] / 'alias'
        link.symlink_to(case['tmp'], target_is_directory=True)
        output = link / 'scope'
    elif kind == 'source_root_link':
        link = case['tmp'] / 'source-alias'
        link.symlink_to(root, target_is_directory=True)
        case['root'] = link
    elif kind in ('source_asset_link', 'source_jsonl_link'):
        path = asset if kind == 'source_asset_link' else root / 'reports.jsonl'
        duplicate = root / 'duplicate-source'
        duplicate.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(duplicate)
    elif kind == 'source_parent_link':
        directory = root / 'sources'
        directory.rename(root / 'actual-sources')
        directory.symlink_to(root / 'actual-sources', target_is_directory=True)
    else:
        outside = case['tmp'] / 'outside.txt'
        outside.write_bytes(asset.read_bytes())
        case['rows']['reports'][1]['normalized_text_path'] = {
            'relative_escape': '../outside.txt', 'absolute_escape': str(outside),
            'traversal': 'sources/../sources/report 2.txt'}[kind]
        write_candidate(root, case['rows'])
    case['output'] = output
    before = tree_bytes(root)
    result = cli(case)
    assert result.returncode == 2, result.stdout + result.stderr
    assert json.loads(result.stdout)['valid'] is False
    assert tree_bytes(root) == before
    if kind in ('file', 'nonempty_dir'):
        assert (output if kind == 'file' else output / 'sentinel').read_text() == 'untouched'
    elif kind == 'dangling_link': assert output.is_symlink() and not output.exists()
    elif kind not in ('same', 'empty_dir'): assert not output.exists()
    assert not list(case['tmp'].glob('.scope-staging-*'))
    assert not list(root.glob('.scope-staging-*'))


@pytest.mark.parametrize('changed', ['manifest.json', *review.JSONL,
    'sources/report 1.txt', 'sources/report 2.txt', 'sources/report 1.pdf', 'sources/report 2.pdf'])
def test_refuses_source_drift_after_staging(case, monkeypatch, changed):
    tool = load_tool(monkeypatch)
    validate = tool.validate_candidate
    def validate_then_drift(root):
        package = validate(root)
        if Path(root).name.startswith('.scope-staging-'):
            target = case['root'] / changed
            target.write_bytes(target.read_bytes() + b'\n')
        return package
    monkeypatch.setattr(tool, 'validate_candidate', validate_then_drift)
    with pytest.raises(ValueError, match='漂移|变更'):
        tool.prepare_scope(case['root'], ['a1'], case['output'], 'synthetic-scope')
    assert_clean(case)


def test_refuses_asset_drift_between_validation_and_hash_capture(case, monkeypatch):
    tool = load_tool(monkeypatch)
    load = tool.load_package
    def load_then_drift(root):
        package = load(root)
        if Path(root) == case['root']:
            target = case['root'] / 'sources/report 1.txt'
            target.write_bytes(target.read_bytes() + b'changed unquoted tail\n')
        return package
    monkeypatch.setattr(tool, 'load_package', load_then_drift)
    with pytest.raises(ValueError, match='漂移|变更'):
        tool.prepare_scope(case['root'], ['a1'], case['output'], 'synthetic-scope')
    assert_clean(case)


def test_copied_asset_must_match_full_source_hash(case, monkeypatch):
    tool = load_tool(monkeypatch)
    write = Path.write_bytes
    def corrupt_copy(path, data):
        if path.suffix == '.txt' and path.parent.parent.name.startswith('.scope-staging-'):
            data += b'changed bytes beyond all quoted spans\n'
        return write(path, data)
    monkeypatch.setattr(Path, 'write_bytes', corrupt_copy)
    before = tree_bytes(case['root'])
    with pytest.raises(ValueError, match='复制|漂移|校验'):
        tool.prepare_scope(case['root'], ['a1'], case['output'], 'synthetic-scope')
    assert tree_bytes(case['root']) == before
    assert_clean(case)


def test_racing_destination_is_not_replaced(case, monkeypatch):
    tool = load_tool(monkeypatch)
    validate = tool.validate_candidate
    def validate_then_race(root):
        package = validate(root)
        if Path(root).name.startswith('.scope-staging-'):
            case['output'].mkdir()
        return package
    monkeypatch.setattr(tool, 'validate_candidate', validate_then_race)
    with pytest.raises(OSError):
        tool.prepare_scope(case['root'], ['a1'], case['output'], 'synthetic-scope')
    assert case['output'].is_dir() and not list(case['output'].iterdir())
    assert not list(case['tmp'].glob('.scope-staging-*'))


def test_io_failure_only_cleans_own_staging(case, monkeypatch):
    tool = load_tool(monkeypatch)
    other = case['tmp'] / '.scope-staging-unrelated'
    other.mkdir()
    (other / 'sentinel').write_text('untouched')
    write = Path.write_bytes
    def fail_copy(path, data):
        if path.suffix == '.txt' and path.parent.parent.name.startswith('.scope-staging-'):
            raise OSError('synthetic disk failure')
        return write(path, data)
    monkeypatch.setattr(Path, 'write_bytes', fail_copy)
    before = tree_bytes(case['root'])
    with pytest.raises(OSError, match='synthetic disk failure'):
        tool.prepare_scope(case['root'], ['a1'], case['output'], 'synthetic-scope')
    assert tree_bytes(case['root']) == before
    assert not case['output'].exists()
    assert list(case['tmp'].glob('.scope-staging-*')) == [other]
    assert (other / 'sentinel').read_text() == 'untouched'


def test_scope_can_continue_review_and_reviewed_package_with_synthetic_records(case):
    result = cli(case)
    assert result.returncode == 0, result.stdout + result.stderr
    scope_before = tree_bytes(case['output'])
    package = review.load_package(case['output'])
    page = case['tmp'] / 'synthetic-review.html'
    generated = subprocess.run([sys.executable, str(ROOT / 'scripts/review_candidates.py'),
        'generate', '--package', str(case['output']), '--output', str(page)],
        capture_output=True, text=True, timeout=30)
    assert generated.returncode == 0, generated.stdout + generated.stderr
    assert json.loads(generated.stdout)['assertions'] == 1
    html = page.read_text()
    assert 'ev-unused' in html and 'Synthetic unused tail' in html
    state = review.initial_decisions(package)
    assert state['decisions'] == [dict(assertion_id='a1', status='pending',
                                      reviewer=None, reviewed_at=None, note='')]
    decisions = case['tmp'] / 'scope-decisions.json'
    write_json(decisions, state)
    command = [sys.executable, str(ROOT / 'scripts/review_candidates.py'),
               'validate', '--package', str(case['output']), '--decisions', str(decisions)]
    pending = subprocess.run(command, capture_output=True, text=True, timeout=30)
    assert pending.returncode == 1, pending.stdout + pending.stderr
    assert json.loads(pending.stdout)['valid'] and not json.loads(pending.stdout)['complete']
    state['exported_at'] = '2026-11-30T03:00:00Z'
    state['decisions'][0].update(status='accepted', reviewer='SYNTHETIC review only',
        reviewed_at='2026-11-30T01:00:00Z', note='SYNTHETIC test record; no real review')
    state['usage_basis'][0].update(basis='SYNTHETIC basis', scope='Synthetic tests only',
        reference='synthetic-reference', reviewer='SYNTHETIC usage reviewer',
        reviewed_at='2026-11-30T01:00:00Z')
    write_json(decisions, state)
    validated = subprocess.run(command, capture_output=True, text=True, timeout=30)
    assert validated.returncode == 0, validated.stdout + validated.stderr
    assert json.loads(validated.stdout)['complete']
    from test_reviewed_package import assets
    permissions = case['tmp'] / 'scope-permissions.json'
    write_json(permissions, dict(schema_version='reviewed-package-permissions-1',
        source=state['source'], decisions_sha256=sha(decisions.read_bytes()),
        source_assets_sha256=assets(case['output'], package),
        reports=[dict(report_id='r1', redistribution_allowed=False,
            reviewer='SYNTHETIC permissions reviewer', reviewed_at='2026-11-30T02:00:00Z',
            reference='SYNTHETIC explicit denial')]))
    reviewed = case['tmp'] / 'synthetic-reviewed-from-scope'
    prepared = subprocess.run([sys.executable, str(ROOT / 'scripts/prepare_reviewed_package.py'),
        '--package', str(case['output']), '--decisions', str(decisions),
        '--permissions', str(permissions), '--output', str(reviewed),
        '--snapshot-id', 'synthetic-reviewed-from-scope'], capture_output=True, text=True, timeout=30)
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    assert json.loads(prepared.stdout)['counts']['assertions'] == 1
    assert tree_bytes(case['output']) == scope_before
    runtime = case['tmp'] / 'isolated-synthetic-runtime'
    imported = import_package(reviewed, runtime)
    assert imported['snapshot_id'] == 'synthetic-reviewed-from-scope'
    from fintrace.graph import GraphService
    for _ in range(2):
        graph = GraphService(runtime)
        try:
            records = graph.assertions('synthetic-reviewed-from-scope', ['a1', 'a2', 'a3'])
            assert [a['id'] for a in records] == ['a1']
            assert records[0]['reviewer'] == 'SYNTHETIC review only'
        finally:
            graph.close()


def test_output_cannot_alias_source_through_filesystem_case_rules(case):
    alias = case['root'].with_name(case['root'].name.upper())
    if not alias.exists() or not alias.samefile(case['root']):
        pytest.skip('filesystem is case-sensitive')
    case['output'] = alias / 'scope'
    before = tree_bytes(case['root'])
    result = cli(case)
    assert result.returncode == 2, result.stdout + result.stderr
    assert tree_bytes(case['root']) == before
    assert_clean(case)


def test_source_symlink_swap_during_staging_is_refused(case, monkeypatch):
    tool = load_tool(monkeypatch)
    validate = tool.validate_candidate
    target = case['root'] / 'sources/report 2.txt'
    def validate_then_swap(root):
        package = validate(root)
        if Path(root).name.startswith('.scope-staging-'):
            duplicate = case['root'] / 'same-bytes.txt'
            target.rename(duplicate)
            target.symlink_to(duplicate)
        return package
    monkeypatch.setattr(tool, 'validate_candidate', validate_then_swap)
    with pytest.raises(ValueError, match='符号链接'):
        tool.prepare_scope(case['root'], ['a1'], case['output'], 'synthetic-scope')
    assert_clean(case)
