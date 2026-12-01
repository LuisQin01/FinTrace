#!/usr/bin/env python3
"""Offline candidate review handoff. Standard library only; never promotes data."""
from __future__ import annotations

import argparse
from datetime import datetime
import re
import unicodedata
import hashlib
import html
import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
JSONL = ('entities.jsonl', 'reports.jsonl', 'evidence.jsonl', 'assertions.jsonl')
SCHEMA = 'candidate-review-1'


def read_json(text):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f'重复JSON键：{key}')
            obj[key] = value
        return obj

    def invalid(value):
        raise ValueError(f'非法JSON值：{value}')

    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid)


def load_package(root):
    root = Path(root).resolve()
    raw = {name: local_path(root, name).read_bytes() for name in ('manifest.json', *JSONL)}
    manifest = read_json(raw['manifest.json'])
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in raw.items()}
    if manifest.get('dataset_kind') != 'candidate':
        raise ValueError('源包必须为 candidate')
    if manifest.get('files') != {name: hashes[name] for name in JSONL}:
        raise ValueError('源包 manifest 与四JSONL校验值不一致')
    package = {'root': root, 'manifest': manifest, 'sha256': hashes}
    seen = set()
    for name in JSONL:
        records = [read_json(line) for line in raw[name].decode('utf-8').splitlines() if line.strip()]
        for item in records:
            if not isinstance(item, dict) or not meaningful(item.get('id')):
                raise ValueError(f'源包 {name} 缺少有效ID')
            if item['id'] in seen:
                raise ValueError(f'源包重复ID：{item["id"]}')
            seen.add(item['id'])
            if item.get('snapshot_id') != manifest['snapshot_id']:
                raise ValueError(f'源包跨快照记录：{item["id"]}')
        package[Path(name).stem] = records
    entities = {r['id'] for r in package['entities']}
    reports = {r['id']: r for r in package['reports']}
    evidence = {r['id']: r for r in package['evidence']}
    texts = {}
    for report in reports.values():
        if report['reporting_period'] != manifest['reporting_period']:
            raise ValueError('源包报告期不一致')
        pdf = local_path(root, report['local_path'])
        if hashlib.sha256(pdf.read_bytes()).hexdigest() != report['sha256']:
            raise ValueError(f'源包PDF SHA-256不匹配：{report["id"]}')
        texts[report['id']] = local_path(root, report['normalized_text_path']).read_text(encoding='utf-8')
    for item in evidence.values():
        if item['report_id'] not in reports:
            raise ValueError(f'源包证据报告不存在：{item["id"]}')
        locator = read_json(item['locator_json'])
        if locator['pdf_page_index'] != item['pdf_page_index']:
            raise ValueError('源包证据页码与定位不一致')
        text = texts[item['report_id']]
        spans = [dict(locator, quote=item['quote']), *locator.get('context_spans', [])]
        for span in spans:
            start, end, page = span['text_start'], span['text_end'], span['pdf_page_index']
            if (type(start) is not int or type(end) is not int or type(page) is not int
                    or start < 0 or end <= start or end > len(text) or page < 1):
                raise ValueError('源包证据或上下文区间不合法')
            if (text[start:end] != span['quote'] or text.count('\f', 0, start) + 1 != page
                    or '\f' in text[start:end]):
                raise ValueError(f'源包证据／上下文／物理页不匹配：{item["id"]}')
    if not package['assertions']:
        raise ValueError('源包没有候选断言')
    for item in package['assertions']:
        if (item['review_status'] != 'candidate' or item.get('reviewer') is not None
                or item.get('reviewed_at') is not None):
            raise ValueError('源包断言必须为尚未人工审核的candidate')
        if item['subject_id'] not in entities or item['object_id'] not in entities:
            raise ValueError('源包断言实体不存在')
        ids = item['evidence_ids']
        if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)):
            raise ValueError('源包断言证据ID缺失或重复')
        for eid in ids:
            if eid not in evidence or evidence[eid]['report_id'] != item['observed_in_report_id']:
                raise ValueError('源包断言证据不存在或报告不一致')
    return package


def initial_decisions(package):
    return {'schema_version': SCHEMA,
            'source': {'snapshot_id': package['manifest']['snapshot_id'], 'sha256': package['sha256']},
            'exported_at': None,
            'decisions': [{'assertion_id': a['id'], 'status': 'pending', 'reviewer': None,
                           'reviewed_at': None, 'note': ''} for a in package['assertions']],
            'usage_basis': [{'report_id': r['id'], 'basis': '', 'scope': '', 'reference': '',
                             'reviewer': None, 'reviewed_at': None} for r in package['reports']]}


