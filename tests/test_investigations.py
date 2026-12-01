import asyncio
from pathlib import Path
import pytest
from fintrace.ingestion import import_package
from fintrace.graph import GraphService
from fintrace.runs import RunStore
from fintrace.config import Settings
from fintrace.service import InvestigationService

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('question,outcome',[
    ('虚构乙到虚构星品牌有哪些关系路径？','supported'),
    ('虚构甲到虚构星品牌有哪些路径？','conflicting_evidence'),
    ('同名主体持有哪些公司？','needs_clarification'),
    ('虚构甲是否与虚构孤立公司存在关系？','insufficient_evidence'),
    ('预测虚构甲的股价','unsupported'),
    ('虚构甲到虚构星品牌有哪些控制路径？','insufficient_evidence'),
])
async def test_fixture_investigation_uses_real_graph(tmp_path, question, outcome):
    imported = import_package(ROOT / 'fixtures/demo', tmp_path)
    graph, store = GraphService(tmp_path), RunStore(tmp_path / 'runs.sqlite3')
    try:
        service = InvestigationService(Settings(tmp_path), graph, store)
        run = store.create(question=question, snapshot_id='fixture-2025', mode='fixture', generation_id=imported['generation_id'])
        await service.execute(run['run_id'], [])
        final = store.get(run['run_id'])
        assert final['status'] == 'completed', final
        assert final['result']['outcome'] == outcome
        if outcome == 'supported':
            result = final['result']
            assert result['paths'][0]['entity_ids'] == ['B','C','D']
            assert {a['id'] for a in result['assertions']} == {'a2','a3'}
            assert {e['id'] for e in result['evidence']} == {'ev2','ev3'}
            assert result['usage']['model_calls'] == 0
    finally:
        graph.close()
        store.close()


async def test_path_filter_is_applied_before_irrelevant_paths_fill_budget(tmp_path):
    from test_ingestion import copy_package, rewrite_rows
    package = copy_package(tmp_path)
    def expand(rows):
        template = dict(rows[0])
        rows.clear()
        rows.extend(dict(template, id=f'irrelevant-{i:03d}') for i in range(25))
        rows.append(dict(template, id='wanted', predicate='BRAND_OWNER', equity_pct_decimal=None, conflict_group_id=None))
    rewrite_rows(package, 'assertions', expand)
    runtime = tmp_path / 'runtime'
    imported = import_package(package, runtime)
    graph, store = GraphService(runtime), RunStore(runtime / 'runs.sqlite3')
    try:
        run = store.create(question='虚构甲到虚构乙有哪些品牌归属路径？', snapshot_id='fixture-2025', mode='fixture', generation_id=imported['generation_id'])
        await InvestigationService(Settings(runtime), graph, store).execute(run['run_id'], [])
        result = store.get(run['run_id'])['result']
        assert result['outcome'] == 'supported'
        assert result['paths'] == [{'entity_ids':['A','B'],'assertion_ids':['wanted']}]
        assert result['truncated'] is False
    finally:
        graph.close()
        store.close()


async def test_direct_scan_budget_survives_filtering_invalid_evidence(tmp_path):
    import relate
    from test_ingestion import copy_package, rewrite_rows
    package = copy_package(tmp_path)
    def expand(rows):
        template = dict(rows[0])
        rows.clear()
        rows.extend(dict(template, id=f'unsupported-{i:04d}', conflict_group_id=None) for i in range(1001))
    rewrite_rows(package, 'assertions', expand)
    runtime = tmp_path / 'runtime'
    imported = import_package(package, runtime)
    with relate.connect(str(runtime / 'generations' / imported['generation_id'] / 'graph.rl')) as conn:
        conn.execute('MATCH (e:Evidence {id:$id}) DETACH DELETE e', {'id':'ev1'})
    graph, store = GraphService(runtime), RunStore(runtime / 'runs.sqlite3')
    try:
        run = store.create(question='虚构甲持有哪些公司？', snapshot_id='fixture-2025', mode='fixture', generation_id=imported['generation_id'])
        await InvestigationService(Settings(runtime), graph, store).execute(run['run_id'], [])
        result = store.get(run['run_id'])['result']
        assert result['outcome'] == 'insufficient_evidence'
        assert result['truncated'] is True
        assert any('missing_evidence:' in warning for warning in result['warnings'])
    finally:
        graph.close()
        store.close()
