import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'fixtures/demo'


def test_fixture_package_validates_with_real_source_checksums():
    assert importlib.util.find_spec('fintrace.ingestion') is not None, 'validated ingestion module required'
    from fintrace.ingestion import validate_package
    package = validate_package(FIXTURE)
    assert package['manifest']['dataset_kind'] == 'fixture'
    assert package['counts']['entities'] >= 6
    assert package['counts']['assertions'] >= 5
    assert all(a['review_status'] == 'fixture_verified' for a in package['assertions'])


def copy_package(tmp_path):
    import shutil
    target = tmp_path / 'input'
    shutil.copytree(FIXTURE, target)
    return target


def rewrite_rows(root, name, change):
    path = root / f'{name}.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    change(rows)
    content = ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows)
    path.write_text(content, encoding='utf-8')
    manifest_path = root / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['files'][path.name] = hashlib.sha256(content.encode()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')


def test_candidates_are_preserved_but_not_answerable(tmp_path):
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    root = copy_package(tmp_path)
    rewrite_rows(root, 'assertions', lambda rows: rows[1].update(review_status='candidate'))
    runtime = tmp_path / 'runtime'
    imported = import_package(root, runtime)
    assert imported['counts']['assertions'] == 5
    graph = GraphService(runtime)
    try:
        assert graph.snapshots()[0]['assertion_count'] == 4
        assert graph.snapshots()[0]['total_assertion_count'] == 5
        assert graph.assertions('fixture-2025', ['a2']) == []
        assert graph.paths('fixture-2025', 'A', 'D')['paths'] == []
    finally:
        graph.close()


@pytest.mark.parametrize(('name', 'change'), [
    ('assertions', lambda rows: rows[0].update(evidence_ids=[])),
    ('assertions', lambda rows: rows[0].update(evidence_ids=['absent'])),
    ('assertions', lambda rows: rows[0].update(subject_id='absent')),
    ('assertions', lambda rows: rows[0].update(equity_pct_decimal='NaN')),
    ('assertions', lambda rows: rows[0].update(equity_pct_decimal='101')),
    ('assertions', lambda rows: rows[0].update(equity_pct_decimal=60)),
    ('assertions', lambda rows: rows[0].update(review_status='human_reviewed')),
    ('assertions', lambda rows: rows[0].update(predicate='OWNS')),
    ('entities', lambda rows: rows[0].update(snapshot_id='another')),
    ('entities', lambda rows: rows.append(dict(rows[0], canonical_name='collision'))),
    ('entities', lambda rows: rows[0].update(aliases_json='{}')),
    ('entities', lambda rows: rows[0].update(unrecognized=True)),
    ('reports', lambda rows: rows[0].update(reporting_period='2024')),
    ('reports', lambda rows: rows[0].update(local_path='../escape.txt')),
    ('evidence', lambda rows: rows[0].update(quote='fabricated quote')),
    ('evidence', lambda rows: rows[0].update(pdf_page_index=0)),
    ('evidence', lambda rows: rows[0].update(report_id='absent')),
])
def test_invalid_packages_preserve_active_generation(tmp_path, name, change):
    from fintrace.ingestion import import_package, validate_package
    runtime = tmp_path / 'runtime'
    import_package(FIXTURE, runtime)
    before = (runtime / 'active.json').read_bytes()
    root = copy_package(tmp_path)
    rewrite_rows(root, name, change)
    with pytest.raises(ValueError):
        validate_package(root)
    with pytest.raises(ValueError):
        import_package(root, runtime)
    assert (runtime / 'active.json').read_bytes() == before


def test_checksums_and_mode_are_enforced(tmp_path):
    from fintrace.ingestion import validate_package
    root = copy_package(tmp_path)
    file = root / 'entities.jsonl'
    original = file.read_bytes()
    file.write_bytes(original + b'\n')
    with pytest.raises(ValueError, match='checksum'):
        validate_package(root)
    file.write_bytes(original)
    manifest = json.loads((root / 'manifest.json').read_text())
    manifest['dataset_kind'] = 'live'
    (root / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='fixture status'):
        validate_package(root)


def test_service_excludes_import_and_second_reader(tmp_path):
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    import_package(FIXTURE, tmp_path)
    graph = GraphService(tmp_path)
    try:
        with pytest.raises(RuntimeError, match='busy'):
            import_package(FIXTURE, tmp_path)
        with pytest.raises(RuntimeError, match='busy'):
            GraphService(tmp_path)
    finally:
        graph.close()
    assert import_package(FIXTURE, tmp_path)['unchanged']


def test_idempotent_import_checks_existing_graph_integrity(tmp_path):
    import relate
    from fintrace.ingestion import import_package
    imported = import_package(FIXTURE, tmp_path)
    store = tmp_path / 'generations' / imported['generation_id'] / 'graph.rl'
    conn = relate.connect(str(store))
    conn.execute('MATCH (a:Assertion {id:$id}) DETACH DELETE a', {'id': 'a2'})
    conn.close()
    with pytest.raises(RuntimeError, match='integrity'):
        import_package(FIXTURE, tmp_path)


def test_reactivating_old_generation_verifies_integrity(tmp_path):
    import relate
    from fintrace.ingestion import import_package
    runtime = tmp_path / 'runtime'
    original = import_package(FIXTURE, runtime)
    root = copy_package(tmp_path)
    rewrite_rows(root, 'assertions', lambda rows: rows[0].update(qualifier_text='a new fixture generation'))
    import_package(root, runtime)
    active_before = (runtime / 'active.json').read_bytes()
    conn = relate.connect(str(runtime / 'generations' / original['generation_id'] / 'graph.rl'))
    conn.execute('MATCH (a:Assertion {id:$id}) DETACH DELETE a', {'id': 'a2'})
    conn.close()
    with pytest.raises(RuntimeError, match='integrity'):
        import_package(FIXTURE, runtime)
    assert (runtime / 'active.json').read_bytes() == active_before


def test_report_distribution_is_explicit_and_checksum_checked(tmp_path):
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    root = copy_package(tmp_path)
    source = root / 'sources/report.pdf'
    source.write_bytes(b'%PDF-1.4\n% fictional test transport payload\n%%EOF\n')
    rewrite_rows(root, 'reports', lambda rows: rows[0].update(local_path='sources/report.pdf', sha256=hashlib.sha256(source.read_bytes()).hexdigest(), redistribution_allowed=True))
    runtime = tmp_path / 'runtime'
    import_package(root, runtime)
    graph = GraphService(runtime)
    try:
        served = graph.report_file('fixture-2025', 'r1')
        assert served.read_bytes() == source.read_bytes()
        served.write_bytes(b'%PDF-1.4\nchanged')
        with pytest.raises(ValueError, match='integrity'):
            graph.report_file('fixture-2025', 'r1')
    finally:
        graph.close()