def meaningful(value):
    if not isinstance(value, str):
        return False
    value = ''.join(c for c in value if not unicodedata.category(c).startswith('C')
                    and c not in '\u115f\u1160\u3164\uffa0').strip()
    return (any(c.isalnum() for c in value) and value.casefold() not in
            {'null', 'none', 'n/a', 'na', 'unknown', 'pending', 'todo', 'tbd',
             '待填', '待填写', '匿名', '未知', '未审核'})


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)', value):
        raise ValueError('时间必须为带时区的ISO 8601时间（含秒）')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if result.utcoffset() is None:
            raise ValueError()
        return result
    except ValueError as exc:
        raise ValueError('时间不合法') from exc


def validate_decisions(package, state):
    errors, incomplete = [], []

    def shape(value, keys, label):
        if not isinstance(value, dict) or set(value) != set(keys):
            errors.append(f'{label}：字段缺失、多余或结构不合法')
            return False
        return True

    def stamp(item, label):
        if not meaningful(item['reviewer']):
            errors.append(f'{label}：reviewer 必须为真实可追溯审核者，不能伪空或占位')
        try:
            when = timestamp(item['reviewed_at'])
            if exported and when > exported:
                errors.append(f'{label}：审核时间晚于导出时间')
        except ValueError as exc:
            errors.append(f'{label}：{exc}')

    def rows(name, id_field, expected, fields):
        items = state.get(name)
        if not isinstance(items, list):
            errors.append(f'{name}：必须是数组')
            return []
        seen, result = set(), []
        for item in items:
            if not shape(item, fields, name):
                continue
            identifier = item[id_field]
            if not isinstance(identifier, str) or identifier not in expected:
                errors.append(f'{name}：未知ID {identifier!r}')
                continue
            if identifier in seen:
                errors.append(f'{name}：重复ID {identifier}')
                continue
            seen.add(identifier)
            result.append(item)
        for missing in sorted(expected - seen):
            errors.append(f'{name}：遗漏ID {missing}')
        return result

    if not shape(state, ('schema_version', 'source', 'exported_at', 'decisions', 'usage_basis'), '决策文件'):
        return {'valid': False, 'complete': False, 'errors': errors, 'incomplete': incomplete}
    if state['schema_version'] != SCHEMA:
        errors.append('决策schema_version不支持')
    if state['source'] != initial_decisions(package)['source']:
        errors.append('源包绑定不匹配：snapshot_id、manifest或四JSONL的SHA-256已变更／缺失，必须重新审核')
    exported = None
    if state['exported_at'] is None:
        incomplete.append('exported_at：尚未由审核页下载保存')
    else:
        try:
            exported = timestamp(state['exported_at'])
        except ValueError as exc:
            errors.append(f'exported_at：{exc}')
    assertions = {a['id']: a for a in package['assertions']}
    decisions = rows('decisions', 'assertion_id', set(assertions),
                     ('assertion_id', 'status', 'reviewer', 'reviewed_at', 'note'))
    for item in decisions:
        label = item['assertion_id']
        status = item['status']
        if not isinstance(item['note'], str):
            errors.append(f'{label}：note 必须为文本')
        if status not in ('pending', 'accepted', 'rejected'):
            errors.append(f'{label}：不合法状态 {status!r}')
        elif status == 'pending':
            incomplete.append(f'{label}：pending 待人工逐项审核')
            if item['reviewer'] is not None or item['reviewed_at'] is not None:
                errors.append(f'{label}：pending 的审核者和时间必须为 null')
        else:
            stamp(item, label)
            if status == 'rejected' and not meaningful(item['note']):
                errors.append(f'{label}：拒绝必须填写理由')
            if assertions[label].get('conflict_group_id') and not meaningful(item['note']):
                errors.append(f'{label}：冲突项必须填写处理依据')
    usage = rows('usage_basis', 'report_id', {r['id'] for r in package['reports']},
                 ('report_id', 'basis', 'scope', 'reference', 'reviewer', 'reviewed_at'))
    for item in usage:
        label = item['report_id']
        for field in ('basis', 'scope', 'reference'):
            if not isinstance(item[field], str):
                errors.append(f'{label}：使用依据 {field} 必须为文本')
            elif not meaningful(item[field]):
                incomplete.append(f'{label}：使用依据 {field} 待填写')
        if item['reviewer'] is None and item['reviewed_at'] is None:
            incomplete.append(f'{label}：使用依据尚未由人工记录审核者和时间')
        else:
            stamp(item, f'{label} 使用依据')
    return {'valid': not errors, 'complete': not errors and not incomplete,
            'errors': errors, 'incomplete': incomplete}


