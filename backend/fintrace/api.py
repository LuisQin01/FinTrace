"""Local single-user HTTP application."""
from __future__ import annotations

import asyncio
import importlib.metadata
import json
from html import escape
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Settings
from .runs import RunStore
from .service import InvestigationService


class InvestigationInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: str = Field(min_length=1, max_length=1000)
    snapshot_id: str = Field(min_length=1, max_length=200)
    mode: Literal['live', 'fixture', 'fixture_model'] = 'live'
    selected_entity_ids: list[str] = Field(default_factory=list, max_length=2)
    parent_run_id: str | None = Field(default=None, max_length=100)

    @field_validator('question')
    @classmethod
    def question_not_blank(cls, value):
        if not value.strip():
            raise ValueError('question must not be blank')
        return value.strip()


def abort(status: int, code: str, message: str, retryable=False):
    raise HTTPException(status, {'code': code, 'message': message, 'retryable': retryable})


def markdown_export(result: dict) -> str:
    lines = ['# FinTrace 调查结果', '', f"问题：{result['question']}",
             f"模式：{result['mode']}", f"模型：{result.get('model', '未记录')}",
             f"资料类型：{result.get('dataset_kind', '未记录')}", f"资料快照：{result['snapshot_id']}",
             f"数据版本：{result['generation_id']}", f"时间：{result.get('completed_at', '')}",
             f"结论状态：{result['outcome']}", '', *result['warnings'], '', '## 回答', '', result['answer'], '', '## 关系路径', '']
    for path in result['paths']:
        lines.append('- ' + ' → '.join(path['entity_ids']) + '；断言：' + ', '.join(path['assertion_ids']))
    lines += ['', '## 声明与引用', '']
    for claim in result['claims']:
        lines.append(f"- {claim['text']} [断言：{', '.join(claim['assertion_ids'])}；证据：{', '.join(claim['evidence_ids'])}]")
    lines += ['', '## 原文证据', '']
    for e in result['evidence']:
        report = e.get('report', {})
        locator = e.get('locator') or json.loads(e.get('locator_json') or '{}')
        text_source = locator.get('source_format') == 'fixture_text'
        location = (f"虚构文本字符范围：[{locator.get('text_start')}, {locator.get('text_end')})（从 0 开始）"
                    if text_source else f"PDF 物理页序：{e['pdf_page_index']}；印刷页码：{e.get('print_page_label') or '未提供'}")
        source = (f"本地虚构文本 {report.get('local_path', '未提供')}" if text_source
                  else report.get('source_url', ''))
        lines += [f"### {e['id']}", '', e['quote'], '',
                  f"报告：{report.get('title', e['report_id'])}；报告期：{report.get('reporting_period', '')}",
                  location, f"来源：{source}", '']
    lines += ['## 缺口', '', *['- '+g for g in result['gaps']], '', f"截断：{result['truncated']}", '']
    return '\n'.join(lines)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        from .graph import GraphService
        graph = GraphService(settings.runtime_dir)
        store = RunStore(settings.runtime_dir / 'runs.sqlite3')
        store.interrupt_pending()
        app.state.graph, app.state.store = graph, store
        app.state.service = InvestigationService(settings, graph, store)
        app.state.tasks = {}
        try:
            yield
        finally:
            tasks = list(app.state.tasks.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            graph.close()
            store.close()

    app = FastAPI(title='FinTrace', version='0.1.0', lifespan=lifespan)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        error = exc.detail if isinstance(exc.detail, dict) else {'code': 'not_found' if exc.status_code == 404 else 'http_error', 'message': str(exc.detail), 'retryable': False}
        return JSONResponse(status_code=exc.status_code, content={'error': error})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse(status_code=422, content={'error': {'code': 'validation_error', 'message': '请求参数不合法，请检查问题、快照和运行模式。', 'retryable': False}})

    @app.exception_handler(ValueError)
    async def value_error(request, exc):
        return JSONResponse(status_code=422, content={'error': {'code': 'invalid_request', 'message': '查询参数不合法或数据不满足约束。', 'retryable': False}})

    def snapshot(snapshot_id):
        item = next((s for s in app.state.graph.snapshots() if s.get('id', s.get('snapshot_id')) == snapshot_id), None)
        if not item:
            abort(404, 'snapshot_not_found', '资料快照不存在，请先导入资料包。')
        return item

    def run_or_404(run_id):
        run = app.state.store.get(run_id)
        if run is None:
            abort(404, 'run_not_found', '调查记录不存在。')
        return run

    @app.get('/api/health')
    async def health():
        return dict(status='ok', relate_version=importlib.metadata.version('relate-db'),
                    storage_status='ready' if app.state.graph.snapshots() else 'empty',
                    model_configured=settings.model_configured, model=settings.model, provider=settings.provider)

    @app.get('/api/snapshots')
    async def snapshots():
        return {'snapshots': app.state.graph.snapshots()}

    @app.get('/api/entities')
    async def entities(snapshot_id: str, q: str = Query(default='', max_length=300)):
        snapshot(snapshot_id)
        return {'entities': await asyncio.to_thread(app.state.graph.entities, snapshot_id, q)}

    @app.get('/api/graph')
    async def browse_graph(snapshot_id: str, entity_id: str):
        snapshot(snapshot_id)
        all_entities = await asyncio.to_thread(app.state.graph.entities, snapshot_id, '')
        if entity_id not in {e['id'] for e in all_entities}:
            abort(404, 'entity_not_found', '主体不属于当前快照。')
        rows = await asyncio.to_thread(app.state.graph.neighbors, snapshot_id, entity_id, direction='out', limit=51)
        rows_in = await asyncio.to_thread(app.state.graph.neighbors, snapshot_id, entity_id, direction='in', limit=51)
        facts = list({a['id']: a for a in rows + rows_in}.values())
        truncated = len(rows) > 50 or len(rows_in) > 50 or len(facts) > 50 or getattr(rows, 'truncated', False) or getattr(rows_in, 'truncated', False)
        facts = facts[:50]
        ids = {e for a in facts for e in a['evidence_ids']}
        evidence = [await asyncio.to_thread(app.state.graph.evidence, snapshot_id, eid) for eid in sorted(ids)]
        entity_ids = {entity_id} | {a[k] for a in facts for k in ['subject_id', 'object_id']}
        return {'entities': [e for e in all_entities if e['id'] in entity_ids], 'assertions': facts,
                'evidence': [e for e in evidence if e], 'truncated': truncated,
                'warnings': sorted(set(getattr(rows, 'warnings', []) + getattr(rows_in, 'warnings', [])))}

    @app.post('/api/investigations', status_code=202)
    async def investigate(body: InvestigationInput):
        snap = snapshot(body.snapshot_id)
        allowed_modes = {'fixture', 'fixture_model'} if snap['dataset_kind'] == 'fixture' else {'live'}
        if body.mode not in allowed_modes:
            abort(409, 'mode_mismatch', '运行模式与资料类型不一致；虚构资料不能用于 live。')
        if body.mode in {'live', 'fixture_model'} and not settings.model_configured:
            abort(409, 'model_not_configured', '请在服务端配置 LLM_BASE_URL、LLM_MODEL、LLM_API_KEY。')
        if body.parent_run_id:
            parent = run_or_404(body.parent_run_id)
            if parent['snapshot_id'] != body.snapshot_id or parent['mode'] != body.mode:
                abort(422, 'invalid_parent', '关联调查的资料快照和模式必须相同。')
        if any(not task.done() for task in app.state.tasks.values()):
            abort(429, 'busy', '当前调查尚未释放执行资源，请稍后重试。', True)
        run = app.state.store.create(question=body.question, snapshot_id=body.snapshot_id,
                                    mode=body.mode, generation_id=snap['generation_id'], parent_run_id=body.parent_run_id)
        task = asyncio.create_task(app.state.service.execute(run['run_id'], body.selected_entity_ids))
        app.state.tasks[run['run_id']] = task
        task.add_done_callback(lambda _: app.state.tasks.pop(run['run_id'], None))
        return {'run_id': run['run_id'], 'status': run['status']}

    @app.get('/api/investigations/{run_id}')
    async def get_run(run_id: str):
        return run_or_404(run_id)

    @app.post('/api/investigations/{run_id}/cancel')
    async def cancel(run_id: str):
        run_or_404(run_id)
        run = app.state.store.cancel(run_id)
        task = app.state.tasks.get(run_id)
        if task and not task.done():
            task.cancel()
        return run

    @app.get('/api/evidence/{evidence_id}')
    async def get_evidence(evidence_id: str, snapshot_id: str):
        snapshot(snapshot_id)
        item = await asyncio.to_thread(app.state.graph.evidence, snapshot_id, evidence_id)
        if not item:
            abort(404, 'evidence_not_found', '证据不属于当前快照或不存在。')
        try:
            available = await asyncio.to_thread(app.state.graph.report_file, snapshot_id, item['report_id'])
            item['report']['file_available'] = available is not None
        except (ValueError, OSError):
            item['report']['file_available'] = False
        try:
            text_source = await asyncio.to_thread(app.state.graph.evidence_text_source, snapshot_id, evidence_id)
            item['report']['text_source_available'] = text_source is not None
        except (ValueError, OSError):
            item['report']['text_source_available'] = False
        return item

    @app.get('/api/evidence/{evidence_id}/source', response_class=HTMLResponse)
    async def evidence_source(evidence_id: str, snapshot_id: str):
        snapshot(snapshot_id)
        source = await asyncio.to_thread(app.state.graph.evidence_text_source, snapshot_id, evidence_id)
        if source is None:
            abort(404, 'source_file_unavailable', '没有获准分发且可定位的本地虚构文本原文。')
        item, text = source['evidence'], source['text']
        report = item['report']
        start, end = source['text_start'], source['text_end']
        title = escape(report['title'])
        html = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · FinTrace</title>
<style>body{{margin:0;background:#f4f6f8;color:#233443;font:18px/1.8 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}header{{background:#142c43;color:white;padding:24px 7%}}main{{max-width:1050px;margin:30px auto;padding:0 28px}}h1{{font-size:28px}}.notice{{padding:12px 18px;background:#fff4da;border-left:4px solid #bc8b21}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:white;border:1px solid #dfe5e9;border-radius:6px;padding:26px;font:inherit;line-height:2.3}}mark{{background:#ffde89;padding:3px 0}}code{{overflow-wrap:anywhere;font-size:13px}}.meta{{font-size:15px;color:#526677}}</style>
<header><strong>FinTrace / 原文核对 · Source evidence</strong></header><main>
<p class="notice">虚构示例原文，不是真实财报或人工审核事实。<br>Fictional sample source; not a real financial report or human-reviewed fact.</p>
<h1>{title}</h1><p>完整本地原文 · Full source text</p>
<p class="meta">证据 {escape(item['id'])} · 字符范围 [{start}, {end})（从 0 开始） · 原文匹配 matched<br>Highlighted quotation matches the verified original text.</p>
<pre>{escape(text[:start])}<mark id="evidence">{escape(text[start:end])}</mark>{escape(text[end:])}</pre>
<p class="meta">发布者：{escape(report['publisher'])} · 报告期：{escape(report['reporting_period'])}<br>来源：{escape(report['local_path'])}<br>SHA-256：<code>{escape(report['sha256'])}</code></p>
<p class="meta">{escape(report['source_rights_note'])}</p></main></html>'''
        return HTMLResponse(html, headers={'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'", 'X-Content-Type-Options': 'nosniff'})

    @app.get('/api/reports/{report_id}/file')
    async def report_file(report_id: str, snapshot_id: str):
        snapshot(snapshot_id)
        if not hasattr(app.state.graph, 'report_file'):
            abort(404, 'source_file_unavailable', '本资料未提供可分发的本地 PDF，请查看证据中的原始来源链接。')
        path = await asyncio.to_thread(app.state.graph.report_file, snapshot_id, report_id)
        if not path:
            abort(404, 'source_file_unavailable', '来源文件未获分发许可、缺失或校验失败。')
        return FileResponse(path, media_type='application/pdf', filename=Path(path).name,
                            content_disposition_type='inline')

    @app.get('/api/investigations/{run_id}/export')
    async def export(run_id: str, format: Literal['md', 'json'] = 'json'):
        run = run_or_404(run_id)
        if run['status'] != 'completed' or not run['result']:
            abort(409, 'result_not_complete', '调查未完成，不能导出结果。')
        content = json.dumps(run['result'], ensure_ascii=False, indent=2) if format == 'json' else markdown_export(run['result'])
        return Response(content, media_type='application/json' if format == 'json' else 'text/markdown',
                        headers={'Content-Disposition': f'attachment; filename="fintrace-{run_id}.{format}"'})

    frontend = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'
    if frontend.is_dir():
        app.mount('/assets', StaticFiles(directory=frontend / 'assets'), name='assets')

        @app.get('/')
        async def index():
            return FileResponse(frontend / 'index.html')
    else:
        @app.get('/')
        async def build_instructions():
            return {'message': '前端尚未构建，请在 frontend 中运行 npm ci && npm run build。', 'api_docs': '/docs'}
    return app
