from fintrace.runs import RunStore


def test_cancelled_run_cannot_be_overwritten_by_late_completion(tmp_path):
    store = RunStore(tmp_path / 'runs.sqlite3')
    run = store.create(question='问题', snapshot_id='s1', mode='fixture', generation_id='g1')
    assert store.transition(run['run_id'], 'running', expected_revision=0)
    running = store.get(run['run_id'])
    store.cancel(run['run_id'])
    assert not store.transition(run['run_id'], 'completed', expected_revision=running['revision'], result={'answer':'late'})
    final = store.get(run['run_id'])
    assert final['status'] == 'cancelled'
    assert final['result'] is None
    store.close()


def test_restart_interrupts_pending_but_preserves_completed(tmp_path):
    path = tmp_path / 'runs.sqlite3'
    store = RunStore(path)
    pending = store.create(question='pending', snapshot_id='s', mode='fixture', generation_id='g')
    done = store.create(question='done', snapshot_id='s', mode='fixture', generation_id='g')
    store.transition(done['run_id'], 'running', expected_revision=0)
    store.transition(done['run_id'], 'completed', expected_revision=1, result={'answer':'saved'})
    store.close()
    store = RunStore(path)
    assert store.interrupt_pending() == 1
    assert store.get(pending['run_id'])['status'] == 'interrupted'
    assert store.get(done['run_id'])['result']['answer'] == 'saved'
    store.close()


def test_completed_results_survive_duplicate_cancel(tmp_path):
    store = RunStore(tmp_path / 'runs.sqlite3')
    run = store.create(question='q', snapshot_id='s', mode='fixture', generation_id='g')
    assert store.transition(run['run_id'], 'running', expected_revision=0)
    assert store.transition(run['run_id'], 'completed', expected_revision=1, result={'answer':'done'})
    assert store.cancel(run['run_id'])['status'] == 'completed'
    assert store.cancel(run['run_id'])['result']['answer'] == 'done'
    store.close()


def test_retrieved_partial_result_survives_model_failure(tmp_path):
    store = RunStore(tmp_path / 'runs.sqlite3')
    run = store.create(question='q', snapshot_id='s', mode='live', generation_id='g')
    store.transition(run['run_id'], 'running', expected_revision=0)
    store.save_partial(run['run_id'], {'assertions':[{'id':'a1'}], 'evidence':[{'id':'e1'}]})
    store.transition(run['run_id'], 'failed', expected_revision=1, error={'code':'model_timeout'})
    assert store.get(run['run_id'])['partial_result']['assertions'][0]['id'] == 'a1'
    assert store.get(run['run_id'])['result'] is None
    store.close()
