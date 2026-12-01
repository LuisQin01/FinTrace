"""Actual HTTP model-adapter roundtrip against a declared local stub provider.
This verifies transport/contracts, not remote-provider availability or quality.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading

from fastapi.testclient import TestClient
from fintrace.api import create_app
from fintrace.config import Settings
from fintrace.ingestion import import_package
from test_model_fixture import wait_run


def test_fixture_model_reaches_http_provider_with_graph_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
    requests = []
    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append({'path': self.path, 'payload': request})
            supplied = json.loads(request['messages'][1]['content'])
            if 'retrieved' in supplied:
                answer = {'claims': [{'text': '虚构乙持有虚构丙75%。', 'assertion_ids': ['a2'], 'evidence_ids': ['ev2']},
                                     {'text': '虚构丙拥有虚构星品牌。', 'assertion_ids': ['a3'], 'evidence_ids': ['ev3']}], 'gaps': []}
            else:
                answer = {'intent': 'relation_paths', 'entities': ['虚构乙', '虚构星品牌'], 'predicates': [], 'direction': 'out'}
            body = json.dumps({'choices': [{'message': {'content': json.dumps(answer, ensure_ascii=False)}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, format, *args):
            pass
    provider = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    try:
        import_package(Path(__file__).resolve().parents[1] / 'fixtures/demo', tmp_path)
        settings = Settings(tmp_path, base_url=f'http://127.0.0.1:{provider.server_port}/v1', api_key='local-stub-only', model='local-contract-stub')
        with TestClient(create_app(settings)) as client:
            response = client.post('/api/investigations', json={'question': '虚构乙到虚构星品牌有哪些关系路径？', 'snapshot_id': 'fixture-2025', 'mode': 'fixture_model'})
            assert response.status_code == 202
            run = wait_run(client, response.json()['run_id'])
            assert run['status'] == 'completed', run
            assert run['result']['usage']['model_calls'] == 2
            assert run['result']['model'] == 'local-contract-stub'
            assert len(requests) == 2
            assert all(r['path'] == '/v1/chat/completions' for r in requests)
            supplied = json.loads(requests[1]['payload']['messages'][1]['content'])['retrieved']
            assert {a['id'] for a in supplied['assertions']} == {'a2', 'a3'}
            assert {e['id'] for e in supplied['evidence']} == {'ev2', 'ev3'}
            assert 'local-stub-only' not in json.dumps(run)
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join(timeout=2)
