#!/usr/bin/env python3
"""Offline, human-only evaluation review. No model, service, or candidate data access."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import html
import json
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

if __package__:
    from .review_candidates import meaningful, read_json, timestamp
else:
    from review_candidates import meaningful, read_json, timestamp

SCHEMA = 'evaluation-review-1'
STATES = {'answer': ('pending', 'correct', 'incorrect', 'unjudgeable'),
          'claims': ('pending', 'supported', 'unsupported', 'unjudgeable'),
          'citations': ('pending', 'valid', 'invalid', 'unjudgeable')}


def result_for(record):
    run = record['run']
    return run.get('result') or run.get('partial_result') or {}


def citation_ids(record):
    result = result_for(record)
    return list(dict.fromkeys([e['id'] for e in result.get('evidence', [])] +
                              [eid for c in result.get('claims', []) for eid in c.get('evidence_ids', [])]))


def load_evaluation(path):
    raw = Path(path).read_bytes()
    records = [read_json(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
    if not records:
        raise ValueError('评测 JSONL 不能为空')
    case_ids, run_ids = set(), set()
    for line, record in enumerate(records, 1):
        label = f'记录 {line}'
        if not isinstance(record, dict):
            raise ValueError(f'{label}: 必须为对象')
        case, run = record.get('input'), record.get('run')
        cid = record.get('case_id')
        if not meaningful(cid) or not isinstance(case, dict) or not isinstance(run, dict):
            raise ValueError(f'{label}: 缺少有效 case_id、input 或 run')
        rid = run.get('run_id')
        if not meaningful(rid) or cid in case_ids or rid in run_ids:
            raise ValueError(f'{label}: 重复或无效 case_id/run_id')
        case_ids.add(cid)
        run_ids.add(rid)
        if case.get('case_id') != cid or not meaningful(case.get('question')) or run.get('question') != case['question']:
            raise ValueError(f'{label}: input/run 问题或 case_id 不一致')
        if run.get('status') not in ('completed', 'failed', 'cancelled', 'interrupted', 'queued', 'running', 'cancelling'):
            raise ValueError(f'{label}: 未知运行状态')
        if run.get('mode') not in ('fixture', 'fixture_model', 'live'):
            raise ValueError(f'{label}: 未知运行模式')
        if run['status'] == 'completed' and not isinstance(run.get('result'), dict):
            raise ValueError(f'{label}: completed 缺少 result')
        for key in ('result', 'partial_result'):
            result = run.get(key)
            if result is None:
                continue
            if not isinstance(result, dict):
                raise ValueError(f'{label}: {key} 必须为对象或 null')
            for field in ('run_id', 'question', 'mode'):
                if field in result and result[field] != run[field]:
                    raise ValueError(f'{label}: {key}.{field} 不一致')
            for field in ('claims', 'evidence', 'paths'):
                if not isinstance(result.get(field, []), list):
                    raise ValueError(f'{label}: {field} 必须为数组')
            for claim in result.get('claims', []):
                if not isinstance(claim, dict) or not isinstance(claim.get('text'), str):
                    raise ValueError(f'{label}: 非法 claim')
                for field in ('assertion_ids', 'evidence_ids'):
                    ids = claim.get(field, [])
                    if not isinstance(ids, list) or not all(meaningful(i) for i in ids):
                        raise ValueError(f'{label}: 非法 claim.{field}')
            evidence_ids = set()
            for evidence in result.get('evidence', []):
                eid = evidence.get('id') if isinstance(evidence, dict) else None
                if not meaningful(eid) or eid in evidence_ids:
                    raise ValueError(f'{label}: 无效或重复 evidence ID')
                evidence_ids.add(eid)
    return {'sha256': hashlib.sha256(raw).hexdigest(), 'records': records}


def pending():
    return dict(status='pending', reviewer=None, reviewed_at=None, note='')


def initial_decisions(source):
    return dict(schema_version=SCHEMA, source=dict(sha256=source['sha256'], cases=[
        dict(case_id=r['case_id'], run_id=r['run']['run_id']) for r in source['records']]),
        exported_at=None, decisions=[dict(case_id=r['case_id'], run_id=r['run']['run_id'],
            answer=pending(), claims=[dict(claim_index=i, **pending())
                                     for i, _ in enumerate(result_for(r).get('claims', []))],
            citations=[dict(evidence_id=eid, **pending()) for eid in citation_ids(r)])
            for r in source['records']])


def human_name(value):
    if not isinstance(value, str):
        return False
    value = ''.join(c for c in unicodedata.normalize('NFKC', value)
                    if not unicodedata.category(c).startswith('C')
                    and c not in '\u115f\u1160\u3164\uffa0').strip()
    return meaningful(value) and value.casefold() not in {
        'ai', 'assistant', 'model', 'llm', 'chatgpt', 'claude', 'codex', 'hermes',
        'gpt', '人工智能', '模型', '机器人', '自动评分'}


def validate_decisions(source, state):
    errors, incomplete = [], []
    exported = None
    now = datetime.now(timezone.utc)

    def shape(value, keys, label):
        if not isinstance(value, dict) or set(value) != set(keys):
            errors.append(f'{label}: 字段缺失、多余或结构不合法')
            return False
        return True

    def rows(items, key, expected, fields, label):
        if not isinstance(items, list):
            errors.append(f'{label}: 必须为数组')
            return []
        seen, accepted = set(), []
        for item in items:
            if not shape(item, fields, label):
                continue
            identifier = item[key]
            kind = int if key == 'claim_index' else str
            if type(identifier) is not kind or identifier not in expected:
                errors.append(f'{label}: 未知ID／索引 {identifier!r}')
            elif identifier in seen:
                errors.append(f'{label}: 重复ID／索引 {identifier!r}')
            else:
                seen.add(identifier)
                accepted.append(item)
        for identifier in expected - seen:
            errors.append(f'{label}: 遗漏ID／索引 {identifier!r}')
        return accepted

    def judgment(item, group, label, not_before):
        status = item['status']
        if not isinstance(item['note'], str):
            errors.append(f'{label}: note 必须为文本')
        if status not in STATES[group]:
            errors.append(f'{label}: 非法状态 {status!r}')
            return
        if status == 'pending':
            incomplete.append(f'{label}: pending')
            if item['reviewer'] is not None or item['reviewed_at'] is not None:
                errors.append(f'{label}: pending 的审核人及时间必须为 null')
            return
        if not human_name(item['reviewer']):
            errors.append(f'{label}: 请使用真实可追溯的人工审核者，不能使用伪空、占位或 AI 名称')
        try:
            when = timestamp(item['reviewed_at'])
            if when > now or (exported and when > exported):
                errors.append(f'{label}: 审核时间在未来或晚于导出时间')
            if not_before and when < not_before:
                errors.append(f'{label}: 审核时间早于评测结果')
        except ValueError as exc:
            errors.append(f'{label}: {exc}')
        if status in ('incorrect', 'unsupported', 'invalid', 'unjudgeable') and not meaningful(item['note']):
            errors.append(f'{label}: 负面判定或无法判定必须填写理由')

    fields = ('status', 'reviewer', 'reviewed_at', 'note')
    expected_state = initial_decisions(source)
    if shape(state, ('schema_version', 'source', 'exported_at', 'decisions'), '评分文件'):
        if state['schema_version'] != SCHEMA:
            errors.append('schema_version 不支持')
        if state['source'] != expected_state['source']:
            errors.append('源文件绑定不匹配：SHA256 或 case_id/run_id 已变更')
        if state['exported_at'] is None:
            incomplete.append('exported_at: 尚未下载保存')
        else:
            try:
                exported = timestamp(state['exported_at'])
                if exported > now:
                    errors.append('导出时间不能在未来')
            except ValueError as exc:
                errors.append(f'exported_at: {exc}')
        originals = {r['case_id']: r for r in source['records']}
        decisions = rows(state['decisions'], 'case_id', set(originals),
                         ('case_id', 'run_id', 'answer', 'claims', 'citations'), 'decisions')
        for decision in decisions:
            cid = decision['case_id']
            original = originals[cid]
            bounds = []
            for value in (original['run'].get('created_at'), original['run'].get('updated_at'),
                          result_for(original).get('completed_at')):
                if value is not None:
                    try:
                        bounds.append(timestamp(value))
                    except ValueError as exc:
                        errors.append(f'{cid}: 原始运行时间不合法：{exc}')
            not_before = max(bounds, default=None)
            if decision['run_id'] != original['run']['run_id']:
                errors.append(f'{cid}: run_id 不匹配')
            if shape(decision['answer'], fields, f'{cid}/answer'):
                judgment(decision['answer'], 'answer', f'{cid}/answer', not_before)
            claims = rows(decision['claims'], 'claim_index',
                          set(range(len(result_for(original).get('claims', [])))),
                          ('claim_index', *fields), f'{cid}/claims')
            citations = rows(decision['citations'], 'evidence_id', set(citation_ids(original)),
                             ('evidence_id', *fields), f'{cid}/citations')
            for item in claims:
                judgment(item, 'claims', f'{cid}/claim/{item["claim_index"]}', not_before)
            for item in citations:
                judgment(item, 'citations', f'{cid}/citation/{item["evidence_id"]}', not_before)
                evidence = next((e for e in result_for(original).get('evidence', [])
                                 if e['id'] == item['evidence_id']), None)
                if item['status'] == 'valid' and (evidence is None or
                        type(evidence.get('pdf_page_index')) is not int or evidence['pdf_page_index'] < 1):
                    errors.append(f'{cid}: 不存在的引用或非法 PDF 物理页码不能判定 valid')
    report: dict = dict(valid=not errors, complete=not errors and not incomplete,
                  errors=errors, incomplete=incomplete, release_assessment='not_assessed',
                  coverage=None, metrics=None)
    if not errors:
        report.update(statistics(source, state))
    return report


def ratio(numerator, denominator):
    return dict(numerator=numerator, denominator=denominator,
                rate=numerator / denominator if denominator else None)


def metric(items, positive, negative):
    statuses = [item['status'] for item in items]
    n, d = statuses.count(positive), statuses.count(positive) + statuses.count(negative)
    return dict(**ratio(n, d), total=len(items), pending=statuses.count('pending'),
                unjudgeable=statuses.count('unjudgeable'), reviewed=len(items) - statuses.count('pending'))


def answerable(record):
    # Frozen input labels, never infer answerability from the model's own result.
    expected = record['input'].get('expected_outcome')
    if expected == 'supported':
        return True
    if expected in ('insufficient_evidence', 'needs_clarification', 'conflicting_evidence', 'unsupported'):
        return False
    return None


def statistics(source, state):
    decisions = {d['case_id']: d for d in state['decisions']}
    answers, claims, citations, eligible = [], [], [], []
    completed_cases, completed_answerable, failures = 0, 0, []
    for record in source['records']:
        decision = decisions[record['case_id']]
        units = [decision['answer'], *decision['claims'], *decision['citations']]
        completed_cases += all(item['status'] != 'pending' for item in units)
        answers.append(decision['answer'])
        claims.extend(decision['claims'])
        citations.extend(decision['citations'])
        if answerable(record) is True:
            eligible.append(decision['answer'])
            result = result_for(record)
            completed_answerable += (record['run']['status'] == 'completed' and
                                     result.get('outcome') == 'supported' and meaningful(result.get('answer')))
        negatives = [item for item in units if item['status'] in ('incorrect', 'unsupported', 'invalid')]
        if record['run']['status'] != 'completed' or negatives:
            failures.append(dict(case_id=record['case_id'], run_id=record['run']['run_id'],
                                 run_status=record['run']['status'], error=record['run'].get('error'),
                                 negative_judgments=negatives))
    units = answers + claims + citations
    return dict(coverage=dict(cases_total=len(answers), cases_complete=completed_cases,
                              answers_reviewed=sum(a['status'] != 'pending' for a in answers),
                              units_total=len(units), units_reviewed=sum(u['status'] != 'pending' for u in units)),
                metrics=dict(answer_correctness=metric(answers, 'correct', 'incorrect'),
                             answerable_correctness=metric(eligible, 'correct', 'incorrect'),
                             answerable_completion=ratio(completed_answerable, len(eligible)),
                             claim_support=metric(claims, 'supported', 'unsupported'),
                             citation_validity=metric(citations, 'valid', 'invalid')),
                answerability_unknown=[r['case_id'] for r in source['records'] if answerable(r) is None],
                failures=failures)


def escaped(value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2)
    return html.escape(value, quote=True)


def controls(case_index, group, item_index, title):
    labels = {'pending': '撤回待评', 'correct': '正确', 'incorrect': '错误',
              'unjudgeable': '无法判定', 'supported': '有来源支持', 'unsupported': '不支持',
              'valid': '引用与页码有效', 'invalid': '引用或页码无效'}
    return (f'<section class="judgment" data-case="{case_index}" data-group="{group}" data-item="{item_index}">'
            f'<h4>{escaped(title)}</h4><label>备注（错误、不支持、无效或无法判定必填）'
            '<textarea class="note"></textarea></label>' + ''.join(
                f'<button type="button" data-status="{status}">{labels[status]} · {status}</button>'
                for status in STATES[group]) +
            '<p class="status" aria-live="polite">pending · 未审核</p></section>')


def evidence_link(evidence):
    report = evidence.get('report') or {}
    url = report.get('source_url', '') if isinstance(report, dict) else ''
    if not isinstance(url, str):
        return ''
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ''
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return ''
    page = evidence.get('pdf_page_index')
    if type(page) is int and page > 0:
        parsed = parsed._replace(fragment=f'page={page}')
    return (f'<p><a href="{escaped(urlunsplit(parsed))}" target="_blank" rel="noopener noreferrer">'
            '人工打开原始来源并核对物理页（此操作需要来源可访问）</a></p>')


def render_html(source, state):
    parts = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
             '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
             'script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; connect-src \'none\'; '
             'img-src \'none\'; base-uri \'none\'; form-action \'none\'">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             '<title>FinTrace 离线人工评测</title><style>',
             'body{font:16px/1.6 system-ui;max-width:1100px;margin:auto;padding:24px;background:#f3f5f7;color:#18212c}',
             'article,header{background:white;border:1px solid #ccd3dc;padding:24px;margin:20px 0;border-radius:8px}',
             'pre,code{white-space:pre-wrap;overflow-wrap:anywhere}button,input,textarea{font:inherit;padding:8px}',
             'button{margin:6px;cursor:pointer}label{display:block}textarea{width:95%;min-height:60px}',
             '.judgment{border:1px solid #ccd3dc;padding:12px;margin:12px 0}h4{margin:6px 0}',
             '.status{font-weight:bold}a{color:#1256a1}</style></head><body>',
             '<header><h1>FinTrace 离线逐题人工评测</h1>',
             '<p>仅人工逐项记录。模型或 AI 不能代替人工评分；默认全 pending，无批量通过。</p>',
             '<p>虚构资料和合成软件测试不代表真实财报质量。指标仅报告数据，不自动判断发布达标。</p>',
             f'<p>原始 JSONL SHA256：<code>{source["sha256"]}</code></p>',
             '<label>审核人（由实际审核者填写真实姓名或可追溯账号）<input id="reviewer" autocomplete="off"></label>',
             '<p>点击某项判定时记录当前审核人与浏览器实际点击时间；修改备注会将该项撤回待评。</p>',
             '<button id="download" type="button">下载评分 JSON 草稿</button>',
             '<p>续审：将下载 JSON 交给 generate --decisions，校验后重新生成页面。刷新前请下载。</p>',
             '<p>完成覆盖数含无法判定；正确率、支持率、引用有效率的分母只含可判定项。'
             'pending / unjudgeable 单列，分母为零显示 N/A。可回答题以输入 expected_outcome=supported 定义。'
             '正常完成要求运行 completed、结果 supported 且回答非空；不等于人工正确。</p>',
             '<p id="progress" aria-live="polite"></p><p id="message" role="status"></p>',
             '<noscript>请启用 JavaScript 才能逐项判定并下载草稿。</noscript></header>']
    for index, record in enumerate(source['records']):
        result = result_for(record)
        parts.extend([f'<article><h2>{index + 1}. {escaped(record["input"]["question"])}</h2>',
                      f'<p>case_id：{escaped(record["case_id"])}；run_id：{escaped(record["run"]["run_id"])}</p>',
                      f'<p>模式：{escaped(record["run"]["mode"])}；运行状态：{escaped(record["run"]["status"])}；'
                      f'结果：{escaped(result.get("outcome"))}</p>',
                      f'<p>资料类型：{escaped(result.get("dataset_kind", record["input"].get("dataset_kind")))}；'
                      f'模型：{escaped(result.get("model"))}；模型执行：{escaped(result.get("model_execution"))}</p>',
                      f'<h3>回答</h3><pre>{escaped(result.get("answer", "无最终回答；请检查失败或部分结果"))}</pre>',
                      f'<h3>路径</h3><pre>{escaped(result.get("paths", []))}</pre>',
                      f'<h3>缺口、冲突、警告与失败</h3><pre>{escaped({key: result.get(key) for key in ("gaps", "conflicts", "warnings", "truncated")})}</pre>',
                      f'<pre>{escaped(record["run"].get("error"))}</pre>',
                      controls(index, 'answer', 0, '本题答案判定（核对预期、路径、缺口与冲突）'),
                      '<h3>逐声明 claims</h3>'])
        for ci, claim in enumerate(result.get('claims', [])):
            parts.extend([f'<pre>{escaped(claim)}</pre>', controls(index, 'claims', ci, f'claim_index={ci}（原始数组从 0 开始）')])
        if not result.get('claims'):
            parts.append('<p>无事实性声明：声明支持率 N/A，不作为满分。</p>')
        evidence = {e['id']: e for e in result.get('evidence', [])}
        parts.append('<h3>逐引用 evidence 与页码</h3>')
        for ei, eid in enumerate(citation_ids(record)):
            ev = evidence.get(eid)
            parts.extend([f'<pre>{escaped(ev if ev is not None else {"missing_evidence_id": eid})}</pre>',
                          evidence_link(ev) if ev else '',
                          controls(index, 'citations', ei, f'引用 {eid}：核对 ID、摘录、PDF 物理页与印刷页')])
        parts.extend(['<details><summary>原始输入、预期标签及完整 run（含部分结果）</summary>',
                      f'<pre>{escaped(record)}</pre></details></article>'])
    encoded = json.dumps(state, ensure_ascii=True).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    meta = [dict(answerable=answerable(r), completed=(r['run']['status'] == 'completed' and
                 result_for(r).get('outcome') == 'supported' and meaningful(result_for(r).get('answer'))))
            for r in source['records']]
    parts.append(f'<script type="application/json" id="review-data">{encoded}</script>')
    parts.append('<script>const caseMeta = ' + json.dumps(meta) + ';\n' + JAVASCRIPT + '</script></body></html>')
    return ''.join(parts)


JAVASCRIPT = r'''
'use strict';
const state = JSON.parse(document.getElementById('review-data').textContent);
const message = document.getElementById('message');
function meaningful(value) {
  if (typeof value !== 'string') return false;
  value = value.replace(/[\p{C}\u115f\u1160\u3164\uffa0]/gu, '').trim();
  return /[\p{L}\p{N}]/u.test(value) &&
    !['null','none','n/a','na','unknown','pending','todo','tbd','待填','待填写','匿名','未知','未审核'].includes(value.toLowerCase());
}
function humanName(value) {
  if (typeof value !== 'string') return false;
  value = value.normalize('NFKC').replace(/[\p{C}\u115f\u1160\u3164\uffa0]/gu, '').trim();
  return meaningful(value) && !['ai','assistant','model','llm','chatgpt','claude','codex','hermes','gpt',
    '人工智能','模型','机器人','自动评分'].includes(value.trim().toLowerCase());
}
function progress() {
  const answers = state.decisions.map(d => d.answer);
  const claims = state.decisions.flatMap(d => d.claims);
  const citations = state.decisions.flatMap(d => d.citations);
  const units = [...answers, ...claims, ...citations];
  const done = state.decisions.filter(d => [d.answer,...d.claims,...d.citations].every(u => u.status !== 'pending')).length;
  function metric(items, yes, no) {
    const n = items.filter(i => i.status === yes).length;
    const d = n + items.filter(i => i.status === no).length;
    const p = items.filter(i => i.status === 'pending').length;
    const u = items.filter(i => i.status === 'unjudgeable').length;
    return `${n}/${d}${d ? '' : ' (N/A)'}；总数 ${items.length}，pending ${p}，unjudgeable ${u}`;
  }
  const eligible = answers.filter((_, i) => caseMeta[i].answerable === true);
  const completed = caseMeta.filter(m => m.answerable === true && m.completed).length;
  const unknown = caseMeta.filter(m => m.answerable === null).length;
  document.getElementById('progress').textContent =
    `审核完成题目 ${done}/${answers.length}；已记录判定 ${units.filter(u => u.status !== 'pending').length}/${units.length}。\n` +
    `全题答案正确 ${metric(answers,'correct','incorrect')}。\n可回答题答案正确 ${metric(eligible,'correct','incorrect')}。\n` +
    `可回答题正常完成 ${completed}/${eligible.length}${eligible.length ? '' : ' (N/A)'}；可回答标签未知 ${unknown}。\n` +
    `声明支持 ${metric(claims,'supported','unsupported')}。\n引用有效 ${metric(citations,'valid','invalid')}。\n` +
    '仅为统计；未完成或无法判定不能据此宣称达标。下载后请使用 validate 严格校验。';
}
for (const section of document.querySelectorAll('.judgment')) {
  const d = state.decisions[Number(section.dataset.case)];
  const group = section.dataset.group;
  const item = group === 'answer' ? d.answer : d[group][Number(section.dataset.item)];
  const note = section.querySelector('.note');
  const status = section.querySelector('.status');
  note.value = item.note;
  const show = () => { status.textContent = `${item.status} · ${item.reviewer || '未审核'} · ${item.reviewed_at || '未记录时间'}`; progress(); };
  const reset = () => {item.status = 'pending'; item.reviewer = null; item.reviewed_at = null;};
  note.addEventListener('input', () => {
    item.note = note.value; reset(); state.exported_at = null; show();
  });
  for (const button of section.querySelectorAll('button[data-status]')) {
    button.addEventListener('click', () => {
      try {
        const next = button.dataset.status;
        if (next === 'pending') reset();
        else {
          const who = document.getElementById('reviewer').value.trim();
          if (!humanName(who)) throw new Error('请填写真实可追溯的人工审核者，不能使用占位或 AI 名称。');
          if (['incorrect','unsupported','invalid','unjudgeable'].includes(next) && !meaningful(note.value))
            throw new Error('请填写具体判定理由。');
          item.status = next; item.reviewer = who; item.reviewed_at = new Date().toISOString();
        }
        item.note = note.value; state.exported_at = null;
        message.textContent = '已记录该项。请下载评分 JSON 保存。'; show();
      } catch (error) {message.textContent = error.message;}
    });
  }
  show();
}
document.getElementById('download').addEventListener('click', () => {
  state.exported_at = new Date().toISOString();
  const url = URL.createObjectURL(new Blob([JSON.stringify(state, null, 2)], {type: 'application/json'}));
  const a = document.createElement('a'); a.href = url; a.download = 'evaluation-review-decisions.json';
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  message.textContent = '已请求下载；请确认浏览器保存成功。草稿仍保留待评项。';
});
progress();
'''


def canonical_state(source, state):
    """Resume by identifiers, never by an imported array's arbitrary order."""
    by_case = {d['case_id']: d for d in state['decisions']}
    ordered = []
    for record in source['records']:
        d = by_case[record['case_id']]
        claims = {c['claim_index']: c for c in d['claims']}
        citations = {c['evidence_id']: c for c in d['citations']}
        ordered.append(dict(d, claims=[claims[i] for i in range(len(claims))],
                            citations=[citations[eid] for eid in citation_ids(record)]))
    return dict(state, decisions=ordered)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('generate', 'validate'):
        cmd = sub.add_parser(command)
        cmd.add_argument('--input', type=Path, required=True)
        cmd.add_argument('--decisions', type=Path, required=command == 'validate')
        if command == 'generate':
            cmd.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        source = load_evaluation(args.input)
        state = initial_decisions(source)
        if args.decisions:
            state = read_json(args.decisions.read_text(encoding='utf-8'))
            report = validate_decisions(source, state)
            if args.command == 'validate' or not report['valid']:
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 2 if not report['valid'] else (0 if report['complete'] else 1)
        output = args.output.resolve()
        if output.suffix.lower() != '.html' or output == args.input.resolve() or (
                args.decisions and output == args.decisions.resolve()):
            raise ValueError('输出必须为独立 .html 文件，不能覆盖输入或评分 JSON')
        state = canonical_state(source, state)
        document = render_html(source, state)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(document, encoding='utf-8')
        print(json.dumps({'html': str(output), 'file_url': output.as_uri(),
                          'cases': len(source['records']), 'source_sha256': source['sha256']}, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps(dict(valid=False, complete=False, errors=[str(exc)], incomplete=[],
                              metrics=None, coverage=None, release_assessment='not_assessed'), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
