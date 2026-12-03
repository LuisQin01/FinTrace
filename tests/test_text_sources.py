"""Original text viewing uses licensed source bytes, never an arbitrary extraction."""
import hashlib
import json
from pathlib import Path
import shutil

from fastapi.testclient import TestClient
import pytest

from fintrace.api import create_app, markdown_export
from fintrace.config import Settings
from fintrace.ingestion import import_package

FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/demo'


def make_store(tmp_path, change=None):
    package = tmp_path / 'package'
    shutil.copytree(FIXTURE, package)
    report = json.loads((package / 'reports.jsonl').read_text())
    if change:
        change(package, report)
    raw = (json.dumps(report, ensure_ascii=False) + '\n').encode()
    (package / 'reports.jsonl').write_bytes(raw)
    manifest = json.loads((package / 'manifest.json').read_text())
    manifest['files']['reports.jsonl'] = hashlib.sha256(raw).hexdigest()
    (package / 'manifest.json').write_text(json.dumps(manifest))
    runtime = tmp_path / 'runtime'
    imported = import_package(package, runtime)
    source = runtime / 'generations' / imported['generation_id'] / 'sources/sources/report.txt'
    return runtime, source


def view(client, evidence_id='ev2', snapshot_id='fixture-2025'):
    return client.get(f'/api/evidence/{evidence_id}/source', params={'snapshot_id': snapshot_id})


def test_full_original_fixture_text_highlights_exact_quote(tmp_path):
    runtime, source = make_store(tmp_path)
    with TestClient(create_app(Settings(runtime))) as client:
        response = view(client)
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('text/html')
        assert "default-src 'none'" in response.headers['content-security-policy']
        assert '<mark id="evidence">虚构乙持有虚构丙75%。</mark>' in response.text
        assert '[30, 42)' in response.text
        assert '虚构甲与孤立公司仅在材料共现，未披露关系。' in response.text
        assert 'PDF' not in response.text
        assert hashlib.sha256(source.read_bytes()).hexdigest() in response.text
        evidence = client.get('/api/evidence/ev2?snapshot_id=fixture-2025').json()
        assert evidence['report']['text_source_available'] is True
        assert evidence['report']['file_available'] is False


@pytest.mark.parametrize('permission', [False, None])
def test_text_requires_explicit_distribution_permission(tmp_path, permission):
    def change(package, report):
        if permission is None:
            report.pop('redistribution_allowed')
        else:
            report['redistribution_allowed'] = permission
    runtime, _ = make_store(tmp_path, change)
    with TestClient(create_app(Settings(runtime))) as client:
        assert view(client).status_code == 404
        assert client.get('/api/evidence/ev2?snapshot_id=fixture-2025').json()['report']['text_source_available'] is False


@pytest.mark.parametrize('local_path', [None, 'source.pdf'])
def test_normalized_extraction_is_not_authorized_original_text(tmp_path, local_path):
    def change(package, report):
        report['local_path'] = local_path
        if local_path:
            raw = b'%PDF-1.4\nfictional source\n%%EOF'
            (package / local_path).write_bytes(raw)
            report['sha256'] = hashlib.sha256(raw).hexdigest()
    runtime, _ = make_store(tmp_path, change)
    with TestClient(create_app(Settings(runtime))) as client:
        assert view(client).status_code == 404


def test_fixture_text_viewer_cannot_expose_a_live_package(tmp_path):
    def change(package, report):
        manifest = json.loads((package / 'manifest.json').read_text())
        manifest['dataset_kind'] = 'live'
        assertions = [json.loads(line) for line in (package / 'assertions.jsonl').read_text().splitlines()]
        for assertion in assertions:
            assertion['review_status'] = 'candidate'
        raw = ''.join(json.dumps(row) + '\n' for row in assertions).encode()
        (package / 'assertions.jsonl').write_bytes(raw)
        manifest['files']['assertions.jsonl'] = hashlib.sha256(raw).hexdigest()
        (package / 'manifest.json').write_text(json.dumps(manifest))
    runtime, _ = make_store(tmp_path, change)
    with TestClient(create_app(Settings(runtime))) as client:
        assert view(client).status_code == 404


@pytest.mark.parametrize('change', ['tampered', 'symlink', 'missing'])
def test_original_text_integrity_and_path_boundaries(tmp_path, change):
    runtime, source = make_store(tmp_path)
    original = source.read_bytes()
    if change == 'tampered':
        source.write_bytes(original + b'altered')
    else:
        source.unlink()
        if change == 'symlink':
            outside = tmp_path / 'external.txt'
            outside.write_bytes(original)
            source.symlink_to(outside)
    with TestClient(create_app(Settings(runtime))) as client:
        assert view(client).status_code == (404 if change == 'missing' else 422)
        assert client.get('/api/evidence/ev2?snapshot_id=fixture-2025').json()['report']['text_source_available'] is False


def test_untrusted_source_markup_is_escaped(tmp_path):
    def change(package, report):
        source = package / report['local_path']
        source.write_text(source.read_text() + '<script>alert("x")</script>')
        report['sha256'] = hashlib.sha256(source.read_bytes()).hexdigest()
        report['title'] = '<img src=x onerror=alert(1)>'
    runtime, _ = make_store(tmp_path, change)
    with TestClient(create_app(Settings(runtime))) as client:
        response = view(client)
        assert response.status_code == 200
        assert '<script>' not in response.text and '<img' not in response.text
        assert '&lt;script&gt;' in response.text and '&lt;img' in response.text


def test_text_lookup_scopes_evidence_and_snapshot(tmp_path):
    runtime, _ = make_store(tmp_path)
    with TestClient(create_app(Settings(runtime))) as client:
        assert view(client, evidence_id='unknown').status_code == 404
        assert view(client, snapshot_id='foreign').status_code == 404


def test_markdown_fixture_uses_text_locator_and_local_source():
    evidence = json.loads((FIXTURE / 'evidence.jsonl').read_text().splitlines()[1])
    evidence['report'] = json.loads((FIXTURE / 'reports.jsonl').read_text())
    result = dict(question='q', mode='fixture_model', snapshot_id='fixture-2025',
                  generation_id='test', outcome='supported', answer='a', warnings=[],
                  paths=[], claims=[], evidence=[evidence], gaps=[], truncated=False)
    rendered = markdown_export(result)
    assert '虚构文本字符范围：[30, 42)' in rendered
    assert '本地虚构文本 sources/report.txt' in rendered
    assert 'PDF' not in rendered and 'example.invalid' not in rendered
