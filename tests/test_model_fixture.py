"""Remote-model orchestration with fictional data, never live acceptance."""
from pathlib import Path
import time

from fastapi.testclient import TestClient
from fintrace.api import create_app
from fintrace.config import Settings
from fintrace.ingestion import import_package
from fintrace.model import Plan, Draft

ROOT = Path(__file__).resolve().parents[1]


def wait_run(client, rid):
    for _ in range(200):
        run = client.get('/api/investigations/' + rid).json()
        if run['status'] not in {'queued', 'running'}:
            return run
        time.sleep(0.01)
    raise AssertionError('run did not terminate')


def test_model_fixture_calls_model_and_real_graph_without_claiming_live(tmp_path):
    import_package(ROOT / 'fixtures/demo', tmp_path)
    app = create_app(Settings(tmp_path, base_url='https://example.invalid/v1', model='test-model', api_key='test-only'))

    class ContractModel:
        calls = []
        async def plan(self, question):
            self.calls.append('plan')
            return Plan(intent='relation_paths', entities=['虚构乙', '虚构星品牌'], reason='private-model-reason')
        async def draft(self, question, facts, **kwargs):
            self.calls.append('draft')
            assert {a['id'] for a in facts['assertions']} == {'a2', 'a3'}
            return Draft(claims=[{'text': '虚构资料披露的关系。', 'assertion_ids': ['a2', 'a3'], 'evidence_ids': ['ev2', 'ev3']}])

    model = ContractModel()
    with TestClient(app) as client:
        app.state.service.model = model
        response = client.post('/api/investigations', json={
            'question': '虚构乙到虚构星品牌有哪些关系路径？', 'snapshot_id': 'fixture-2025', 'mode': 'fixture_model'})
        assert response.status_code == 202, response.text
        rid = response.json()['run_id']
        run = wait_run(client, rid)
        assert run['status'] == 'completed', run
        result = run['result']
        assert model.calls == ['plan', 'draft']
        finished = [e for e in run['events'] if e['tool'] == 'model_call_finished']
        assert [(e['stage'], e['attempt'], e['outcome']) for e in finished] == [
            ('intent', 1, 'completed'), ('compose_answer', 1, 'completed')]
        assert all(type(e['duration_ms']) is int and e['duration_ms'] >= 0 for e in finished)
        assert all(set(e) == {'time', 'tool', 'stage', 'attempt', 'outcome', 'duration_ms'} for e in finished)
        plans = [event for event in run['events'] if event['tool'] == 'query_plan']
        assert len(plans) == 1
        assert {key: plans[0][key] for key in ('intent', 'entities', 'predicates', 'direction')} == {
            'intent': 'relation_paths', 'entities': ['虚构乙', '虚构星品牌'], 'predicates': [], 'direction': 'out'}
        assert plans[0]['max_depth'] == 3
        assert set(plans[0]) == {'time', 'tool', 'intent', 'entities', 'predicates', 'direction', 'max_depth'}
        assert result['mode'] == 'fixture_model'
        assert result['dataset_kind'] == 'fixture'
        assert result['model_execution'] == 'remote'
        assert result['model'] == 'test-model'
        assert result['usage']['model_calls'] == 2
        assert result['paths'][0]['entity_ids'] == ['B', 'C', 'D']
        assert any('虚构' in warning for warning in result['warnings'])
        assert client.get(f'/api/investigations/{rid}/export?format=json').json() == result
        md = client.get(f'/api/investigations/{rid}/export?format=md').text
        assert 'fixture_model' in md and 'test-model' in md and '虚构' in md


def test_model_fixture_missing_key_fails_without_fallback(tmp_path):
    import_package(ROOT / 'fixtures/demo', tmp_path)
    with TestClient(create_app(Settings(tmp_path))) as client:
        response = client.post('/api/investigations', json={
            'question': '虚构乙持有哪些公司？', 'snapshot_id': 'fixture-2025', 'mode': 'fixture_model'})
        assert response.status_code == 409
        assert response.json()['error']['code'] == 'model_not_configured'


def test_model_fixture_error_is_not_replaced_by_deterministic_answer(tmp_path):
    from fintrace.model import ModelError
    import_package(ROOT / 'fixtures/demo', tmp_path)
    app = create_app(Settings(tmp_path, base_url='https://example.invalid/v1', model='test-model', api_key='test-only'))
    class BrokenModel:
        async def plan(self, question):
            return Plan(intent='relation_paths', entities=['虚构乙', '虚构星品牌'])
        async def draft(self, question, facts, **kwargs):
            raise ModelError('invalid_model_response', '模型响应格式错误')
    with TestClient(app) as client:
        app.state.service.model = BrokenModel()
        response = client.post('/api/investigations', json={
            'question': '虚构乙到虚构星品牌有哪些关系路径？', 'snapshot_id': 'fixture-2025', 'mode': 'fixture_model'})
        run = wait_run(client, response.json()['run_id'])
        assert run['status'] == 'failed'
        assert run['result'] is None
        assert run['error']['code'] == 'invalid_model_response'
        assert run['partial_result']['paths'][0]['entity_ids'] == ['B', 'C', 'D']
        assert client.get(f"/api/investigations/{run['run_id']}/export").status_code == 409


def test_incoming_claim_preserves_disclosed_direction(tmp_path):
    import_package(ROOT / 'fixtures/demo', tmp_path)
    app = create_app(Settings(tmp_path, base_url='https://example.invalid/v1', model='test-model', api_key='test-only'))
    class IncomingModel:
        async def plan(self, question):
            return Plan(intent='verify_claim', entities=['虚构丙', '虚构乙'], predicates=['DIRECT_EQUITY'], direction='in')
        async def draft(self, question, facts, **kwargs):
            return Draft(claims=[{'text': '虚构乙持有虚构丙75%。', 'assertion_ids': ['a2'], 'evidence_ids': ['ev2']}])
    with TestClient(app) as client:
        app.state.service.model = IncomingModel()
        response = client.post('/api/investigations', json={
            'question': '虚构丙由虚构乙直接持有吗？', 'snapshot_id': 'fixture-2025', 'mode': 'fixture_model'})
        run = wait_run(client, response.json()['run_id'])
        assert run['status'] == 'completed'
        assert run['result']['outcome'] == 'supported'
        assert run['result']['paths'] == [{'entity_ids': ['B', 'C'], 'assertion_ids': ['a2']}]
