from pathlib import Path
import time

from fastapi.testclient import TestClient
from fintrace.api import create_app
from fintrace.config import Settings


def test_empty_install_has_health_and_explains_missing_snapshot(tmp_path):
    with TestClient(create_app(Settings(tmp_path))) as client:
        health = client.get('/api/health')
        assert health.status_code == 200
        assert health.json()['model_configured'] is False
        assert health.json()['relate_version'] == '1.4.0'
        assert 'api_key' not in health.text
        assert client.get('/api/snapshots').json() == {'snapshots': []}
        response = client.post('/api/investigations', json={'question':'A', 'snapshot_id':'missing', 'mode':'live'})
        assert response.status_code == 404
        assert response.json()['error']['code'] == 'snapshot_not_found'


def test_api_validation_has_stable_error_envelope(tmp_path):
    with TestClient(create_app(Settings(tmp_path))) as client:
        response = client.post('/api/investigations', json={'question':' ', 'snapshot_id':'s', 'mode':'fake'})
        assert response.status_code == 422
        assert response.json()['error']['code'] == 'validation_error'
        assert client.get('/api/unknown').status_code == 404


def test_http_investigation_and_export_use_real_relate(tmp_path):
    from fintrace.ingestion import import_package
    import_package(Path(__file__).resolve().parents[1] / 'fixtures/demo', tmp_path)
    with TestClient(create_app(Settings(tmp_path))) as client:
        response = client.post('/api/investigations', json={'question':'虚构乙到虚构星品牌有哪些关系路径？','snapshot_id':'fixture-2025','mode':'fixture'})
        assert response.status_code == 202, response.text
        rid = response.json()['run_id']
        for _ in range(100):
            run = client.get('/api/investigations/'+rid).json()
            if run['status'] not in ('running','queued'):
                break
            time.sleep(0.01)
        assert run['status'] == 'completed', run
        assert run['result']['outcome'] == 'supported'
        assert run['result']['paths'][0]['entity_ids'] == ['B','C','D']
        exported = client.get(f'/api/investigations/{rid}/export?format=json')
        assert exported.json() == run['result']
        md = client.get(f'/api/investigations/{rid}/export?format=md')
        assert 'fixture' in md.text and '虚构' in md.text
        for ev in run['result']['evidence']:
            assert ev['id'] in md.text
            response = client.get(f"/api/evidence/{ev['id']}?snapshot_id=fixture-2025")
            assert response.json()['quote'] == ev['quote']
            assert response.json()['report']['file_available'] is False
        assert client.get('/api/evidence/ev1?snapshot_id=foreign').status_code == 404
        assert client.post(f'/api/investigations/{rid}/cancel').json()['status'] == 'completed'
        wrong = client.post('/api/investigations', json={'question':'q','snapshot_id':'fixture-2025','mode':'live'})
        assert wrong.status_code == 409
        assert wrong.json()['error']['code'] == 'mode_mismatch'
        graph = client.get('/api/graph?snapshot_id=fixture-2025&entity_id=B')
        assert graph.status_code == 200
        assert graph.json()['evidence']


def test_unconfigured_live_requests_fail_without_fixture_fallback(tmp_path):
    import shutil
    import json
    import hashlib
    from fintrace.ingestion import import_package
    package = tmp_path / 'package'
    shutil.copytree(Path(__file__).resolve().parents[1] / 'fixtures/demo', package)
    # Synthetic input exercises live admission only: every assertion stays candidate.
    manifest = json.loads((package / 'manifest.json').read_text())
    manifest['dataset_kind'] = 'live'
    rows = [json.loads(line) for line in (package / 'assertions.jsonl').read_text().splitlines()]
    for row in rows:
        row['review_status'] = 'candidate'
    data = ''.join(json.dumps(row, ensure_ascii=False)+'\n' for row in rows).encode()
    (package / 'assertions.jsonl').write_bytes(data)
    manifest['files']['assertions.jsonl'] = hashlib.sha256(data).hexdigest()
    (package / 'manifest.json').write_text(json.dumps(manifest))
    runtime = tmp_path / 'runtime'
    import_package(package, runtime)
    with TestClient(create_app(Settings(runtime))) as client:
        snapshots = client.get('/api/snapshots').json()['snapshots']
        assert snapshots[0]['assertion_count'] == 0
        response = client.post('/api/investigations', json={'question':'虚构乙持有哪些公司？','snapshot_id':'fixture-2025','mode':'live'})
        assert response.status_code == 409
        assert response.json()['error']['code'] == 'model_not_configured'
        wrong = client.post('/api/investigations', json={'question': 'q', 'snapshot_id': 'fixture-2025', 'mode': 'fixture_model'})
        assert wrong.status_code == 409
        assert wrong.json()['error']['code'] == 'mode_mismatch'
        assert client.get('/api/entities?snapshot_id=fixture-2025&q=').status_code == 200
