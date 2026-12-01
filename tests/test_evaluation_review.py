"""Only synthetic fictional evaluation records; never scores actual evaluations."""
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/review_evaluation.py'


def synthetic(case_id='synthetic-1', *, failed=False) -> dict:
    question = '纯合成测试（虚构）：甲与乙的关系？'
    evidence = {'id': 'synthetic-e1', 'report_id': 'synthetic-report',
                'quote': '纯合成摘录，不是财报事实。', 'pdf_page_index': 2,
                'print_page_label': '1', 'report': {'title': '纯合成报告',
                'source_url': 'https://invalid.example/synthetic.pdf'}}
    result = dict(run_id='run-' + case_id, question=question, mode='fixture_model',
                  dataset_kind='fixture', model='synthetic-no-model-called',
                  model_execution='synthetic', outcome='supported', answer='虚构甲持有虚构乙。',
                  paths=[{'entity_ids': ['fictional-a', 'fictional-b'], 'assertion_ids': ['synthetic-a1']}],
                  claims=[{'text': '纯合成声明', 'assertion_ids': ['synthetic-a1'], 'evidence_ids': ['synthetic-e1']}],
                  evidence=[evidence], warnings=['纯合成测试'], gaps=[], truncated=False)
    return dict(case_id=case_id, input=dict(case_id=case_id, question=question, expected_outcome='supported',
                dataset_kind='fixture'), run=dict(run_id='run-' + case_id, question=question,
                mode='fixture_model', status='failed' if failed else 'completed',
                result=None if failed else result,
                error={'code': 'synthetic_failure', 'message': '纯合成失败'} if failed else None),
                human_judgment=None, judged_by=None, note='纯合成软件测试，不作真实人工评分')


def write_source(tmp_path, records=None):
    path = tmp_path / 'synthetic.jsonl'
    path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in
                            (records if records is not None else [synthetic()])), encoding='utf-8')
    return path


def cli(*args):
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=ROOT,
                          env=env, text=True, capture_output=True)


def embedded(document):
    match = re.search(r'<script type="application/json" id="review-data">(.*?)</script>', document, re.S)
    assert match is not None
    return json.loads(match.group(1))


def module():
    return importlib.import_module('scripts.review_evaluation')


def test_generate_cli_defaults_pending_and_preserves_failure(tmp_path):
    source = write_source(tmp_path, [synthetic(), synthetic('synthetic-2', failed=True)])
    output = tmp_path / 'review.html'
    result = cli('generate', '--input', source, '--output', output)
    assert result.returncode == 0, result.stdout + result.stderr
    document = output.read_text()
    state = embedded(document)
    assert state['source']['sha256'] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert [(d['case_id'], d['run_id']) for d in state['decisions']] == [
        ('synthetic-1', 'run-synthetic-1'), ('synthetic-2', 'run-synthetic-2')]
    assert state['exported_at'] is None
    first = state['decisions'][0]
    assert first['answer'] == dict(status='pending', reviewer=None, reviewed_at=None, note='')
    assert first['claims'][0] == dict(claim_index=0, **first['answer'])
    assert first['citations'][0] == dict(evidence_id='synthetic-e1', **first['answer'])
    assert 'synthetic_failure' in document
    assert 'fictional-a' in document and '纯合成声明' in document and '纯合成摘录' in document
    assert 'fixture_model' in document and 'synthetic-no-model-called' in document
    assert '下载' in document and 'pending' in document


def synthetic_score(state):
    """Simulated test data only. This is not a human review or a real person's name."""
    state = copy.deepcopy(state)
    state['exported_at'] = '2020-01-02T03:05:00Z'
    for d in state['decisions']:
        for group, items in [('answer', [d['answer']]), ('claims', d['claims']), ('citations', d['citations'])]:
            for item in items:
                item.update(status={'answer': 'correct', 'claims': 'supported', 'citations': 'valid'}[group],
                            reviewer='SYNTHETIC-TEST-ACTOR', reviewed_at='2020-01-02T03:04:05Z',
                            note='纯合成评分测试；非真实审核')
    return state


