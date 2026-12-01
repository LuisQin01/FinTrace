"""Real PDF transport tests using only generated, explicitly fictional sources."""
import hashlib
import json
import shutil

from fastapi.testclient import TestClient
import pytest

from fintrace.api import create_app
from fintrace.config import Settings
from fintrace.ingestion import import_package


SNAPSHOT = 'fictional-pdf-test'
QUOTE = 'Fictional PDF transport test. No real financial claims.'


def fictional_pdf():
    """Build a one-page PDF with text, a font, and a valid cross-reference table."""
    stream = f'BT /F1 12 Tf 36 100 Td ({QUOTE}) Tj ET\n'.encode('ascii')
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 150] '
        b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        f'<< /Length {len(stream)} >>\nstream\n'.encode() + stream + b'endstream',
    ]
    pdf = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f'{number} 0 obj\n'.encode() + obj + b'\nendobj\n')
    xref = len(pdf)
    pdf.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:
        pdf.extend(f'{offset:010d} 00000 n \n'.encode())
    pdf.extend(
        f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n'
        f'startxref\n{xref}\n%%EOF\n'.encode()
    )
    return bytes(pdf)


def make_pdf_store(tmp_path, *, permission=True, local_path='report.pdf', data=None):
    """Publish a fresh fixture through the real importer, then reopen via the API."""
    package = tmp_path / 'package'
    package.mkdir()
    pdf = fictional_pdf() if data is None else data
    if local_path:
        (package / local_path).write_bytes(pdf)
    (package / 'report.txt').write_text(QUOTE, encoding='utf-8')
    report: dict = dict(
        id='pdf-report', snapshot_id=SNAPSHOT,
        title='Fictional generated PDF test', publisher='FinTrace test suite',
        source_url='https://example.invalid/fictional-pdf-test.pdf',
        reporting_period='2025', retrieved_at='2026-01-01T00:00:00+00:00',
        sha256=hashlib.sha256(pdf).hexdigest(),
        source_rights_note='Generated fictional test content; distribution allowed.',
        local_path=local_path, normalized_text_path='report.txt',
    )
    if permission is not None:
        report['redistribution_allowed'] = permission
    rows = {
        'entities': [], 'assertions': [], 'reports': [report],
        'evidence': [dict(
            id='pdf-evidence', snapshot_id=SNAPSHOT, report_id='pdf-report',
            quote=QUOTE, pdf_page_index=1, print_page_label=None,
            locator_json=json.dumps(dict(pdf_page_index=1, text_start=0, text_end=len(QUOTE))),
            quote_match_status='matched',
        )],
    }
    checksums = {}
    for name, records in rows.items():
        content = ''.join(json.dumps(row) + '\n' for row in records).encode()
        filename = f'{name}.jsonl'
        (package / filename).write_bytes(content)
        checksums[filename] = hashlib.sha256(content).hexdigest()
    (package / 'manifest.json').write_text(json.dumps(dict(
        schema_version='1', normalization_version='1', snapshot_id=SNAPSHOT,
        dataset_kind='fixture', title='Fictional PDF transport test', version='1',
        reporting_period='2025', files=checksums,
    )), encoding='utf-8')
    runtime = tmp_path / 'isolated-runtime'
    imported = import_package(package, runtime)
    sources = runtime / 'generations' / imported['generation_id'] / 'sources'
    return runtime, sources, pdf


def get_file(client, report_id='pdf-report', snapshot_id=SNAPSHOT):
    return client.get(f'/api/reports/{report_id}/file', params={'snapshot_id': snapshot_id})


def assert_available(client, expected):
    response = client.get('/api/evidence/pdf-evidence', params={'snapshot_id': SNAPSHOT})
    assert response.status_code == 200, response.text
    assert response.json()['report']['file_available'] is expected


def test_allowed_pdf_returns_exact_bytes_and_media_type(tmp_path):
    runtime, sources, pdf = make_pdf_store(tmp_path)
    with TestClient(create_app(Settings(runtime))) as client:
        response = get_file(client)
        assert response.status_code == 200, response.text
        assert response.headers['content-type'] == 'application/pdf'
        assert response.headers['content-disposition'].startswith('inline;')
        assert int(response.headers['content-length']) == len(pdf)
        assert response.content == pdf == (sources / 'report.pdf').read_bytes()
        assert_available(client, True)


@pytest.mark.parametrize('permission', [False, None], ids=['denied', 'omitted'])
def test_pdf_without_explicit_distribution_permission_is_unavailable(tmp_path, permission):
    runtime, sources, pdf = make_pdf_store(tmp_path, permission=permission)
    assert (sources / 'report.pdf').read_bytes() == pdf
    with TestClient(create_app(Settings(runtime))) as client:
        response = get_file(client)
        assert response.status_code == 404
        assert response.json()['error']['code'] == 'source_file_unavailable'
        assert_available(client, False)


