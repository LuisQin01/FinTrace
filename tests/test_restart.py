"""Abrupt process termination against real persisted graph and run state."""
import json
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
from fintrace.api import create_app
from fintrace.config import Settings
from fintrace.ingestion import import_package


def test_abrupt_exit_recovers_interrupted_run_without_resuming(tmp_path):
    import_package(Path(__file__).resolve().parents[1] / 'fixtures/demo', tmp_path)
    child = r'''
import asyncio, os, sys, time
from pathlib import Path
from fintrace.graph import GraphService
from fintrace.runs import RunStore
from fintrace.service import InvestigationService
from fintrace.config import Settings
root = Path(sys.argv[1])
graph = GraphService(root)
store = RunStore(root / 'runs.sqlite3')
real_entities = graph.entities
def delayed_entities(*args):
    (root / 'query-started').write_text('started')
    time.sleep(30)  # Controlled in-flight call; process exits before it finishes.
    return real_entities(*args)
graph.entities = delayed_entities
async def main():
    run = store.create(question='虚构乙到虚构星品牌有哪些关系路径？', snapshot_id='fixture-2025', mode='fixture', generation_id=graph.snapshots()[0]['generation_id'])
    (root / 'crashed-run-id').write_text(run['run_id'])
    asyncio.create_task(InvestigationService(Settings(root), graph, store).execute(run['run_id'], []))
    while not (root / 'query-started').exists():
        await asyncio.sleep(0.001)
    os._exit(7)  # Bypass all finally blocks and graceful shutdown.
asyncio.run(main())
'''
    crashed = subprocess.run([sys.executable, '-c', child, str(tmp_path)], capture_output=True, text=True, timeout=5)
    assert crashed.returncode == 7, crashed.stdout + crashed.stderr
    rid = (tmp_path / 'crashed-run-id').read_text()
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        run = client.get('/api/investigations/' + rid).json()
        assert run['status'] == 'interrupted'
        assert run['result'] is None
        assert run['error']['code'] == 'process_interrupted'
        assert app.state.tasks == {}
        assert client.get('/api/health').json()['storage_status'] == 'ready'
        assert client.get('/api/snapshots').json()['snapshots'][0]['assertion_count'] == 5