def test_validate_draft_and_completed_scoring(tmp_path):
    m = module()
    source = m.load_evaluation(write_source(tmp_path))
    state = m.initial_decisions(source)
    draft = m.validate_decisions(source, state)
    assert draft['valid'] and not draft['complete']
    assert draft['metrics']['answer_correctness']['denominator'] == 0
    assert draft['metrics']['answer_correctness']['rate'] is None
    completed = m.validate_decisions(source, synthetic_score(state))
    assert completed['valid'] and completed['complete']
    assert completed['release_assessment'] == 'not_assessed'
    assert completed['coverage']['cases_complete'] == 1
    for key in ['answer_correctness', 'claim_support', 'citation_validity', 'answerable_correctness', 'answerable_completion']:
        assert completed['metrics'][key]['numerator'] == 1
        assert completed['metrics'][key]['denominator'] == 1


@pytest.mark.parametrize('mutation', [
    lambda s: s['source'].update(sha256='0' * 64),
    lambda s: s['decisions'].clear(),
    lambda s: s['decisions'].append(copy.deepcopy(s['decisions'][0])),
    lambda s: s['decisions'][0].update(case_id='unknown'),
    lambda s: s['decisions'][0].update(run_id='different-run'),
    lambda s: s['decisions'][0]['claims'].clear(),
    lambda s: s['decisions'][0]['claims'].append(copy.deepcopy(s['decisions'][0]['claims'][0])),
    lambda s: s['decisions'][0]['claims'][0].update(claim_index=99),
    lambda s: s['decisions'][0]['claims'][0].update(claim_index=False),
    lambda s: s['decisions'][0]['citations'].clear(),
    lambda s: s['decisions'][0]['citations'][0].update(evidence_id='unknown'),
    lambda s: s['decisions'][0]['answer'].update(status='supported'),
    lambda s: s['decisions'][0]['answer'].update(status=[]),
    lambda s: s['decisions'][0]['answer'].update(note=None),
    lambda s: s['decisions'][0]['answer'].update(reviewer='\u200b\u3164'),
    lambda s: s['decisions'][0]['answer'].update(reviewer=' tbd '),
    lambda s: s['decisions'][0]['answer'].update(reviewer='AI'),
    lambda s: s['decisions'][0]['answer'].update(reviewed_at='2020-01-02'),
    lambda s: s['decisions'][0]['answer'].update(reviewed_at='2020-02-31T03:04:05Z'),
    lambda s: s['decisions'][0]['answer'].update(reviewed_at='2020-01-02T03:06:00Z'),
    lambda s: s.update(exported_at='2999-01-02T03:05:00Z'),
    lambda s: s.update(unexpected=True),
    lambda s: s['decisions'][0]['answer'].update(status='pending'),
    lambda s: s['decisions'][0]['claims'][0].update(status='unjudgeable', note=''),
])
def test_rejects_invalid_scoring(tmp_path, mutation):
    m = module()
    source = m.load_evaluation(write_source(tmp_path))
    state = synthetic_score(m.initial_decisions(source))
    mutation(state)
    report = m.validate_decisions(source, state)
    assert not report['valid'], state
    assert not report['complete'] and report['metrics'] is None
    assert report['errors']


@pytest.mark.parametrize('records', [[], [synthetic(), synthetic()],
    [dict(synthetic(), case_id=' ')], [dict(synthetic(), input={})],
    [dict(synthetic(), run={})], [dict(synthetic(), run=None)],
])
def test_source_rejects_empty_or_ambiguous_identity(tmp_path, records):
    with pytest.raises(ValueError):
        module().load_evaluation(write_source(tmp_path, records))


def test_source_rejects_duplicate_run_and_conflicting_result_identity(tmp_path):
    m = module()
    one, two = synthetic(), synthetic('synthetic-2')
    two['run']['run_id'] = one['run']['run_id']
    with pytest.raises(ValueError):
        m.load_evaluation(write_source(tmp_path, [one, two]))
    one['run']['result']['run_id'] = 'unexpected-run'
    with pytest.raises(ValueError):
        m.load_evaluation(write_source(tmp_path, [one]))