def escape(value):
    return html.escape('未填' if value is None else str(value), quote=True)


def local_path(root, relative):
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root):
        raise ValueError('本地路径越出候选包')
    return path


def pdf_links(report, page, root, output):
    path = local_path(root, report['local_path'])
    relative = quote(os.path.relpath(path, output.parent), safe='/') + f'#page={page}'
    absolute = path.as_uri() + f'#page={page}'
    return (f'<a href="{escape(relative)}" target="_blank" rel="noopener">本地PDF物理页 {page}</a> '
            f'<a href="{escape(absolute)}" target="_blank" rel="noopener">绝对文件链接</a>')


def render_html(package, output, state):
    # Control positions follow source order, even when an imported JSON is reordered.
    decisions = {d['assertion_id']: d for d in state['decisions']}
    usage = {u['report_id']: u for u in state['usage_basis']}
    state = dict(state, decisions=[decisions[a['id']] for a in package['assertions']],
                 usage_basis=[usage[r['id']] for r in package['reports']])
    reports = {r['id']: r for r in package['reports']}
    entities = {r['id']: r for r in package['entities']}
    evidence = {r['id']: r for r in package['evidence']}
    root = package['root']

    def source(report):
        url = report['source_url']
        if urlsplit(url).scheme not in ('https', 'http') or not urlsplit(url).netloc:
            raise ValueError('官方来源必须为HTTP(S)链接')
        return (f'<p>报告：{escape(report["title"])} · 发布者：{escape(report["publisher"])} · '
                f'报告期：{escape(report["reporting_period"])}</p>'
                f'<p><a href="{escape(url)}" target="_blank" rel="noopener noreferrer">官方来源</a> '
                f'<code>{escape(url)}</code></p><p>PDF SHA-256：<code>{escape(report["sha256"])}</code></p>'
                f'<p>资料权利说明：{escape(report["source_rights_note"])}</p>')

    def evidence_html(ev):
        report = reports[ev['report_id']]
        locator = read_json(ev['locator_json'])
        parts = [f'<section class="evidence"><h4>精确证据 {escape(ev["id"])}</h4>', source(report),
                 f'<p>PDF物理页 {escape(ev["pdf_page_index"])}；印刷页 {escape(ev.get("print_page_label"))}；'
                 f'全文字符区间 [{escape(locator.get("text_start"))}, {escape(locator.get("text_end"))})；'
                 f'摘录匹配状态 {escape(ev["quote_match_status"])}</p>',
                 pdf_links(report, ev['pdf_page_index'], root, output), f'<blockquote>{escape(ev["quote"])}</blockquote>']
        for context in locator.get('context_spans', []):
            parts.extend([f'<p>上下文 {escape(context["role"])}；全文字符区间 '
                          f'[{escape(context["text_start"])}, {escape(context["text_end"])})</p>',
                          pdf_links(report, context['pdf_page_index'], root, output),
                          f'<blockquote>{escape(context["quote"])}</blockquote>'])
        parts.append(f'<details><summary>完整定位信息（列名、单位、脚注等）</summary><pre>{escape(json.dumps(locator, ensure_ascii=False, indent=2))}</pre></details></section>')
        return ''.join(parts)

    parts = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             '<title>候选资料人工审核</title><style>',
             'body{font:16px/1.65 system-ui,sans-serif;max-width:1100px;margin:auto;padding:24px;background:#f6f7f9;color:#18212c}',
             'article,.usage,header{background:white;padding:24px;margin:20px 0;border:1px solid #ccd3dc;border-radius:8px}',
             'blockquote{white-space:pre-wrap;margin:12px 0;padding:12px 18px;border-left:4px solid #607d9c;background:#eef3f8}',
             'pre,code{white-space:pre-wrap;overflow-wrap:anywhere}a{color:#1256a1}button,input,textarea{font:inherit;padding:8px}',
             'button{margin:8px 8px 8px 0;cursor:pointer}textarea{display:block;width:95%;min-height:72px}',
             'label{display:block;margin-top:10px}.evidence{border-top:1px solid #ddd;margin-top:20px}.status{font-weight:bold}',
             '</style></head><body><header><h1>候选资料人工审核</h1>',
             f'<p>快照：{escape(package["manifest"]["snapshot_id"])}；{len(package["assertions"])} 条候选。</p>',
             '<p>逐项核对实体身份、方向、股份类别、报告期、原PDF及上下文。确认只保存审核意见；后续晋级另行处理。资料使用依据需独立填写。</p>',
             '<p>默认全部待审。点击某条确认或拒绝时，记录当前审核者和浏览器时钟的带时区时间。刷新会丢失未下载的内容，请及时下载草稿。</p>',
             '<label>真实审核者姓名或可追溯账号<input id="reviewer" autocomplete="off" placeholder="由实际审核者填写"></label>',
             '<button id="download" type="button">下载决策 JSON（含未完成草稿）</button>',
             '<p id="progress" aria-live="polite"></p><p id="message" role="status"></p>',
             '<noscript>请启用 JavaScript 才能记录逐项决策与下载。</noscript></header>']
    used = set()
    for index, assertion in enumerate(package['assertions']):
        subject, obj = entities[assertion['subject_id']], entities[assertion['object_id']]
        parts.extend([f'<article data-index="{index}" data-conflict="{str(bool(assertion.get("conflict_group_id"))).lower()}"><h2>{index + 1}. {escape(subject["canonical_name"])} → '
                      f'{escape(assertion["predicate"])} → {escape(obj["canonical_name"])}</h2>',
                      f'<p>断言 ID：<code>{escape(assertion["id"])}</code></p>',
                      f'<p>主体：{escape(subject["id"])} ({escape(subject["entity_type"])})；'
                      f'客体：{escape(obj["id"])} ({escape(obj["entity_type"])})</p>',
                      f'<p>资本比例（%）：{escape(assertion.get("equity_pct_decimal"))}；限定：{escape(assertion.get("qualifier_text"))}</p>',
                      f'<p>有效期：{escape(assertion.get("valid_from"))} / {escape(assertion.get("valid_to"))}；'
                      f'冲突组：{escape(assertion.get("conflict_group_id"))}</p>'])
        if assertion.get('conflict_group_id'):
            parts.append('<p><strong>存在原文差异：请同时核对页末补充证据，并在意见中说明处理依据。</strong></p>')
        for eid in assertion['evidence_ids']:
            used.add(eid)
            parts.append(evidence_html(evidence[eid]))
        parts.extend(['<label>审核意见（拒绝或冲突项必填）<textarea class="note"></textarea></label>',
                      '<button type="button" data-status="accepted">逐项确认</button>',
                      '<button type="button" data-status="rejected">逐项拒绝</button>',
                      '<button type="button" data-status="pending">撤回为待审</button>',
                      '<p class="status" aria-live="polite">pending · 待审核</p></article>'])
    parts.append('<section><h2>补充证据／原文差异（未绑定断言）</h2>')
    parts.extend(evidence_html(ev) for eid, ev in evidence.items() if eid not in used)
    parts.append('</section><section><h2>独立资料使用依据</h2><p>按报告填写使用范围、依据及可核对的出处；语义审核确认不会自动填写这些字段。</p>')
    for index, report in enumerate(package['reports']):
        parts.extend([f'<section class="usage" data-usage-index="{index}"><h3>{escape(report["title"])}</h3>', source(report),
                      '<label>使用依据<textarea class="basis"></textarea></label>',
                      '<label>使用范围<textarea class="scope"></textarea></label>',
                      '<label>许可文件／条款链接／其他依据出处<textarea class="reference"></textarea></label>',
                      '<button type="button" class="save-usage">记录本报告的使用依据</button>',
                      '<p class="status" aria-live="polite">待填写</p></section>'])
    parts.append('</section>')
    # JSON in a script element must escape < even though it is not JavaScript.
    encoded = json.dumps(state, ensure_ascii=True).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    parts.append(f'<script type="application/json" id="review-data">{encoded}</script>')
    parts.append('<script>' + JAVASCRIPT + '</script></body></html>')
    return ''.join(parts)