@pytest.mark.parametrize('local_path', [None, 'report.bin'], ids=['no-local-path', 'not-pdf-extension'])
def test_pdf_without_local_pdf_path_is_unavailable(tmp_path, local_path):
    runtime, _, _ = make_pdf_store(tmp_path, local_path=local_path)
    with TestClient(create_app(Settings(runtime))) as client:
        response = get_file(client)
        assert response.status_code == 404
        assert response.json()['error']['code'] == 'source_file_unavailable'
        assert_available(client, False)


@pytest.mark.parametrize('change', ['deleted', 'directory', 'hash-changed'])
def test_file_availability_tracks_source_changes(tmp_path, change):
    runtime, sources, pdf = make_pdf_store(tmp_path)
    source = sources / 'report.pdf'
    with TestClient(create_app(Settings(runtime))) as client:
        assert get_file(client).content == pdf
        assert_available(client, True)
        if change == 'hash-changed':
            # Same-size, structurally valid PDF with altered text and stale declared hash.
            changed = pdf.replace(b'Fictional', b'Altered!!')
            assert changed != pdf and len(changed) == len(pdf)
            source.write_bytes(changed)
        else:
            source.unlink()
            if change == 'directory':
                source.mkdir()
        response = get_file(client)
        expected_status, expected_code = (
            (422, 'invalid_request') if change == 'hash-changed'
            else (404, 'source_file_unavailable')
        )
        assert response.status_code == expected_status, response.text
        assert response.json()['error']['code'] == expected_code
        assert_available(client, False)
        if source.is_dir():
            source.rmdir()
        source.write_bytes(pdf)
        assert get_file(client).content == pdf
        assert_available(client, True)


def test_non_pdf_bytes_with_matching_hash_are_rejected(tmp_path):
    runtime, _, _ = make_pdf_store(tmp_path, data=b'Plain fictional text, not a PDF.')
    with TestClient(create_app(Settings(runtime))) as client:
        response = get_file(client)
        assert response.status_code == 422
        assert response.json()['error']['code'] == 'invalid_request'
        assert_available(client, False)


@pytest.mark.parametrize('target_location', ['generation', 'outside-generation'])
def test_pdf_symlink_cannot_escape_sources(tmp_path, target_location):
    runtime, sources, pdf = make_pdf_store(tmp_path)
    target = (sources.parent if target_location == 'generation' else tmp_path) / 'outside.pdf'
    target.write_bytes(pdf)
    source = sources / 'report.pdf'
    source.unlink()
    source.symlink_to(target)
    with TestClient(create_app(Settings(runtime))) as client:
        response = get_file(client)
        assert response.status_code == 422, response.text
        assert response.json()['error']['code'] == 'invalid_request'
        assert_available(client, False)


@pytest.mark.parametrize(('report_id', 'snapshot_id', 'error'), [
    ('unknown-report', SNAPSHOT, 'source_file_unavailable'),
    ('pdf-report', 'foreign-snapshot', 'snapshot_not_found'),
])
def test_pdf_lookup_is_scoped_to_existing_snapshot_and_report(tmp_path, report_id, snapshot_id, error):
    runtime, _, _ = make_pdf_store(tmp_path)
    with TestClient(create_app(Settings(runtime))) as client:
        response = get_file(client, report_id, snapshot_id)
        assert response.status_code == 404
        assert response.json()['error']['code'] == error


def test_pdf_range_request_returns_original_bytes(tmp_path):
    runtime, _, pdf = make_pdf_store(tmp_path)
    with TestClient(create_app(Settings(runtime))) as client:
        response = client.get('/api/reports/pdf-report/file',
                              params={'snapshot_id': SNAPSHOT}, headers={'Range': 'bytes=0-15'})
        assert response.status_code == 206
        assert response.headers['content-type'] == 'application/pdf'
        assert response.headers['content-range'] == f'bytes 0-15/{len(pdf)}'
        assert response.content == pdf[:16]


def test_sources_directory_symlink_cannot_escape_generation(tmp_path):
    runtime, sources, pdf = make_pdf_store(tmp_path)
    external = tmp_path / 'outside-generation'
    shutil.move(str(sources), external)
    sources.symlink_to(external, target_is_directory=True)
    assert (external / 'report.pdf').read_bytes() == pdf
    with TestClient(create_app(Settings(runtime))) as client:
        response = get_file(client)
        assert response.status_code == 422, response.text
        assert response.json()['error']['code'] == 'invalid_request'
        assert_available(client, False)
