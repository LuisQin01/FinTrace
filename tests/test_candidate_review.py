"""Local review handoff contract; all decisions here use synthetic test data."""
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'review_candidates.py'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_package(root, rows):
    hashes = {}
    for name, records in rows.items():
        path = root / f'{name}.jsonl'
        path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in records), encoding='utf-8')
        hashes[path.name] = digest(path)
    manifest = dict(schema_version='1', normalization_version='1', snapshot_id='test-snapshot',
                    dataset_kind='candidate', reporting_period='2024', title='Test', version='1', files=hashes)
    (root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')


@pytest.fixture
def package(tmp_path):
    root = tmp_path / 'candidate'
    (root / 'sources').mkdir(parents=True)
    pdf = root / 'sources' / 'report with spaces.pdf'
    pdf.write_bytes(b'%PDF-1.4\nsynthetic test only\n')
    quote = '</script><img src=x onerror=alert(1)> & exact evidence'
    text = quote + '\fContext and footnote'
    (root / 'sources' / 'text.txt').write_text(text, encoding='utf-8')
    def record(id, **values):
        return dict(id=id, snapshot_id='test-snapshot', **values)
    locator = dict(pdf_page_index=1, text_start=0, text_end=len(quote), context_spans=[
        dict(role='footnote', quote='Context and footnote', pdf_page_index=2,
             text_start=len(quote) + 1, text_end=len(text))])
    rows = dict(
        entities=[record('e1', canonical_name='Parent <&>', entity_type='company', aliases_json='[]'),
                  record('e2', canonical_name='Child', entity_type='company', aliases_json='[]')],
        reports=[record('r1', title='Report', publisher='Parent', reporting_period='2024',
                        source_url='https://example.org/report.pdf?x=1&y=2',
                        local_path='sources/report with spaces.pdf', normalized_text_path='sources/text.txt',
                        sha256=digest(pdf), source_rights_note='Permission not established')],
        evidence=[record('ev1', report_id='r1', quote=quote, pdf_page_index=1, print_page_label=None,
                         quote_match_status='matched', locator_json=json.dumps(locator)),
                  record('ev-extra', report_id='r1', quote=quote, pdf_page_index=1, print_page_label='i',
                         quote_match_status='matched', locator_json=json.dumps(locator))],
        assertions=[record('a1', subject_id='e1', object_id='e2', predicate='DIRECT_EQUITY',
                           evidence_ids=['ev1'], observed_in_report_id='r1', equity_pct_decimal='81.00',
                           qualifier_text='Direct only <capital>', review_status='candidate', reviewer=None,
                           reviewed_at=None, valid_from=None, valid_to=None, conflict_group_id='conflict-1')])
    write_package(root, rows)
    return root, rows


def cli(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.state_text = ''
        self.in_state = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == 'script' and attrs.get('id') == 'review-data':
            self.in_state = True

    def handle_endtag(self, tag):
        if tag == 'script':
            self.in_state = False

    def handle_data(self, data):
        if self.in_state:
            self.state_text += data

    @property
    def state(self):
        return json.loads(self.state_text)


def generate(root, output, *extra):
    result = cli('generate', '--package', root, '--output', output, *extra)
    assert result.returncode == 0, result.stdout + result.stderr
    return Page(output.read_text(encoding='utf-8'))


def test_generate_escaped_pending_handoff_with_exact_source_binding(package, tmp_path):
    root, rows = package
    output = tmp_path / 'artifacts' / 'review' / 'index.html'
    page = generate(root, output)
    html = output.read_text(encoding='utf-8')
    assert '&lt;/script&gt;&lt;img' in html
    assert not any(tag == 'img' for tag, _ in page.tags)
    assert 'Parent &lt;&amp;&gt;' in html
    assert 'Direct only &lt;capital&gt;' in html
    assert 'Context and footnote' in html and 'ev-extra' in html
    assert '81.00' in html and 'conflict-1' in html
    assert 'PDF物理页' in html
    hrefs = [attrs['href'] for tag, attrs in page.tags if tag == 'a']
    assert '../../candidate/sources/report%20with%20spaces.pdf#page=1' in hrefs
    assert '../../candidate/sources/report%20with%20spaces.pdf#page=2' in hrefs
    assert 'https://example.org/report.pdf?x=1&y=2' in hrefs
    state = page.state
    assert state['schema_version'] == 'candidate-review-1'
    assert state['source']['sha256'] == {name: digest(root / name) for name in
        ['manifest.json', 'entities.jsonl', 'reports.jsonl', 'evidence.jsonl', 'assertions.jsonl']}
    assert state['source']['snapshot_id'] == 'test-snapshot'
    assert state['exported_at'] is None
    assert state['decisions'] == [dict(assertion_id='a1', status='pending', reviewer=None, reviewed_at=None, note='')]
    assert state['usage_basis'] == [dict(report_id='r1', basis='', scope='', reference='', reviewer=None, reviewed_at=None)]
    assert not any('checked' in attrs for _, attrs in page.tags)
    assert any(tag == 'input' and attrs.get('id') == 'reviewer' and not attrs.get('value') for tag, attrs in page.tags)
    assert any(tag == 'button' and attrs.get('data-status') == 'accepted' for tag, attrs in page.tags)
    assert any(tag == 'button' and attrs.get('data-status') == 'rejected' for tag, attrs in page.tags)
    assert any(tag == 'button' and attrs.get('id') == 'download' for tag, attrs in page.tags)


def decision_file(tmp_path, state):
    path = tmp_path / 'decision.json'
    path.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
    return path


def completed(state, status='accepted'):
    state['exported_at'] = '2026-11-30T10:30:01+08:00'
    state['decisions'][0].update(status=status, reviewer='测试审核者', reviewed_at='2026-11-30T10:29:00+08:00',
                                 note='Synthetic test rationale, including conflict resolution')
    state['usage_basis'][0].update(basis='Synthetic permission test', scope='Local synthetic tests',
                                   reference='test-permission.txt', reviewer='测试审核者',
                                   reviewed_at='2026-11-30T10:30:00+08:00')
    return state


def validate(root, tmp_path, state):
    result = cli('validate', '--package', root, '--decisions', decision_file(tmp_path, state))
    assert result.stdout.strip(), result.stderr
    return result.returncode, json.loads(result.stdout)


def test_validate_pending_lists_unfinished_work(package, tmp_path):
    root, _ = package
    state = generate(root, tmp_path / 'index.html').state
    code, report = validate(root, tmp_path, state)
    assert code == 1
    assert report['valid'] is True and report['complete'] is False
    assert report['errors'] == []
    pending = '\n'.join(report['incomplete'])
    assert 'a1' in pending and 'r1' in pending and '使用依据' in pending


@pytest.mark.parametrize('status', ['accepted', 'rejected'])
def test_validate_completed_and_resume_without_mutating_source(package, tmp_path, status):
    root, _ = package
    before = {p.name: digest(p) for p in root.glob('*.json*')}
    state = completed(generate(root, tmp_path / 'index.html').state, status)
    code, report = validate(root, tmp_path, state)
    assert code == 0 and report['valid'] and report['complete']
    assert report['errors'] == [] and report['incomplete'] == []
    restored = generate(root, tmp_path / 'resume.html', '--decisions', tmp_path / 'decision.json')
    assert restored.state == state
    assert {p.name: digest(p) for p in root.glob('*.json*')} == before


@pytest.mark.parametrize(('field', 'value', 'message'), [
    ('reviewer', '', 'reviewer'), ('reviewer', '  \u200b\ufeff ', 'reviewer'),
    ('reviewer', '___', 'reviewer'), ('reviewer', '\u3164', 'reviewer'),
    ('reviewer', 'null', 'reviewer'), ('reviewer', '待填写', 'reviewer'),
    ('reviewer', None, 'reviewer'), ('reviewer', 12, 'reviewer'),
    ('reviewed_at', '2026-11-30T10:29:00', '时区'),
    ('reviewed_at', '2026-99-30T10:29:00Z', '时间'),
    ('reviewed_at', '2026-11-29T10:29:00+00:99', '时间'),
    ('reviewed_at', None, '时间'),
    ('status', 'human_reviewed', '状态'), ('status', 'live', '状态'),
    ('status', [], '状态'), ('note', '', '冲突'),
])
def test_validate_rejects_invalid_decisions(package, tmp_path, field, value, message):
    root, _ = package
    state = completed(generate(root, tmp_path / 'index.html').state)
    state['decisions'][0][field] = value
    code, report = validate(root, tmp_path, state)
    assert code == 2 and report['valid'] is False
    assert message in '\n'.join(report['errors'])


@pytest.mark.parametrize('mutation', ['missing', 'duplicate', 'unknown', 'usage_missing', 'usage_duplicate',
                                    'wrong_snapshot', 'unbound_manifest', 'bad_export_time', 'bad_usage_reviewer',
                                    'pending_with_review', 'missing_schema', 'bad_shape'])
def test_validate_rejects_incomplete_identity_or_structure(package, tmp_path, mutation):
    root, _ = package
    state = completed(generate(root, tmp_path / 'index.html').state)
    if mutation == 'missing': state['decisions'] = []
    elif mutation == 'duplicate': state['decisions'] *= 2
    elif mutation == 'unknown': state['decisions'][0]['assertion_id'] = 'unknown'
    elif mutation == 'usage_missing': state['usage_basis'] = []
    elif mutation == 'usage_duplicate': state['usage_basis'] *= 2
    elif mutation == 'wrong_snapshot': state['source']['snapshot_id'] = 'wrong'
    elif mutation == 'unbound_manifest': del state['source']['sha256']['manifest.json']
    elif mutation == 'bad_export_time': state['exported_at'] = '2026-11-30T11:00:00'
    elif mutation == 'bad_usage_reviewer': state['usage_basis'][0]['reviewer'] = '\u200b'
    elif mutation == 'pending_with_review': state['decisions'][0]['status'] = 'pending'
    elif mutation == 'missing_schema': del state['schema_version']
    elif mutation == 'bad_shape': state['decisions'] = [None]
    code, report = validate(root, tmp_path, state)
    assert code == 2 and report['valid'] is False and report['errors']


@pytest.mark.parametrize('filename', ['manifest.json', 'entities.jsonl', 'reports.jsonl', 'evidence.jsonl', 'assertions.jsonl'])
def test_decisions_reject_every_bound_source_drift(package, tmp_path, filename):
    root, _ = package
    state = completed(generate(root, tmp_path / 'index.html').state)
    path = root / filename
    path.write_bytes(path.read_bytes() + b'\n')
    # Even a coherently updated manifest cannot make a previous decision apply.
    if filename != 'manifest.json':
        manifest_path = root / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['files'][filename] = digest(path)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    code, report = validate(root, tmp_path, state)
    assert code == 2 and report['valid'] is False
    assert '源包' in '\n'.join(report['errors'])


def test_rejects_duplicate_json_keys(package, tmp_path):
    root, _ = package
    state = completed(generate(root, tmp_path / 'index.html').state)
    path = decision_file(tmp_path, state)
    path.write_text(path.read_text().replace('"status": "accepted"', '"status": "rejected", "status": "accepted"'))
    result = cli('validate', '--package', root, '--decisions', path)
    assert result.returncode == 2
    assert '重复JSON键' in result.stdout


@pytest.mark.parametrize('mutation', ['checksum', 'duplicate_id', 'missing_evidence', 'cross_snapshot',
                                    'pdf_drift', 'pdf_missing', 'path_escape', 'text_drift',
                                    'non_candidate', 'already_reviewed', 'empty_assertions'])
def test_generate_refuses_invalid_source_package(package, tmp_path, mutation):
    root, rows = package
    if mutation == 'duplicate_id': rows['entities'].append(rows['entities'][0])
    elif mutation == 'missing_evidence': rows['assertions'][0]['evidence_ids'] = ['absent']
    elif mutation == 'cross_snapshot': rows['entities'][0]['snapshot_id'] = 'other'
    elif mutation == 'pdf_drift': (root / rows['reports'][0]['local_path']).write_bytes(b'changed')
    elif mutation == 'pdf_missing': (root / rows['reports'][0]['local_path']).unlink()
    elif mutation == 'path_escape': rows['reports'][0]['local_path'] = '../outside.pdf'
    elif mutation == 'text_drift': (root / 'sources/text.txt').write_text('changed')
    elif mutation == 'already_reviewed': rows['assertions'][0]['review_status'] = 'human_reviewed'
    elif mutation == 'empty_assertions': rows['assertions'] = []
    write_package(root, rows)
    if mutation == 'checksum':
        path = root / 'entities.jsonl'
        path.write_bytes(path.read_bytes() + b'\n')
    elif mutation == 'non_candidate':
        path = root / 'manifest.json'
        path.write_text(path.read_text().replace('candidate', 'live'))
    output = tmp_path / 'refused.html'
    result = cli('generate', '--package', root, '--output', output)
    assert result.returncode == 2, result.stdout + result.stderr
    assert not output.exists()
    assert json.loads(result.stdout)['errors']


def test_resume_binds_controls_by_id_even_when_decisions_are_reordered(package, tmp_path):
    root, rows = package
    rows['assertions'].append(dict(rows['assertions'][0], id='a2'))
    write_package(root, rows)
    state = completed(generate(root, tmp_path / 'index.html').state)
    state['decisions'].reverse()
    decision_file(tmp_path, state)
    restored = generate(root, tmp_path / 'resume.html', '--decisions', tmp_path / 'decision.json')
    assert [d['assertion_id'] for d in restored.state['decisions']] == ['a1', 'a2']
    assert restored.state['decisions'][0]['status'] == 'accepted'
    assert restored.state['decisions'][1]['status'] == 'pending'
