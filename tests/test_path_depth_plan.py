"""Explicit query depth must constrain real Relate traversal."""
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from fintrace.api import create_app
from fintrace.config import Settings
from fintrace.ingestion import import_package
from fintrace.model import Plan
from test_model_fixture import wait_run

ROOT = Path(__file__).resolve().parents[1]


def test_model_two_hop_limit_excludes_existing_three_hop_path(tmp_path):
    import_package(ROOT / 'fixtures/demo', tmp_path)
    app = create_app(Settings(tmp_path, base_url='https://example.invalid/v1', model='contract-test', api_key='test-only'))
    class DepthModel:
        async def plan(self, question):
            return Plan(intent='relation_paths', entities=['虚构甲', '虚构星品牌'], max_depth=2)
        async def draft(self, *args, **kwargs):
            raise AssertionError('Three-hop evidence must not reach answer composition')
    with TestClient(app) as client:
        app.state.service.model = DepthModel()
        response = client.post('/api/investigations', json={
            'question': '虚构甲到虚构星品牌最多两段有哪些关系路径？',
            'snapshot_id': 'fixture-2025', 'mode': 'fixture_model'})
        run = wait_run(client, response.json()['run_id'])
        assert run['status'] == 'completed', run
        assert run['result']['outcome'] == 'insufficient_evidence'
        assert run['result']['paths'] == []
        assert run['result']['assertions'] == []
        assert next(e for e in run['events'] if e['tool'] == 'query_plan')['max_depth'] == 2


@pytest.mark.parametrize('limit,expected', [
    ('最多两段', 'insufficient_evidence'), ('不超过2段', 'insufficient_evidence'),
    ('最多三段', 'conflicting_evidence'), ('最多四段', 'unsupported'), ('恰好2段', 'unsupported')])
def test_fixture_depth_uses_same_query_boundary(tmp_path, limit, expected):
    import_package(ROOT / 'fixtures/demo', tmp_path)
    with TestClient(create_app(Settings(tmp_path))) as client:
        response = client.post('/api/investigations', json={
            'question': f'虚构甲到虚构星品牌{limit}有哪些关系路径？',
            'snapshot_id': 'fixture-2025', 'mode': 'fixture'})
        run = wait_run(client, response.json()['run_id'])
        assert run['status'] == 'completed'
        assert run['result']['outcome'] == expected


@pytest.mark.parametrize('depth', [0, 4, True, '2', 1.5])
def test_plan_rejects_invalid_depth(depth):
    with pytest.raises(ValueError):
        Plan(intent='relation_paths', entities=['A', 'D'], max_depth=depth)
