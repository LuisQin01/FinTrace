import importlib.util
import json
from pathlib import Path
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prepare_demo_store', ROOT / 'scripts/prepare_demo_store.py')
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


def test_real_portable_store_reopens_with_matching_evidence(tmp_path):
    output = tmp_path / 'delivery'
    summary = demo.create(output)
    assert summary['close_reopen_equal'] and summary['archive_extraction_reopen_equal']
    archive = output / 'FinTrace-demo-store.zip'
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        assert not any(name.endswith(('.sqlite3', '.lock', '.env')) for name in names)
        assert len([name for name in names if name.endswith('/graph.rl')]) == 1
        assert len(names) == 6  # active, graph, manifest, one source, README and proof
        z.extractall(tmp_path / 'elsewhere')
    store = tmp_path / 'elsewhere/store'
    actual = demo.verify(store)
    assert actual['first_open']['result']['paths'] == [demo.EXPECTED_PATH]
    assert {x['id'] for x in actual['first_open']['evidence']} == {'ev2', 'ev3'}
    assert str(tmp_path) not in (output / 'proof.json').read_text()
    evidence = actual['first_open']['evidence'][0]
    source = store / Path(actual['first_open']['stats']['store_path']).parent / 'sources' / evidence['report']['local_path']
    source.write_text('tampered source')
    with pytest.raises(ValueError, match='checksum mismatch'):
        demo.verify(store)


def test_create_refuses_existing_directory_without_modifying_it(tmp_path):
    output = tmp_path / 'existing'
    output.mkdir()
    marker = output / 'keep.txt'
    marker.write_text('preserve')
    with pytest.raises(FileExistsError):
        demo.create(output)
    assert list(output.iterdir()) == [marker]
    assert marker.read_text() == 'preserve'


def test_verify_rejects_busy_runtime(tmp_path):
    from fintrace.graph import GraphService
    from fintrace.ingestion import import_package
    store = tmp_path / 'store'
    import_package(ROOT / 'fixtures/demo', store)
    owner = GraphService(store)
    try:
        with pytest.raises(RuntimeError, match='runtime is busy'):
            demo.verify(store)
    finally:
        owner.close()
