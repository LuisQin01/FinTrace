import asyncio
import pytest
from fintrace.config import Settings
from fintrace.model import Plan
from fintrace.runs import RunStore
from fintrace.service import InvestigationService, Budget, ServiceError


def test_budget_counts_retries_and_refuses_overrun():
    budget = Budget(model_limit=2, tool_limit=1)
    budget.model()
    budget.model()
    with pytest.raises(ServiceError, match='预算'):
        budget.model()
    budget.tool()
    with pytest.raises(ServiceError, match='预算'):
        budget.tool()


async def test_cancel_during_remote_request_discards_late_plan(tmp_path):
    started, release = asyncio.Event(), asyncio.Event()
    class SlowModel:
        async def plan(self, question):
            started.set()
            await release.wait()
            return Plan(intent='direct_relations', entities=['A'])
    class MustNotQuery:
        def entities(self, *args, **kwargs):
            pytest.fail('cancelled run queried graph')
    store = RunStore(tmp_path / 'runs.sqlite3')
    service = InvestigationService(Settings(tmp_path), MustNotQuery(), store, model=SlowModel())
    run = store.create(question='A', snapshot_id='s', mode='live', generation_id='g')
    task = asyncio.create_task(service.execute(run['run_id'], []))
    await asyncio.wait_for(started.wait(), 1)
    store.cancel(run['run_id'])
    release.set()
    await task
    assert store.get(run['run_id'])['status'] == 'cancelled'
    assert store.get(run['run_id'])['result'] is None
    assert not any(e['tool'] == 'model_call_finished' for e in store.get(run['run_id'])['events'])
    store.close()


async def test_retryable_model_timeout_retries_once_without_fixture_fallback(tmp_path):
    from fintrace.model import ModelError
    class TimeoutModel:
        calls = 0
        async def plan(self, question):
            self.calls += 1
            raise ModelError('model_timeout', '模型超时', True)
    model = TimeoutModel()
    store = RunStore(tmp_path / 'runs.sqlite3')
    run = store.create(question='q', snapshot_id='s', mode='live', generation_id='g')
    await InvestigationService(Settings(tmp_path), object(), store, model=model).execute(run['run_id'], [])
    final = store.get(run['run_id'])
    assert model.calls == 2
    assert final['status'] == 'failed'
    assert final['error']['code'] == 'model_timeout'
    assert final['result'] is None
    assert [e['tool'] for e in final['events']] == [
        'intent', 'model_call_finished', 'model_retry', 'intent', 'model_call_finished']
    store.close()


async def test_global_deadline_terminates_inflight_model_wait(tmp_path):
    class HangingModel:
        async def plan(self, question):
            await asyncio.Event().wait()
    store = RunStore(tmp_path / 'runs.sqlite3')
    run = store.create(question='q', snapshot_id='s', mode='live', generation_id='g')
    await InvestigationService(Settings(tmp_path, timeout_seconds=0.01), object(), store, model=HangingModel()).execute(run['run_id'], [])
    final = store.get(run['run_id'])
    assert final['status'] == 'failed'
    assert final['error']['code'] == 'investigation_timeout'
    assert final['result'] is None
    finished = [e for e in final['events'] if e['tool'] == 'model_call_finished']
    assert len(finished) == 1 and finished[0]['outcome'] == 'interrupted'
    assert finished[0]['stage'] == 'intent' and finished[0]['attempt'] == 1
    assert type(finished[0]['duration_ms']) is int and finished[0]['duration_ms'] >= 0
    store.close()