JAVASCRIPT = r'''
'use strict';
const state = JSON.parse(document.getElementById('review-data').textContent);
const message = document.getElementById('message');
function meaningful(value) {
  if (typeof value !== 'string') return false;
  value = value.replace(/[\p{C}\u115f\u1160\u3164\uffa0]/gu, '').trim();
  return /[\p{L}\p{N}]/u.test(value) &&
    !['null','none','n/a','na','unknown','pending','todo','tbd','待填','待填写','匿名','未知','未审核'].includes(value.trim().toLowerCase());
}
function reviewer() {
  const value = document.getElementById('reviewer').value.trim();
  if (!meaningful(value)) throw new Error('请填写真实、可追溯的审核者，不能为空或占位符。');
  return value;
}
function progress() {
  const pending = state.decisions.filter(d => d.status === 'pending').length;
  const usage = state.usage_basis.filter(u => !u.reviewed_at).length;
  document.getElementById('progress').textContent = `待审核 ${pending}/${state.decisions.length}；使用依据待填写 ${usage}/${state.usage_basis.length}。`;
}
for (const article of document.querySelectorAll('article[data-index]')) {
  const d = state.decisions[Number(article.dataset.index)];
  const note = article.querySelector('.note');
  const status = article.querySelector('.status');
  note.value = d.note;
  const show = () => { status.textContent = `${d.status} · ${d.reviewer || '待审核'} · ${d.reviewed_at || '未记录时间'}`; progress(); };
  note.addEventListener('input', () => {
    d.note = note.value; d.status = 'pending'; d.reviewer = null; d.reviewed_at = null; show();
  });
  for (const button of article.querySelectorAll('button[data-status]')) {
    button.addEventListener('click', () => {
      try {
        const next = button.dataset.status;
        if (next === 'pending') {
          d.status = 'pending'; d.reviewer = null; d.reviewed_at = null;
        } else {
          const who = reviewer();
          if (next === 'rejected' && !meaningful(note.value)) throw new Error('拒绝时请填写具体理由。');
          if (article.dataset.conflict === 'true' && !meaningful(note.value)) throw new Error('冲突项请填写处理依据。');
          d.status = next; d.reviewer = who; d.reviewed_at = new Date().toISOString();
        }
        d.note = note.value; message.textContent = '该项已记录，请下载保存。'; show();
      } catch (error) { message.textContent = error.message; }
    });
  }
  show();
}
for (const section of document.querySelectorAll('[data-usage-index]')) {
  const u = state.usage_basis[Number(section.dataset.usageIndex)];
  const status = section.querySelector('.status');
  const show = () => { status.textContent = u.reviewed_at ? `${u.reviewer} · ${u.reviewed_at}` : '待填写／未记录'; progress(); };
  for (const key of ['basis','scope','reference']) {
    const input = section.querySelector('.' + key); input.value = u[key];
    input.addEventListener('input', () => { u[key] = input.value; u.reviewer = null; u.reviewed_at = null; show(); });
  }
  section.querySelector('.save-usage').addEventListener('click', () => {
    try {
      const who = reviewer();
      if (!['basis','scope','reference'].every(key => meaningful(u[key]))) throw new Error('请完整填写使用依据、范围和出处。');
      u.reviewer = who; u.reviewed_at = new Date().toISOString(); show();
      message.textContent = '使用依据已单独记录，请下载保存。';
    } catch (error) { message.textContent = error.message; }
  });
  show();
}
document.getElementById('download').addEventListener('click', () => {
  state.exported_at = new Date().toISOString();
  const url = URL.createObjectURL(new Blob([JSON.stringify(state, null, 2)], {type:'application/json'}));
  const link = document.createElement('a'); link.href = url; link.download = 'candidate-review-decisions.json';
  document.body.appendChild(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  message.textContent = '已请求浏览器下载，请确认文件已保存；未完成项仍保留 pending。';
});
progress();
'''


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    generate = sub.add_parser('generate', help='生成本地静态审核HTML')
    generate.add_argument('--package', type=Path, default=ROOT / 'data/candidates')
    generate.add_argument('--output', type=Path, default=ROOT / 'artifacts/review/index.html')
    generate.add_argument('--decisions', type=Path, help='从已验证的决策草稿继续；时间保持原值')
    validate = sub.add_parser('validate', help='校验决策，仅输出错误和未完成清单')
    validate.add_argument('--package', type=Path, default=ROOT / 'data/candidates')
    validate.add_argument('--decisions', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        package = load_package(args.package)
        state = initial_decisions(package)
        if args.decisions:
            state = read_json(args.decisions.read_text(encoding='utf-8'))
            report = validate_decisions(package, state)
            if args.command == 'validate' or not report['valid']:
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 2 if not report['valid'] else (0 if report['complete'] else 1)
        output = args.output.resolve()
        if output.is_relative_to(package['root']) or output.suffix != '.html':
            raise ValueError('输出必须是候选包外的 .html 文件')
        document = render_html(package, output, state)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(document, encoding='utf-8')
        print(json.dumps({'html': str(output), 'file_url': output.as_uri(), 'assertions': len(package['assertions'])}, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({'valid': False, 'errors': [str(exc)], 'incomplete': []}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
