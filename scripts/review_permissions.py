#!/usr/bin/env python3
"""Offline, explicitly undecided permissions bound to completed review bytes."""
import argparse
import html
import json
from pathlib import Path
from urllib.parse import urlsplit

from prepare_reviewed_package import asset_hashes, digest, validate_permissions
from review_candidates import load_package, read_json, validate_decisions


def context(package_dir, decisions_path):
    package = load_package(package_dir)
    raw = Path(decisions_path).read_bytes()
    decisions = read_json(raw)
    validation = validate_decisions(package, decisions)
    if not validation['complete']:
        raise ValueError('请先完成并下载有效的逐项语义审核及资料使用依据')
    accepted = {row['assertion_id'] for row in decisions['decisions'] if row['status'] == 'accepted'}
    report_ids = {row['observed_in_report_id'] for row in package['assertions'] if row['id'] in accepted}
    if not report_ids:
        raise ValueError('没有 accepted 断言，不需要准备权限组包输入')
    assets = asset_hashes(package)
    draft = dict(schema_version='reviewed-package-permissions-1', source=decisions['source'],
                 decisions_sha256=digest(raw), source_assets_sha256=assets,
                 reports=[dict(report_id=report['id'], redistribution_allowed=None,
                               reviewer=None, reviewed_at=None, reference='')
                          for report in package['reports'] if report['id'] in report_ids])
    return package, raw, draft


def make_draft(package_dir, decisions_path):
    return context(package_dir, decisions_path)[2]


def validate_state(state, expected, raw):
    errors, incomplete = [], []
    try:
        if not isinstance(state, dict) or set(state) != set(expected):
            raise ValueError('权限文件字段缺失、多余或结构不合法')
        if any(state[key] != expected[key] for key in expected if key != 'reports'):
            raise ValueError('权限绑定不匹配：来源或原始决策文件已变更，须重新生成并确认')
        if not isinstance(state['reports'], list):
            raise ValueError('权限 reports 必须为数组')
        required = {r['report_id'] for r in expected['reports']}
        seen = set()
        fields = {'report_id', 'redistribution_allowed', 'reviewer', 'reviewed_at', 'reference'}
        for row in state['reports']:
            if not isinstance(row, dict) or set(row) != fields:
                raise ValueError('权限报告字段缺失、多余或结构不合法')
            rid = row['report_id']
            if not isinstance(rid, str) or rid not in required or rid in seen:
                raise ValueError('权限报告ID未知或重复')
            seen.add(rid)
            choice = row['redistribution_allowed']
            if choice is not None and type(choice) is not bool:
                raise ValueError('权限选择只能是 null、JSON true 或 false')
            if not isinstance(row['reference'], str):
                raise ValueError('权限依据必须为文本')
            if row['reviewer'] is None and row['reviewed_at'] is None:
                incomplete.append(f'{rid}：待实际权限负责人确认')
            else:
                validate_permissions(dict(state, reports=[row]), expected['source'], raw,
                                     expected['source_assets_sha256'], {rid})
        if seen != required:
            raise ValueError('权限遗漏保留报告')
    except (ValueError, TypeError, KeyError) as exc:
        errors.append(str(exc))
    return dict(valid=not errors, complete=not errors and not incomplete,
                errors=errors, incomplete=incomplete)


def validate_draft(package_dir, decisions_path, state):
    try:
        _, raw, expected = context(package_dir, decisions_path)
        return validate_state(state, expected, raw)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        return dict(valid=False, complete=False, errors=[str(exc)], incomplete=[])


JAVASCRIPT = r'''
'use strict';
const state = JSON.parse(document.getElementById('permission-data').textContent);
const message = document.getElementById('message');
function meaningful(value) {
  if (typeof value !== 'string') return false;
  value = value.replace(/[\p{C}\u115f\u1160\u3164\uffa0]/gu, '').trim();
  return /[\p{L}\p{N}]/u.test(value) &&
    !['null','none','n/a','na','unknown','pending','todo','tbd','待填','待填写','匿名','未知','未审核'].includes(value.toLowerCase());
}
function progress() {
  const pending = state.reports.filter(row => row.reviewed_at === null).length;
  document.getElementById('progress').textContent = `权限待确认 ${pending}/${state.reports.length}`;
}
for (const section of document.querySelectorAll('[data-report-index]')) {
  const row = state.reports[Number(section.dataset.reportIndex)];
  const choice = section.querySelector('select');
  const reference = section.querySelector('textarea');
  const status = section.querySelector('.status');
  choice.value = row.redistribution_allowed === null ? '' : String(row.redistribution_allowed);
  reference.value = row.reference;
  const show = () => {
    status.textContent = row.reviewed_at ? `已记录 · ${row.reviewer} · ${row.reviewed_at}` : '未确认';
    progress();
  };
  const changed = () => {
    row.redistribution_allowed = choice.value === '' ? null : choice.value === 'true';
    row.reference = reference.value;
    row.reviewer = null; row.reviewed_at = null; show();
  };
  choice.addEventListener('change', changed);
  reference.addEventListener('input', changed);
  section.querySelector('button').addEventListener('click', () => {
    try {
      const reviewer = document.getElementById('reviewer').value.trim();
      if (!meaningful(reviewer)) throw new Error('请填写实际权限负责人的姓名或可追溯账号。');
      if (!['true','false'].includes(choice.value)) throw new Error('请显式选择允许或不允许。');
      if (!meaningful(reference.value)) throw new Error('请填写可核对的权限依据出处。');
      row.redistribution_allowed = choice.value === 'true';
      row.reference = reference.value; row.reviewer = reviewer; row.reviewed_at = new Date().toISOString();
      show(); message.textContent = '本报告权限已记录，请下载保存。';
    } catch (error) { message.textContent = error.message; }
  });
  show();
}
document.getElementById('download').addEventListener('click', () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(state, null, 2)], {type:'application/json'}));
  const link = document.createElement('a'); link.href = url; link.download = 'reviewed-package-permissions.json';
  document.body.appendChild(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  message.textContent = '已请求下载；未确认项仍为草稿，不能用于组包。';
});
progress();
'''