def test_validate_cli_resume_reordered_and_reject_drift(tmp_path):
    m = module()
    path = write_source(tmp_path, [synthetic(), synthetic('synthetic-2')])
    source = m.load_evaluation(path)
    state = synthetic_score(m.initial_decisions(source))
    state['decisions'].reverse()
    decisions = tmp_path / 'synthetic-decisions.json'
    decisions.write_text(json.dumps(state))
    check = cli('validate', '--input', path, '--decisions', decisions)
    assert check.returncode == 0, check.stdout + check.stderr
    assert json.loads(check.stdout)['coverage']['cases_complete'] == 2
    output = tmp_path / 'resume.html'
    resumed = cli('generate', '--input', path, '--output', output, '--decisions', decisions)
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    restored = embedded(output.read_text())
    assert restored['decisions'][0]['case_id'] == 'synthetic-1'
    assert restored['decisions'][0]['answer']['reviewed_at'] == '2020-01-02T03:04:05Z'
    path.write_bytes(path.read_bytes() + b'\n')
    drift = cli('validate', '--input', path, '--decisions', decisions)
    assert drift.returncode == 2
    assert json.loads(drift.stdout)['metrics'] is None


def test_cli_pending_and_invalid_json(tmp_path):
    m = module()
    path = write_source(tmp_path)
    state = m.initial_decisions(m.load_evaluation(path))
    decisions = tmp_path / 'synthetic-draft.json'
    decisions.write_text(json.dumps(state))
    check = cli('validate', '--input', path, '--decisions', decisions)
    assert check.returncode == 1
    assert json.loads(check.stdout)['valid']
    decisions.write_text('{"schema_version":1,"schema_version":2}')
    check = cli('validate', '--input', path, '--decisions', decisions)
    assert check.returncode == 2
    assert '重复JSON键' in json.loads(check.stdout)['errors'][0]


def test_partial_failure_and_missing_reference_remain_reviewable(tmp_path):
    m = module()
    record = synthetic()
    record['run']['partial_result'] = record['run'].pop('result')
    record['run']['status'] = 'failed'
    record['run']['partial_result']['claims'][0]['evidence_ids'].append('missing-evidence')
    source = m.load_evaluation(write_source(tmp_path, [record]))
    state = m.initial_decisions(source)
    assert [c['evidence_id'] for c in state['decisions'][0]['citations']] == ['synthetic-e1', 'missing-evidence']
    assert len(state['decisions'][0]['claims']) == 1
    scored = synthetic_score(state)
    report = m.validate_decisions(source, scored)
    assert not report['valid']  # A nonexistent reference cannot be marked valid.
    scored['decisions'][0]['citations'][-1].update(status='invalid')
    report = m.validate_decisions(source, scored)
    assert report['valid']
    assert report['metrics']['answerable_completion']['numerator'] == 0


def test_zero_claims_unjudgeable_and_refusals_do_not_pass(tmp_path):
    m = module()
    record = synthetic()
    record['run']['result'].update(claims=[], evidence=[], outcome='insufficient_evidence')
    source = m.load_evaluation(write_source(tmp_path, [record]))
    scored = synthetic_score(m.initial_decisions(source))
    scored['decisions'][0]['answer']['status'] = 'unjudgeable'
    report = m.validate_decisions(source, scored)
    assert report['valid'] and report['complete']
    assert report['release_assessment'] == 'not_assessed'
    for key in ['answer_correctness', 'answerable_correctness', 'claim_support', 'citation_validity']:
        assert report['metrics'][key]['rate'] is None
    assert report['metrics']['answerable_completion'] == dict(numerator=0, denominator=1, rate=0.0)


def test_mixed_metrics_keep_pending_and_unjudgeable_visible(tmp_path):
    m = module()
    records = [synthetic('synthetic-' + str(i)) for i in range(4)]
    records[3]['input'].pop('expected_outcome')
    source = m.load_evaluation(write_source(tmp_path, records))
    state = synthetic_score(m.initial_decisions(source))
    state['decisions'][1]['answer']['status'] = 'incorrect'
    state['decisions'][1]['claims'][0]['status'] = 'unsupported'
    state['decisions'][1]['citations'][0]['status'] = 'invalid'
    state['decisions'][2]['answer']['status'] = 'unjudgeable'
    state['decisions'][3]['answer'] = m.pending()
    report = m.validate_decisions(source, state)
    assert report['valid'] and not report['complete']
    assert report['metrics']['answer_correctness'] == dict(numerator=1, denominator=2, rate=0.5,
                                                         total=4, pending=1, unjudgeable=1, reviewed=3)
    assert report['metrics']['claim_support']['numerator'] == 3
    assert report['metrics']['claim_support']['denominator'] == 4
    assert report['coverage']['cases_complete'] == 3
    assert report['answerability_unknown'] == ['synthetic-3']
    assert report['failures'][0]['case_id'] == 'synthetic-1'


