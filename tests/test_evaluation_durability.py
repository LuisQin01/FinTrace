"""Production evaluate + isolated Relate/SQLite; model calls below are simulated."""
import asyncio
import json
from pathlib import Path

import pytest

from fintrace.cli import evaluate
from fintrace.config import Settings
from fintrace.ingestion import import_package
from fintrace.model import Plan
from fintrace.runs import RunStore


@pytest.fixture
def evaluation(tmp_path):
    runtime = tmp_path / 'runtime'
    import_package(Path(__file__).resolve().parents[1] / 'fixtures/demo', runtime)
    cases = tmp_path / 'cases.jsonl'
    rows = [dict(case_id=f'case-{i}', snapshot_id='fixture-2025',
                 question='虚构乙到虚构星品牌有哪些关系路径？') for i in (1, 2)]
    cases.write_text('\n'.join(json.dumps(row, ensure_ascii=False) for row in rows), encoding='utf-8')
    return Settings(runtime), cases, tmp_path / 'results.jsonl', rows


def read_records(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


@pytest.mark.parametrize('interruption', [KeyboardInterrupt, asyncio.CancelledError])
async def test_second_interruption_preserves_both_run_ids(evaluation, monkeypatch, capsys, interruption):
    from dataclasses import replace
    import fintrace.service

    settings, cases, out, rows = evaluation
    settings = replace(settings, base_url='https://example.invalid/v1', model='simulated', api_key='test-only')
    observed = []

    class SimulatedModel:
        async def plan(self, question):
            observed.append(read_records(out) if out.exists() else [])
            if len(observed) == 2:
                raise interruption('simulated interruption')
            return Plan(intent='unsupported', reason='simulated model response')

    monkeypatch.setattr(fintrace.service, 'ModelClient', lambda *args: SimulatedModel())
    with pytest.raises(interruption):
        await evaluate(settings, cases, 'fixture_model', out)

    assert out.exists(), 'run IDs must survive an interrupted evaluation'
    records = read_records(out)
    assert [record['case_id'] for record in records] == [row['case_id'] for row in rows]
    assert [len(batch) for batch in observed] == [1, 2]
    assert all(batch[-1]['run']['status'] == 'queued' for batch in observed)
    assert records[0]['run']['status'] == 'completed'
    assert records[1]['run']['status'] == ('cancelled' if interruption is asyncio.CancelledError else 'running')
    store = RunStore(settings.runtime_dir / 'runs.sqlite3')
    try:
        for record in records:
            assert record['run'] == store.get(record['run']['run_id'])
            assert set(record) == {'case_id', 'input', 'run', 'human_judgment', 'judged_by', 'note'}
            assert record['human_judgment'] is None
            assert record['judged_by'] is None
    finally:
        store.close()
    assert capsys.readouterr().out == '', 'interruption must not print a success summary'


@pytest.mark.parametrize('invalid', [
    'empty', 'malformed_json', 'not_object', 'missing_id', 'blank_id', 'numeric_id',
    'duplicate_id', 'missing_question', 'blank_question', 'numeric_question', 'long_question',
    'missing_snapshot', 'blank_snapshot', 'list_snapshot', 'unknown_snapshot', 'long_snapshot',
    'invalid_selection', 'many_selections', 'blank_selection', 'different_mode',
])
async def test_all_cases_preflight_before_creating_any_run(evaluation, invalid):
    settings, cases, out, rows = evaluation
    bad = rows[1]
    changes = {
        'blank_id': ('case_id', '  '), 'numeric_id': ('case_id', 12),
        'duplicate_id': ('case_id', rows[0]['case_id']),
        'blank_question': ('question', '\t '), 'numeric_question': ('question', 12),
        'long_question': ('question', 'x' * 1001),
        'blank_snapshot': ('snapshot_id', ' '), 'list_snapshot': ('snapshot_id', []),
        'unknown_snapshot': ('snapshot_id', 'does-not-exist'), 'long_snapshot': ('snapshot_id', 'x' * 201),
        'invalid_selection': ('selected_entity_ids', 'B'),
        'many_selections': ('selected_entity_ids', ['A', 'B', 'C']),
        'blank_selection': ('selected_entity_ids', ['']), 'different_mode': ('mode', 'live'),
    }
    if invalid in changes:
        key, value = changes[invalid]
        bad[key] = value
    elif invalid.startswith('missing_'):
        del bad[{'missing_id': 'case_id', 'missing_question': 'question', 'missing_snapshot': 'snapshot_id'}[invalid]]
    elif invalid == 'not_object':
        rows[1] = []
    text = '\n'.join(json.dumps(row) for row in rows)
    if invalid == 'empty':
        text = '\n  \n'
    elif invalid == 'malformed_json':
        text = json.dumps(rows[0]) + '\n{broken'
    cases.write_text(text, encoding='utf-8')

    with pytest.raises(ValueError):
        await evaluate(settings, cases, 'fixture', out)
    assert not out.exists()
    assert not (settings.runtime_dir / 'runs.sqlite3').exists()


async def test_snapshot_mode_preflight_leaves_existing_pending_unchanged(evaluation):
    from dataclasses import replace

    settings, cases, out, _ = evaluation
    settings = replace(settings, base_url='https://example.invalid/v1', model='simulated', api_key='test-only')
    store = RunStore(settings.runtime_dir / 'runs.sqlite3')
    pending = store.create(question='existing pending', snapshot_id='fixture-2025', mode='fixture', generation_id='test')
    try:
        with pytest.raises(ValueError, match='snapshot/mode'):
            await evaluate(settings, cases, 'live', out)
        assert store.get(pending['run_id']) == pending
        assert store.db.execute('SELECT count(*) FROM runs').fetchone()[0] == 1
        assert not out.exists()
    finally:
        store.close()


@pytest.mark.parametrize('kind', ['file', 'directory', 'symlink', 'dangling_symlink', 'parent_file'])
async def test_existing_output_is_never_overwritten(evaluation, kind):
    settings, cases, out, _ = evaluation
    target = out.with_name('target')
    if kind == 'file':
        out.write_bytes(b'prior evaluation\n')
    elif kind == 'directory':
        out.mkdir()
    elif kind in {'symlink', 'dangling_symlink'}:
        if kind == 'symlink':
            target.write_bytes(b'keep target\n')
        out.symlink_to(target)
    else:
        out.write_bytes(b'parent file\n')
        out = out / 'results.jsonl'
    with pytest.raises(OSError):
        await evaluate(settings, cases, 'fixture', out)
    assert not (settings.runtime_dir / 'runs.sqlite3').exists()
    if kind == 'file':
        assert out.read_bytes() == b'prior evaluation\n'
    elif kind == 'directory':
        assert out.is_dir() and list(out.iterdir()) == []
    elif kind in {'symlink', 'dangling_symlink'}:
        assert out.is_symlink() and out.readlink() == target
        if kind == 'symlink':
            assert target.read_bytes() == b'keep target\n'
        else:
            assert not target.exists()
    else:
        assert out.parent.read_bytes() == b'parent file\n'


async def test_output_is_exclusively_reserved_before_run_creation(evaluation, monkeypatch):
    settings, cases, out, _ = evaluation
    original_open = Path.open
    raced = False

    def competing_open(path, mode='r', *args, **kwargs):
        nonlocal raced
        if path == out and mode == 'x':
            raced = True
            with original_open(path, 'w') as stream:
                stream.write('competing output\n')
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', competing_open)
    with pytest.raises(FileExistsError):
        await evaluate(settings, cases, 'fixture', out)
    assert raced
    assert out.read_text() == 'competing output\n'
    assert not (settings.runtime_dir / 'runs.sqlite3').exists()


async def test_second_failure_keeps_contract_and_counts_written_results(evaluation, monkeypatch, capsys):
    from dataclasses import replace
    import fintrace.service

    settings, cases, out, rows = evaluation
    settings = replace(settings, base_url='https://example.invalid/v1', model='simulated', api_key='test-only')
    calls = []

    class SimulatedModel:
        async def plan(self, question):
            calls.append(question)
            if len(calls) == 2:
                raise RuntimeError('simulated model failure')
            return Plan(intent='unsupported', reason='simulated response, not a quality judgment')

    monkeypatch.setattr(fintrace.service, 'ModelClient', lambda *args: SimulatedModel())
    await evaluate(settings, cases, 'fixture_model', out)
    records = read_records(out)
    assert [record['run']['status'] for record in records] == ['completed', 'failed']
    assert records[1]['run']['error']['code'] == 'internal_error'
    assert records[0]['run']['result']['outcome'] == 'unsupported'
    assert len({record['run']['run_id'] for record in records}) == 2
    for row, record in zip(rows, records, strict=True):
        assert set(record) == {'case_id', 'input', 'run', 'human_judgment', 'judged_by', 'note'}
        assert record['input'] == row
        assert record['human_judgment'] is None and record['judged_by'] is None
        assert record['note'] == '人工判定未完成；模型自评不替代人工评测。'
    assert json.loads(capsys.readouterr().out) == {
        'output': str(out), 'cases': len(records),
        'completed': sum(record['run']['status'] == 'completed' for record in records), 'human_scored': 0,
    }


@pytest.mark.parametrize('pending_status', ['queued', 'running'])
async def test_pending_runs_are_collected_without_replay(evaluation, monkeypatch, capsys, pending_status):
    from fintrace.service import InvestigationService

    settings, cases, out, _ = evaluation
    store = RunStore(settings.runtime_dir / 'runs.sqlite3')
    existing = store.create(question='older pending', snapshot_id='fixture-2025', mode='fixture', generation_id='test')
    if pending_status == 'running':
        store.transition(existing['run_id'], 'running', expected_revision=0)
        existing = store.get(existing['run_id'])
    original_execute = InvestigationService.execute
    executed = []

    async def leave_second_pending(service, run_id, selected_ids):
        executed.append(run_id)
        if len(executed) == 1:
            await original_execute(service, run_id, selected_ids)
        elif pending_status == 'running':
            service.store.transition(run_id, 'running', expected_revision=0)

    monkeypatch.setattr(InvestigationService, 'execute', leave_second_pending)
    try:
        await evaluate(settings, cases, 'fixture', out)
        records = read_records(out)
        assert [record['run']['status'] for record in records] == ['completed', pending_status]
        assert executed == [record['run']['run_id'] for record in records]
        assert store.get(existing['run_id']) == existing
        assert store.db.execute('SELECT count(*) FROM runs').fetchone()[0] == 3
        summary = json.loads(capsys.readouterr().out)
        assert summary['cases'] == 2 and summary['completed'] == 1
        saved = out.read_bytes()
        with pytest.raises(FileExistsError):
            await evaluate(settings, cases, 'fixture', out)
        assert out.read_bytes() == saved
        assert len(executed) == 2
        assert store.db.execute('SELECT count(*) FROM runs').fetchone()[0] == 3
    finally:
        store.close()


async def test_failed_atomic_refresh_preserves_previous_checkpoint(evaluation, monkeypatch, capsys):
    settings, cases, out, _ = evaluation
    legacy_temp = out.with_suffix(out.suffix + '.tmp')
    legacy_temp.write_bytes(b'unrelated temporary file\n')
    original_replace = Path.replace
    publications = []

    def fail_final_refresh(path, target):
        if target == out:
            records = read_records(path)
            publications.append(records)
            if len(records) == 2 and records[1]['run']['status'] == 'completed':
                raise OSError('simulated disk failure')
        return original_replace(path, target)

    monkeypatch.setattr(Path, 'replace', fail_final_refresh)
    with pytest.raises(OSError, match='simulated disk failure'):
        await evaluate(settings, cases, 'fixture', out)
    records = read_records(out)
    assert [record['run']['status'] for record in records] == ['completed', 'queued']
    assert records == publications[-2]
    store = RunStore(settings.runtime_dir / 'runs.sqlite3')
    try:
        assert store.get(records[1]['run']['run_id'])['status'] == 'completed'
    finally:
        store.close()
    assert list(out.parent.glob(f'.{out.name}.*.tmp')) == []
    assert legacy_temp.read_bytes() == b'unrelated temporary file\n'
    assert capsys.readouterr().out == ''
