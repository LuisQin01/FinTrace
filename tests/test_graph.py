import json
import importlib.util

import pytest
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_m0_real_relate_probe(tmp_path):
    script = ROOT / 'scripts/m0_relate.py'
    assert script.exists(), 'M0 executable probe is required'
    result = subprocess.run([sys.executable, str(script), '--store', str(tmp_path / 'm0.rl')], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data['version'] == '1.4.0'
    assert data['counts_before'] == data['counts_after'] == {'Entity': 2, 'Assertion': 1, 'Evidence': 1, 'Report': 1}
    assert data['reopened_rows'] == data['initial_rows']
    assert data['read_only_rejected']
    assert data['timeout_raised']
    assert data['recovered_after_timeout']


def test_import_persisted_snapshot_and_reopen(tmp_path):
    from fintrace import ingestion
    assert hasattr(ingestion, 'import_package'), 'generation importer required'
    assert importlib.util.find_spec('fintrace.graph') is not None
    from fintrace.graph import GraphService
    result = ingestion.import_package(ROOT / 'fixtures/demo', tmp_path)
    assert result['counts']['entities'] == 6
    first = GraphService(tmp_path)
    snapshots = first.snapshots()
    assert snapshots[0]['snapshot_id'] == 'fixture-2025'
    assert snapshots[0]['assertion_count'] == 5
    assert first.stats()['relate_version'] == '1.4.0'
    first.close()
    second = GraphService(tmp_path)
    assert second.snapshots() == snapshots
    second.close()
    again = ingestion.import_package(ROOT / 'fixtures/demo', tmp_path)
    assert again['generation_id'] == result['generation_id']
    assert again['unchanged'] is True


@pytest.fixture
def graph(tmp_path):
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    import_package(ROOT / 'fixtures/demo', tmp_path)
    service = GraphService(tmp_path)
    yield service
    service.close()


def test_entity_ambiguity_direction_and_evidence(graph):
    assert hasattr(graph, 'entities'), 'entity search required'
    sid = 'fixture-2025'
    assert [e['id'] for e in graph.entities(sid, '同名主体')] == ['A', 'E']
    assert len(graph.entities(sid, '')) == 6
    assert graph.entities('another-snapshot', '') == []
    assert graph.entities(sid, "' RETURN * //") == []
    assert [a['id'] for a in graph.neighbors(sid, 'B')] == ['a2']
    assert [a['id'] for a in graph.neighbors(sid, 'B', direction='in')] == ['a1', 'a4']
    assert graph.neighbors(sid, 'A', predicates=['DISCLOSED_CONTROL']) == []
    assert graph.assertions('another-snapshot', ['a1']) == []
    assert graph.assertions(sid, ['a1'])[0]['evidence_ids'] == ['ev1']
    evidence = graph.evidence(sid, 'ev1')
    assert evidence['report']['id'] == 'r1'
    assert evidence['quote'] == '虚构甲持有虚构乙60%。'
    assert graph.evidence('another-snapshot', 'ev1') is None
    assert graph.report(sid, 'r1')['reporting_period'] == '2025'
    assert graph.report_file(sid, 'r1') is None  # Fixture is text, not PDF.


def test_three_hop_paths_are_directed_bounded_and_evidenced(graph):
    assert hasattr(graph, 'paths'), 'bounded path queries required'
    sid = 'fixture-2025'
    result = graph.paths(sid, 'A', 'D')
    assert result['paths'] == [
        {'entity_ids': ['A', 'B', 'C', 'D'], 'assertion_ids': ['a1', 'a2', 'a3']},
        {'entity_ids': ['A', 'B', 'C', 'D'], 'assertion_ids': ['a4', 'a2', 'a3']},
    ]
    assert {a['id'] for a in result['assertions']} == {'a1', 'a2', 'a3', 'a4'}
    assert {e['id'] for e in result['evidence']} == {'ev1', 'ev2', 'ev3', 'ev4'}
    assert result['conflicts']
    assert not result['truncated']
    assert graph.paths(sid, 'A', 'D', max_depth=2)['paths'] == []
    assert graph.paths(sid, 'D', 'A')['paths'] == []
    assert graph.paths(sid, 'A', 'F')['paths'] == []
    assert graph.paths(sid, 'A', 'A')['paths'] == []
    assert graph.paths('other-snapshot', 'A', 'D')['paths'] == []
    assert not graph.paths(sid, 'B', 'D')['conflicts']
    for invalid in (0, 4, True, '3'):
        with pytest.raises(ValueError):
            graph.paths(sid, 'A', 'D', max_depth=invalid)


@pytest.mark.parametrize('delete_query', [
    'MATCH (a:Assertion {id:$id}) DETACH DELETE a',
    'MATCH (a:Assertion {id:$id})-[r:OBJECT]->() DELETE r',
])
def test_real_database_deletion_removes_path(tmp_path, delete_query):
    import relate
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    result = import_package(ROOT / 'fixtures/demo', tmp_path)
    graph = GraphService(tmp_path)
    assert graph.paths('fixture-2025', 'A', 'D')['paths']
    graph.close()
    store = tmp_path / 'generations' / result['generation_id'] / 'graph.rl'
    conn = relate.connect(str(store))
    conn.execute(delete_query, {'id': 'a2'})
    conn.close()
    graph = GraphService(tmp_path)
    try:
        assert graph.paths('fixture-2025', 'A', 'D')['paths'] == []
    finally:
        graph.close()


def test_connection_serializes_concurrent_requests(graph):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as requests:
        results = list(requests.map(lambda _: graph.paths('fixture-2025', 'A', 'D'), range(24)))
    assert all(result == results[0] for result in results)
    assert results[0]['paths']


def test_empty_runtime_and_close_are_safe(tmp_path):
    from fintrace.graph import GraphService
    graph = GraphService(tmp_path)
    assert graph.snapshots() == []
    assert graph.entities('no-snapshot', '') == []
    assert graph.stats()['status'] == 'empty'
    assert graph.paths('no-snapshot', 'A', 'D')['paths'] == []
    graph.close()
    graph.close()
    with pytest.raises(RuntimeError, match='closed'):
        graph.snapshots()


@pytest.mark.parametrize('budget', ['paths', 'scans'])
def test_path_budgets_are_reported_using_real_graph(tmp_path, budget):
    from test_ingestion import copy_package, rewrite_rows
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    root = copy_package(tmp_path)
    count = 25 if budget == 'paths' else 1005
    def expand(rows):
        template = dict(rows[0])
        rows.clear()
        rows.extend(dict(template, id=f'budget-{index:04d}', qualifier_text=f'fictional test alternative {index}', object_id='B' if budget == 'paths' else 'A') for index in range(count))
    rewrite_rows(root, 'assertions', expand)
    runtime = tmp_path / 'runtime'
    import_package(root, runtime)
    graph = GraphService(runtime)
    try:
        result = graph.paths('fixture-2025', 'A', 'B')
        assert result['truncated'] is True
        assert len(result['paths']) == (20 if budget == 'paths' else 0)
        assert result['scanned_assertions'] <= 1000
        if budget == 'scans':
            direct = graph.neighbors('fixture-2025', 'A', limit=1000)
            assert len(direct) == 1000
            assert direct.truncated is True
            assert direct.scanned_assertions == 1000
    finally:
        graph.close()


def test_missing_evidence_is_not_a_supported_path(tmp_path):
    import relate
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    result = import_package(ROOT / 'fixtures/demo', tmp_path)
    conn = relate.connect(str(tmp_path / 'generations' / result['generation_id'] / 'graph.rl'))
    conn.execute('MATCH (e:Evidence {id:$id}) DETACH DELETE e', {'id': 'ev2'})
    conn.close()
    graph = GraphService(tmp_path)
    try:
        result = graph.paths('fixture-2025', 'A', 'D')
        assert result['paths'] == []
        assert 'missing_evidence:a2' in result['warnings']
    finally:
        graph.close()


def test_predicates_filter_before_path_budget_and_conflicts(tmp_path):
    from test_ingestion import copy_package, rewrite_rows
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    root = copy_package(tmp_path)
    def expand(rows):
        template = dict(rows[0])
        rows.clear()
        rows.extend(dict(template, id=f'irrelevant-{index:03d}') for index in range(25))
        rows.append(dict(template, id='wanted', predicate='BRAND_OWNER', equity_pct_decimal=None, conflict_group_id=None))
    rewrite_rows(root, 'assertions', expand)
    runtime = tmp_path / 'runtime'
    import_package(root, runtime)
    graph = GraphService(runtime)
    try:
        assert 'predicates' in __import__('inspect').signature(graph.paths).parameters, 'path predicates must be applied during traversal'
        result = graph.paths('fixture-2025', 'A', 'B', predicates=['BRAND_OWNER'])
        assert result['paths'] == [{'entity_ids': ['A', 'B'], 'assertion_ids': ['wanted']}]
        assert not result['conflicts']
        assert not result['truncated']
        assert result['scanned_assertions'] == 1
        assert graph.paths('fixture-2025', 'A', 'B', predicates=[])['paths'] == []
        with pytest.raises(ValueError):
            graph.paths('fixture-2025', 'A', 'B', predicates=['OWNS'])
    finally:
        graph.close()


@pytest.mark.parametrize('broken_edge', ['SUPPORTED_BY', 'IN_REPORT'])
def test_direct_query_requires_physical_evidence_and_report_links(tmp_path, broken_edge):
    import relate
    from fintrace.ingestion import import_package
    from fintrace.graph import GraphService
    result = import_package(ROOT / 'fixtures/demo', tmp_path)
    conn = relate.connect(str(tmp_path / 'generations' / result['generation_id'] / 'graph.rl'))
    query = ('MATCH (a:Assertion {id:$id})-[r:SUPPORTED_BY]->() DELETE r' if broken_edge == 'SUPPORTED_BY' else 'MATCH (e:Evidence {id:$id})-[r:IN_REPORT]->() DELETE r')
    conn.execute(query, {'id': 'a1' if broken_edge == 'SUPPORTED_BY' else 'ev1'})
    conn.close()
    graph = GraphService(tmp_path)
    try:
        rows = graph.neighbors('fixture-2025', 'A', limit=1)
        assert [r['id'] for r in rows] == ['a4']
        assert rows.warnings == ['missing_evidence:a1']
        assert rows.scanned_assertions == 2
        assert not rows.truncated
        assert graph.assertions('fixture-2025', ['a1']) == []
    finally:
        graph.close()