def test_duplicate_json_nonfinite_and_source_shapes_rejected(tmp_path):
    m = module()
    path = tmp_path / 'bad.jsonl'
    for text in ['{"case_id":"x","case_id":"y"}', 'NaN', '[]']:
        path.write_text(text)
        with pytest.raises(ValueError):
            m.load_evaluation(path)
    record = synthetic()
    record['run']['result']['evidence'].append(copy.deepcopy(record['run']['result']['evidence'][0]))
    with pytest.raises(ValueError):
        m.load_evaluation(write_source(tmp_path, [record]))


def test_generate_cannot_overwrite_source_or_decisions(tmp_path):
    path = write_source(tmp_path)
    original = path.read_bytes()
    check = cli('generate', '--input', path, '--output', path)
    assert check.returncode == 2
    assert path.read_bytes() == original


def test_html_interactions_click_timestamp_download_and_note_reset(tmp_path):
    path = write_source(tmp_path)
    output = tmp_path / 'review.html'
    assert cli('generate', '--input', path, '--output', output).returncode == 0
    document = output.read_text()
    controls = re.findall(r'<section class="judgment" data-case="(\d+)" data-group="(\w+)" data-item="(\d+)">(.*?)</section>', document, re.S)
    assert len(controls) == 3
    scripts = re.findall(r'<script>(.*?)</script>', document, re.S)
    assert len(scripts) == 1
    harness = r'''
const vm = require('node:vm');
const fs = require('node:fs');
const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
const assert = require('node:assert/strict');
class Element {
  constructor() { this.value = ''; this.textContent = ''; this.handlers = {}; this.dataset = {}; }
  addEventListener(event, cb) { this.handlers[event] = cb; }
  click() { if (this.handlers.click) this.handlers.click(); }
  remove() {}
}
const elements = Object.fromEntries(['review-data','reviewer','message','progress','download'].map(id => [id, new Element()]));
elements['review-data'].textContent = JSON.stringify(payload.state);
const controls = payload.controls.map(([ci, group, ii, text]) => {
  const element = new Element(); element.dataset = {case: ci, group, item: ii};
  element.note = new Element(); element.status = new Element();
  element.buttons = [...text.matchAll(/data-status="([^"]+)"/g)].map(m => {
    const button = new Element(); button.dataset = {status: m[1]}; return button;
  });
  element.querySelector = selector => selector === '.note' ? element.note : element.status;
  element.querySelectorAll = () => element.buttons;
  return element;
});
let blob, downloadName;
const document = {getElementById: id => elements[id], querySelectorAll: () => controls,
  createElement: () => {const a = new Element(); a.click = () => {downloadName = a.download;}; return a;},
  body: {appendChild() {}}};
const context = vm.createContext({document, Date, Blob, console, setTimeout: cb => cb(),
  URL: {createObjectURL: b => {blob = b; return 'blob:synthetic';}, revokeObjectURL() {}}});
vm.runInContext(payload.script, context);
const first = controls[0];
const click = status => first.buttons.find(b => b.dataset.status === status).click();
(async () => {
  // A download cannot manufacture an audit stamp or a human judgment.
  elements.download.click();
  let draft = JSON.parse(await blob.text());
  assert.equal(draft.decisions[0].answer.status, 'pending');
  assert.equal(draft.decisions[0].answer.reviewed_at, null);
  click('correct');
  assert.match(elements.message.textContent, /审核/);
  elements.reviewer.value = '\u200b\u3164'; click('correct');
  elements.download.click();
  assert.equal(JSON.parse(await blob.text()).decisions[0].answer.status, 'pending');
  elements.reviewer.value = 'SYNTHETIC-TEST-ACTOR';
  const before = Date.now(); click('correct'); const after = Date.now();
  elements.download.click(); draft = JSON.parse(await blob.text());
  let answer = draft.decisions[0].answer;
  assert.equal(answer.status, 'correct');
  assert.equal(answer.reviewer, 'SYNTHETIC-TEST-ACTOR');
  assert.ok(Date.parse(answer.reviewed_at) >= before && Date.parse(answer.reviewed_at) <= after);
  assert.equal(draft.decisions[0].claims[0].status, 'pending');
  assert.equal(draft.decisions[0].citations[0].status, 'pending');
  assert.equal(downloadName, 'evaluation-review-decisions.json');
  first.note.value = '纯合成修改备注'; first.note.handlers.input();
  elements.download.click(); draft = JSON.parse(await blob.text());
  answer = draft.decisions[0].answer;
  assert.equal(answer.status, 'pending'); assert.equal(answer.reviewed_at, null);
  assert.equal(answer.reviewer, null); assert.equal(answer.note, '纯合成修改备注');
  click('incorrect'); elements.download.click();
  assert.equal(JSON.parse(await blob.text()).decisions[0].answer.status, 'incorrect');
  click('pending'); elements.download.click();
  console.log(await blob.text());
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
    process = subprocess.run(['node', '-e', harness], input=json.dumps(dict(state=embedded(document),
                             controls=controls, script=scripts[0])), text=True, capture_output=True)
    assert process.returncode == 0, process.stderr
    state = json.loads(process.stdout)
    report = module().validate_decisions(module().load_evaluation(path), state)
    assert report['valid'] and not report['complete']


def test_html_escapes_source_and_draft_and_disables_unsafe_links(tmp_path):
    record = synthetic()
    attack = '</script><img src=x onerror=alert(1)>'
    record['run']['result']['answer'] = attack
    record['run']['result']['evidence'][0]['report']['source_url'] = 'javascript:alert(1)'
    path = write_source(tmp_path, [record])
    m = module()
    source = m.load_evaluation(path)
    state = m.initial_decisions(source)
    state['decisions'][0]['answer']['note'] = attack
    document = m.render_html(source, state)
    assert '<img' not in document and 'href="javascript:' not in document
    assert embedded(document)['decisions'][0]['answer']['note'] == attack
    assert 'connect-src' in document  # No automatic network or model requests.
    assert 'data-status="correct"' in document


@pytest.mark.parametrize('name', ['A\u200bI', 'ＣｈａｔＧＰＴ', 'Ｎ／Ａ'])
def test_rejects_disguised_placeholder_and_ai_names(tmp_path, name):
    m = module()
    source = m.load_evaluation(write_source(tmp_path))
    state = synthetic_score(m.initial_decisions(source))
    state['decisions'][0]['answer']['reviewer'] = name
    assert not m.validate_decisions(source, state)['valid']


@pytest.mark.parametrize('page', [None, 0, -1, True, '2'])
def test_invalid_page_cannot_be_marked_valid(tmp_path, page):
    m = module()
    record = synthetic()
    record['run']['result']['evidence'][0]['pdf_page_index'] = page
    source = m.load_evaluation(write_source(tmp_path, [record]))
    state = synthetic_score(m.initial_decisions(source))
    assert not m.validate_decisions(source, state)['valid']
    state['decisions'][0]['citations'][0]['status'] = 'invalid'
    assert m.validate_decisions(source, state)['valid']


def test_resume_uses_claim_indices_and_evidence_ids_not_array_order(tmp_path):
    m = module()
    record = synthetic()
    result = record['run']['result']
    result['claims'].append(dict(text='第二条纯合成声明', assertion_ids=[], evidence_ids=['synthetic-e2']))
    result['evidence'].append(dict(id='synthetic-e2', pdf_page_index=3, quote='纯合成第二页'))
    source = m.load_evaluation(write_source(tmp_path, [record]))
    state = synthetic_score(m.initial_decisions(source))
    d = state['decisions'][0]
    d['claims'][1]['status'] = 'unsupported'
    d['claims'].reverse()
    d['citations'][1]['status'] = 'invalid'
    d['citations'].reverse()
    assert m.validate_decisions(source, state)['valid']
    ordered = m.canonical_state(source, state)['decisions'][0]
    assert ordered['claims'][1]['claim_index'] == 1
    assert ordered['claims'][1]['status'] == 'unsupported'
    assert ordered['citations'][1]['evidence_id'] == 'synthetic-e2'
    assert ordered['citations'][1]['status'] == 'invalid'


def test_review_timestamp_cannot_predate_evaluation_result(tmp_path):
    m = module()
    record = synthetic()
    record['run']['created_at'] = '2020-01-02T03:04:30Z'
    record['run']['updated_at'] = '2020-01-02T03:04:40Z'
    record['run']['result']['completed_at'] = '2020-01-02T03:04:39Z'
    source = m.load_evaluation(write_source(tmp_path, [record]))
    state = synthetic_score(m.initial_decisions(source))
    report = m.validate_decisions(source, state)
    assert not report['valid']
    assert any('早于' in error for error in report['errors'])
