import json
from pathlib import Path
import subprocess
import sys


def test_fixture_evaluation_records_unscored_real_graph_runs(tmp_path):
    from fintrace.ingestion import import_package
    runtime = tmp_path / 'runtime'
    import_package(Path(__file__).resolve().parents[1] / 'fixtures/demo', runtime)
    cases = tmp_path / 'questions.jsonl'
    cases.write_text(json.dumps({'case_id':'fixture-supported','snapshot_id':'fixture-2025','question':'虚构乙到虚构星品牌有哪些关系路径？'}, ensure_ascii=False)+'\n')
    out = tmp_path / 'results.jsonl'
    process = subprocess.run([sys.executable,'-m','fintrace','evaluate','--store',str(runtime),'--cases',str(cases),'--mode','fixture','--output',str(out)],text=True,capture_output=True,timeout=10)
    assert process.returncode == 0, process.stdout + process.stderr
    record = json.loads(out.read_text())
    assert record['run']['result']['outcome'] == 'supported'
    assert record['human_judgment'] is None
    assert record['judged_by'] is None
    assert record['run']['result']['paths'][0]['entity_ids'] == ['B','C','D']
    assert set(record) == {'case_id', 'input', 'run', 'human_judgment', 'judged_by', 'note'}
    saved = out.read_bytes()
    repeated = subprocess.run([sys.executable, '-m', 'fintrace', 'evaluate', '--store', str(runtime),
                               '--cases', str(cases), '--mode', 'fixture', '--output', str(out)],
                              text=True, capture_output=True, timeout=10)
    assert repeated.returncode == 1
    assert json.loads(repeated.stdout)['status'] == 'failed'
    assert out.read_bytes() == saved


async def test_model_fixture_evaluation_keeps_dataset_and_model_provenance(tmp_path, monkeypatch):
    from fintrace.cli import evaluate
    from fintrace.config import Settings
    from fintrace.ingestion import import_package
    from fintrace.model import Plan
    import fintrace.service
    class Model:
        async def plan(self, question):
            return Plan(intent='unsupported', reason='不支持股价预测')
    monkeypatch.setattr(fintrace.service, 'ModelClient', lambda *args: Model())
    runtime = tmp_path / 'runtime'
    import_package(Path(__file__).resolve().parents[1] / 'fixtures/demo', runtime)
    cases = tmp_path / 'questions.jsonl'
    cases.write_text(json.dumps({'case_id': 'model-fixture', 'snapshot_id': 'fixture-2025', 'question': '预测虚构甲股价'}))
    out = tmp_path / 'model-results.jsonl'
    await evaluate(Settings(runtime, base_url='https://example.invalid/v1', model='test-model', api_key='test-only'), cases, 'fixture_model', out)
    record = json.loads(out.read_text())
    assert record['human_judgment'] is None
    assert record['run']['mode'] == 'fixture_model'
    assert record['run']['result']['dataset_kind'] == 'fixture'
    assert record['run']['result']['usage']['model_calls'] == 1
