"""Permission handoff tests use explicitly synthetic decisions and sources."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import pytest

from test_reviewed_package import case, sha

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/review_permissions.py'


def tool(monkeypatch):
    assert SCRIPT.exists(), 'permission handoff tool is not implemented'
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location('permission_handoff_test', SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generate_binds_original_bytes_and_leaves_every_permission_unset(case, monkeypatch):
    module = tool(monkeypatch)
    draft = module.make_draft(case['root'], case['decisions'])
    assert draft['schema_version'] == 'reviewed-package-permissions-1'
    assert draft['source'] == case['state']['source']
    assert draft['decisions_sha256'] == sha(case['decisions'].read_bytes())
    assert draft['source_assets_sha256'] == case['permission']['source_assets_sha256']
    assert draft['reports'] == [{'report_id': 'r1', 'redistribution_allowed': None,
                                 'reviewer': None, 'reviewed_at': None, 'reference': ''}]
    assert module.validate_draft(case['root'], case['decisions'], draft) == {
        'valid': True, 'complete': False, 'errors': [], 'incomplete': ['r1：待实际权限负责人确认']}


def test_cli_generates_unset_form_and_validates_downloaded_draft(case):
    output = case['tmp'] / 'permissions.html'
    args = [sys.executable, str(SCRIPT)]
    common = ['--package', str(case['root']), '--decisions', str(case['decisions'])]
    generated = subprocess.run([*args, 'generate', *common, '--output', str(output)],
                               capture_output=True, text=True, timeout=20)
    assert generated.returncode == 0 and output.exists(), generated.stdout + generated.stderr
    text = output.read_text()
    match = re.search(r'<script type="application/json" id="permission-data">(.*?)</script>', text, re.S)
    assert match
    state = json.loads(match.group(1))
    assert state['reports'][0]['redistribution_allowed'] is None
    assert 'value="" selected' in text and '未决定' in text
    assert '下载权限 JSON' in text and '自动保存' in text
    draft_file = case['tmp'] / 'draft.json'
    draft_file.write_text(json.dumps(state))
    validated = subprocess.run([*args, 'validate', *common, '--permissions', str(draft_file)],
                               capture_output=True, text=True, timeout=20)
    assert validated.returncode == 1
    assert json.loads(validated.stdout)['valid'] and not json.loads(validated.stdout)['complete']


@pytest.mark.parametrize('allowed', [True, False])
def test_explicit_synthetic_permission_is_accepted_by_actual_packager(case, monkeypatch, allowed):
    module = tool(monkeypatch)
    draft = module.make_draft(case['root'], case['decisions'])
    draft['reports'] = [dict(case['permission']['reports'][0], redistribution_allowed=allowed)]
    assert module.validate_draft(case['root'], case['decisions'], draft)['complete']
    case['permissions'].write_text(json.dumps(draft))
    completed = subprocess.run([sys.executable, str(ROOT / 'scripts/prepare_reviewed_package.py'),
                               '--package', str(case['root']), '--decisions', str(case['decisions']),
                               '--permissions', str(case['permissions']), '--output', str(case['output']),
                               '--snapshot-id', 'synthetic-permission-reviewed'],
                              capture_output=True, text=True, timeout=20)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    report = json.loads((case['output'] / 'reports.jsonl').read_text().splitlines()[0])
    assert report['redistribution_allowed'] is allowed


@pytest.mark.parametrize('bad', [1, 'false', [], {}])
def test_permission_boolean_is_strict(case, monkeypatch, bad):
    module = tool(monkeypatch)
    draft = module.make_draft(case['root'], case['decisions'])
    draft['reports'][0]['redistribution_allowed'] = bad
    assert not module.validate_draft(case['root'], case['decisions'], draft)['valid']


@pytest.mark.parametrize('change', ['source', 'decisions_bytes', 'pdf', 'text', 'missing', 'duplicate',
                                   'unknown', 'extra', 'partial_signature', 'placeholder', 'timestamp'])
def test_stale_or_malformed_permissions_are_rejected(case, monkeypatch, change):
    module = tool(monkeypatch)
    draft = module.make_draft(case['root'], case['decisions'])
    draft['reports'] = [dict(case['permission']['reports'][0])]
    if change == 'source':
        draft['source']['snapshot_id'] = 'another-snapshot'
    elif change == 'decisions_bytes':
        case['decisions'].write_bytes(case['decisions'].read_bytes() + b'\n')
    elif change == 'pdf':
        (case['root'] / case['rows']['reports'][0]['local_path']).write_bytes(b'%PDF-CHANGED-SYNTHETIC')
    elif change == 'text':
        path = case['root'] / case['rows']['reports'][0]['normalized_text_path']
        path.write_text(path.read_text() + '\nnew synthetic appendix')
    elif change == 'missing':
        draft['reports'] = []
    elif change == 'duplicate':
        draft['reports'].append(dict(draft['reports'][0]))
    elif change == 'unknown':
        draft['reports'][0]['report_id'] = 'unknown'
    elif change == 'extra':
        draft['reports'][0]['automatic_approval'] = True
    elif change == 'partial_signature':
        draft['reports'][0]['reviewed_at'] = None
    elif change == 'placeholder':
        draft['reports'][0]['reviewer'] = 'TBD'
    elif change == 'timestamp':
        draft['reports'][0]['reviewed_at'] = '2026-11-30T01:00:00'
    assert not module.validate_draft(case['root'], case['decisions'], draft)['valid']


@pytest.mark.parametrize('status', ['pending', 'rejected'])
def test_no_form_before_semantic_review_or_without_any_acceptance(case, monkeypatch, status):
    module = tool(monkeypatch)
    for row in case['state']['decisions']:
        row['status'] = status
    case['decisions'].write_text(json.dumps(case['state']))
    output = case['tmp'] / 'must-not-exist.html'
    with pytest.raises(ValueError):
        module.generate(case['root'], case['decisions'], output)
    assert not output.exists()


def test_generate_does_not_overwrite_or_write_inside_candidate_package(case, monkeypatch):
    module = tool(monkeypatch)
    output = case['tmp'] / 'existing.html'
    output.write_text('keep me')
    with pytest.raises(ValueError, match='覆盖'):
        module.generate(case['root'], case['decisions'], output)
    assert output.read_text() == 'keep me'
    inside = case['root'] / 'permissions.html'
    with pytest.raises(ValueError, match='包外'):
        module.generate(case['root'], case['decisions'], inside)
    assert not inside.exists()


def test_generation_detects_mid_render_input_change(case, monkeypatch):
    module = tool(monkeypatch)
    original = module.render_html
    def changing_render(*args):
        document = original(*args)
        case['decisions'].write_bytes(case['decisions'].read_bytes() + b'\n')
        return document
    monkeypatch.setattr(module, 'render_html', changing_render)
    output = case['tmp'] / 'changed.html'
    with pytest.raises(ValueError, match='发生变化'):
        module.generate(case['root'], case['decisions'], output)
    assert not output.exists()


def test_saved_permission_draft_restores_without_turning_into_approval(case, monkeypatch):
    module = tool(monkeypatch)
    draft = module.make_draft(case['root'], case['decisions'])
    draft['reports'][0].update(reference='synthetic scope <script>alert(1)</script>', redistribution_allowed=False)
    path = case['tmp'] / 'incomplete.json'
    path.write_text(json.dumps(draft))
    output = case['tmp'] / 'restored.html'
    result = module.generate(case['root'], case['decisions'], output, path)
    assert not result['complete']
    assert '<script>alert(1)</script>' not in output.read_text()
    match = re.search(r'<script type="application/json" id="permission-data">(.*?)</script>', output.read_text(), re.S)
    assert match and json.loads(match.group(1)) == draft