def render_html(package, decisions_raw, state):
    escape = lambda value: html.escape(str(value), quote=True)
    reports = {row['id']: row for row in package['reports']}
    usage = {row['report_id']: row for row in read_json(decisions_raw)['usage_basis']}
    parts = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             '<title>资料权限逐项确认</title><style>',
             'body{font:16px/1.6 system-ui,sans-serif;max-width:960px;margin:auto;padding:24px;background:#f6f7f9;color:#18212c}',
             'header,section{background:white;padding:24px;border:1px solid #ccd3dc;border-radius:8px;margin:16px 0}',
             'label{display:block;margin:12px 0}input,textarea,select,button{font:inherit;padding:8px;max-width:100%;box-sizing:border-box}',
             'textarea{display:block;width:100%;min-height:80px}button{cursor:pointer}pre,code{white-space:pre-wrap;overflow-wrap:anywhere}',
             '</style></head><body><header><h1>资料权限逐项确认</h1>',
             '<p>请逐份确认原PDF是否允许再分发，并记录可核对的依据。语义审核和资料使用依据不会自动转换为权限。</p>',
             '<p>默认未决定；不允许再分发也需由实际负责人明确确认。页面不自动保存，刷新前请下载草稿。</p>',
             '<label>实际权限负责人<input id="reviewer" autocomplete="off" placeholder="姓名或可追溯账号"></label>',
             '<button id="download" type="button">下载权限 JSON（含未完成草稿）</button>',
             '<p id="progress" aria-live="polite"></p><p id="message" role="status"></p>',
             '<noscript>请启用JavaScript以记录和下载权限决定。</noscript></header>']
    for index, row in enumerate(state['reports']):
        report, basis = reports[row['report_id']], usage[row['report_id']]
        url = report['source_url']
        if urlsplit(url).scheme not in {'http', 'https'} or not urlsplit(url).netloc:
            raise ValueError('来源必须为HTTP(S)链接')
        parts.extend([f'<section data-report-index="{index}"><h2>{escape(report["title"])}</h2>',
                      f'<p>报告ID：{escape(report["id"])}；报告期：{escape(report["reporting_period"])}</p>',
                      f'<p><a href="{escape(url)}" target="_blank" rel="noopener noreferrer">原始来源</a></p>',
                      f'<p>原权利备注：{escape(report["source_rights_note"])}</p>',
                      f'<p>已记录的使用依据：{escape(basis["basis"])}<br>使用范围：{escape(basis["scope"])}<br>出处：{escape(basis["reference"])}</p>',
                      '<p>本项只记录PDF再分发决定；内部复制、摘录、模型传输等用途仍须依据上面的实际使用范围判断。</p>',
                      '<label>是否允许再分发原PDF<select><option value="" selected>未决定</option>',
                      '<option value="true">允许</option><option value="false">不允许</option></select></label>',
                      '<label>可核对的权限依据出处<textarea></textarea></label>',
                      '<button type="button">记录本报告的权限决定</button><p class="status" aria-live="polite"></p></section>'])
    binding = {key: value for key, value in state.items() if key != 'reports'}
    parts.append('<details><summary>本次审核的来源绑定（只读）</summary><pre>' +
                 escape(json.dumps(binding, ensure_ascii=False, indent=2)) + '</pre></details>')
    encoded = json.dumps(state, ensure_ascii=True).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    parts.append(f'<script type="application/json" id="permission-data">{encoded}</script>')
    parts.append('<script>' + JAVASCRIPT + '</script></body></html>')
    return ''.join(parts)


def generate(package_dir, decisions_path, output, permissions_path=None):
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise ValueError('输出已存在，禁止覆盖')
    output = output.resolve()
    if output.is_relative_to(Path(package_dir).resolve()) or output.suffix != '.html':
        raise ValueError('输出必须是候选包外的新.html文件')
    package, raw, draft = context(package_dir, decisions_path)
    state = read_json(Path(permissions_path).read_bytes()) if permissions_path else draft
    validation = validate_state(state, draft, raw)
    if not validation['valid']:
        raise ValueError('; '.join(validation['errors']))
    document = render_html(package, raw, state)
    if context(package_dir, decisions_path)[2] != draft:
        raise ValueError('生成期间来源或决策发生变化')
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8') as stream:
        stream.write(document)
    return dict(html=str(output), valid=True, complete=validation['complete'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('generate', 'validate'):
        command = sub.add_parser(name)
        command.add_argument('--package', type=Path, required=True)
        command.add_argument('--decisions', type=Path, required=True)
        command.add_argument('--permissions', type=Path, required=name == 'validate')
        if name == 'generate':
            command.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'generate':
            result = generate(args.package, args.decisions, args.output, args.permissions)
            code = 0
        else:
            result = validate_draft(args.package, args.decisions, read_json(args.permissions.read_bytes()))
            code = 2 if not result['valid'] else (0 if result['complete'] else 1)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        result, code = dict(valid=False, complete=False, errors=[str(exc)], incomplete=[]), 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
