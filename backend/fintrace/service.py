"""Bounded investigation orchestration over the real Relate adapter."""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Callable, Any

from .config import Settings
from .model import ModelClient, ModelError, Plan, validate_claims
from .runs import RunStore, now


class ServiceError(Exception):
    def __init__(self, code: str, message: str, retryable=False):
        self.code, self.message, self.retryable = code, message, retryable
        super().__init__(message)


class Stopped(Exception):
    pass


class Budget:
    def __init__(self, model_limit=4, tool_limit=8):
        self.model_limit, self.tool_limit = model_limit, tool_limit
        self.model_calls = self.tool_calls = 0

    def model(self):
        if self.model_calls >= self.model_limit:
            raise ServiceError('budget_exceeded', '模型调用预算已用尽。')
        self.model_calls += 1

    def tool(self):
        if self.tool_calls >= self.tool_limit:
            raise ServiceError('budget_exceeded', '工具调用预算已用尽。')
        self.tool_calls += 1

    def usage(self):
        return {'model_calls': self.model_calls, 'tool_calls': self.tool_calls}


def aliases(entity: dict) -> list[str]:
    values = entity.get('aliases', entity.get('aliases_json', []))
    if isinstance(values, str):
        values = json.loads(values)
    return [entity['canonical_name'], *values]


def normalized(value: str) -> str:
    return ''.join(value.casefold().split())


class InvestigationService:
    def __init__(self, settings: Settings, graph, store: RunStore, *, model=None):
        self.settings, self.graph, self.store = settings, graph, store
        self.model = model or ModelClient(settings.base_url, settings.api_key, settings.model)

    def check(self, run_id):
        run = self.store.get(run_id)
        if not run or run['status'] != 'running':
            raise Stopped()

    async def execute(self, run_id: str, selected_ids: list[str]):
        run = self.store.get(run_id)
        if not run or not self.store.transition(run_id, 'running', expected_revision=run['revision']):
            return
        budget = Budget(self.settings.model_calls, self.settings.tool_calls)
        try:
            async with asyncio.timeout(self.settings.timeout_seconds):
                result = await self._investigate(run, selected_ids, budget)
                self.check(run_id)
                current = self.store.get(run_id)
                self.store.transition(run_id, 'completed', expected_revision=current['revision'], result=result)
        except Stopped:
            return
        except asyncio.CancelledError:
            self.store.cancel(run_id)
            raise
        except TimeoutError:
            self._fail(run_id, ServiceError('investigation_timeout', '调查超过总时间预算。', True))
        except (ModelError, ServiceError) as exc:
            self._fail(run_id, exc)
        except Exception:
            self._fail(run_id, ServiceError('internal_error', '调查执行失败；已保留公开步骤，可重新调查。'))

    def _fail(self, run_id, exc):
        current = self.store.get(run_id)
        if current and current['status'] == 'running':
            error = {'code': exc.code, 'message': exc.message, 'retryable': exc.retryable}
            if isinstance(exc, ModelError) and exc.diagnostics:
                error['diagnostics'] = exc.diagnostics
            self.store.transition(run_id, 'failed', expected_revision=current['revision'],
                                  error=error)

    async def _investigate(self, run, selected_ids, budget):
        rid, sid, question = run['run_id'], run['snapshot_id'], run['question']
        uses_model = run['mode'] in {'live', 'fixture_model'}
        started = time.monotonic()
        result: dict[str, Any] = dict(schema_version='1.0', run_id=rid, status='completed', outcome='insufficient_evidence',
                      mode=run['mode'], snapshot_id=sid, generation_id=run['generation_id'], question=question,
                      created_at=run['created_at'], completed_at=None,
                      model=self.settings.model if uses_model else 'deterministic-fixture',
                      dataset_kind='live' if run['mode'] == 'live' else 'fixture',
                      model_execution='remote' if uses_model else 'deterministic',
                      answer='', claims=[], paths=[], assertions=[], evidence=[], entities=[],
                      gaps=[], warnings=['仅查询所选资料快照，最多三段业务关系；未找到不表示现实中不存在关系。'],
                      truncated=False, usage=budget.usage(), source_ids=[])
        if run['mode'] in {'fixture', 'fixture_model'}:
            result['warnings'].insert(0, '演示数据为虚构，不代表真实财报事实或真实财报问答质量。')
            if uses_model:
                result['warnings'].insert(0, '真实模型＋虚构资料：实际调用远程模型和 Relate，不属于 live 真实资料验收。')

        def finish(outcome, answer, gaps=None):
            result.update(outcome=outcome, answer=answer, completed_at=now(),
                          usage=budget.usage(), elapsed_ms=round((time.monotonic()-started)*1000))
            if gaps:
                result['gaps'] = gaps
            return result

        async def tool(name: str, fn: Callable, *args, **kwargs) -> Any:
            self.check(rid)
            budget.tool()
            t = time.monotonic()
            value = await asyncio.to_thread(fn, *args, **kwargs)
            self.check(rid)
            self.store.event(rid, name, duration_ms=round((time.monotonic()-t)*1000),
                             count=len(value) if isinstance(value, list) else None)
            return value

        async def model_call(name: str, fn: Callable, *args, **kwargs) -> Any:
            for attempt in range(2):
                self.check(rid)
                budget.model()
                self.store.event(rid, name, attempt=attempt+1)
                requested_at = time.monotonic()
                try:
                    value = await fn(*args, **kwargs)
                    self.check(rid)
                    self.store.event(rid, 'model_call_finished', stage=name, attempt=attempt+1,
                                     outcome='completed', duration_ms=round((time.monotonic()-requested_at)*1000))
                    return value
                except ModelError as exc:
                    self.check(rid)
                    self.store.event(rid, 'model_call_finished', stage=name, attempt=attempt+1,
                                     outcome='failed', duration_ms=round((time.monotonic()-requested_at)*1000),
                                     code=exc.code, diagnostics=exc.diagnostics)
                    if not exc.retryable or attempt:
                        raise
                    self.store.event(rid, 'model_retry', code=exc.code)
                except asyncio.CancelledError:
                    # The store ignores events for runs already cancelled. A
                    # global deadline interrupts an otherwise running attempt.
                    self.store.event(rid, 'model_call_finished', stage=name, attempt=attempt+1,
                                     outcome='interrupted', duration_ms=round((time.monotonic()-requested_at)*1000))
                    raise

        if uses_model:
            plan = await model_call('intent', self.model.plan, question)
        else:
            all_entities = await tool('fixture_entities', self.graph.entities, sid, '')
            matches = []
            for ent in all_entities:
                for name in aliases(ent):
                    pos = normalized(question).find(normalized(name))
                    if pos >= 0:
                        matches.append((pos, -len(name), name))
            names = []
            end = -1
            for pos, neglen, name in sorted(set(matches)):
                if pos >= end:
                    names.append(name)
                    end = pos + len(normalized(name))
            unsupported = any(word in question for word in ['股价', '预测', '买入', '卖出', '收益率', '历史时点', '间接比例'])
            depth_limits = []
            for match in re.finditer(r'(最多|至多|不超过|恰好|正好)?\s*(\d+|[零一二两三四五六七八九十]+)\s*(?:段|跳)', question):
                prefix, value = match.groups()
                depth = int(value) if value.isdecimal() else {'一': 1, '二': 2, '两': 2, '三': 3}.get(value, 0)
                if prefix in {'恰好', '正好'} or not 1 <= depth <= 3:
                    unsupported = True
                else:
                    depth_limits.append(depth)
            predicates = ['DISCLOSED_CONTROL'] if '控制' in question else ['BRAND_OWNER'] if any(w in question for w in ['品牌归属', '品牌所有权']) else ['DIRECT_EQUITY'] if '持股' in question else []
            intent = 'unsupported' if unsupported else 'relation_paths' if len(names) >= 2 else 'direct_relations'
            plan = Plan(intent=intent, entities=names[:2], predicates=predicates,
                        max_depth=min(depth_limits) if depth_limits else 3,
                        direction='in' if any(w in question for w in ['谁持有', '哪些主体持有', '属于谁']) else 'out')
        self.store.event(rid, 'query_plan', intent=plan.intent, entities=plan.entities,
                         predicates=plan.predicates, direction=plan.direction, max_depth=plan.max_depth)
        if plan.intent == 'unsupported':
            return finish('unsupported', '支持所选资料快照中的持股、明确披露控制、品牌归属及最多三段关系查询。', [plan.reason or '问题超出当前支持范围。'])
        if not plan.entities:
            return finish('needs_clarification', '请提供要查询的公司或品牌名称。', ['未识别到明确主体。'])
        resolved, candidates = [], []
        for name in plan.entities:
            found = await tool('resolve_entities', self.graph.entities, sid, name)
            exact = [e for e in found if normalized(name) in {normalized(n) for n in aliases(e)}]
            choices = exact or found
            selected = [e for e in choices if e['id'] in selected_ids]
            if len(selected) == 1:
                resolved.append(selected[0])
            elif len(choices) == 1:
                resolved.append(choices[0])
            elif len(choices) > 1:
                candidates.append({'name': name, 'entities': choices})
            else:
                return finish('insufficient_evidence', f'所选资料未收录主体“{name}”。', [f'缺少主体：{name}'])
        if candidates:
            result['candidates'] = candidates
            return finish('needs_clarification', '存在同名主体，请确认后重新发起调查。')
        if selected_ids and not set(selected_ids) <= {e['id'] for e in resolved}:
            raise ServiceError('invalid_entity_selection', '所选实体与问题中的候选不匹配。')
        result['entities'] = resolved
        if plan.intent in {'relation_paths', 'verify_claim'} and len(resolved) < 2:
            return finish('needs_clarification', '请明确关系两端的主体。')
        if plan.intent in {'relation_paths', 'verify_claim'}:
            source, target = (resolved[1], resolved[0]) if plan.direction == 'in' else (resolved[0], resolved[1])
            data = await tool('relation_paths', self.graph.paths, sid, source['id'], target['id'],
                              max_depth=1 if plan.intent == 'verify_claim' else plan.max_depth,
                              predicates=plan.predicates or None)
            facts = data.get('assertions', [])
            by_id = {a['id']: a for a in facts}
            paths = [p for p in data.get('paths', []) if all(a in by_id and (not plan.predicates or by_id[a]['predicate'] in plan.predicates) for a in p['assertion_ids'])]
            retained = {a for p in paths for a in p['assertion_ids']}
            result['paths'] = paths
            result['assertions'] = [a for a in facts if a['id'] in retained]
            retained_ev = {e for a in result['assertions'] for e in a['evidence_ids']}
            result['evidence'] = [e for e in data.get('evidence', []) if e['id'] in retained_ev]
            result['truncated'] = data.get('truncated', False)
            result['warnings'].extend(data.get('warnings', []))
            if data.get('conflicts'):
                result['conflicts'] = [c for c in data['conflicts'] if retained.intersection(c.get('assertion_ids', []))]
        else:
            rows = await tool('direct_relations', self.graph.neighbors, sid, resolved[0]['id'],
                              predicates=plan.predicates or None, direction=plan.direction, limit=51)
            result['truncated'] = len(rows) > 50 or getattr(rows, 'truncated', False)
            result['warnings'].extend(getattr(rows, 'warnings', []))
            result['scanned_assertions'] = getattr(rows, 'scanned_assertions', len(rows))
            result['assertions'] = rows[:50]
            result['paths'] = [{'entity_ids': [a['subject_id'], a['object_id']], 'assertion_ids': [a['id']]} for a in rows[:50]]
            # One bounded domain-tool call, all underlying lookups still go to Relate.
            ids = sorted({e for a in rows[:50] for e in a['evidence_ids']})
            def fetch_evidence():
                return [e for eid in ids if (e := self.graph.evidence(sid, eid)) is not None]
            result['evidence'] = await tool('relationship_evidence', fetch_evidence)
        result['source_ids'] = sorted({e['report_id'] for e in result['evidence']})
        self.store.event(rid, 'retrieved', assertion_ids=[a['id'] for a in result['assertions']], evidence_ids=[e['id'] for e in result['evidence']])
        self.store.save_partial(rid, {k: result[k] for k in ('paths', 'assertions', 'evidence', 'entities', 'truncated', 'source_ids', 'warnings')})
        facts, evidence = result['assertions'], result['evidence']
        conflicts = [a for a in facts if a.get('conflict_group_id')]
        if conflicts or result.get('conflicts'):
            return finish('conflicting_evidence', '资料包含冲突断言或不相容的报告口径，请并列核对来源。', ['不能将冲突披露合并为确定结论。'])
        if any(w.startswith('incompatible_reporting_period:') for w in result['warnings']):
            result['warnings'].append('已排除报告口径不相容的关系，不能拼接成同时成立的路径。')
        if not facts:
            if any(w.startswith('incompatible_reporting_period:') for w in result['warnings']):
                return finish('conflicting_evidence', '报告口径不相容，不能给出可确认的完整路径。', ['请使用同一报告口径的证据。'])
            return finish('insufficient_evidence', '在当前资料范围和查询上限内，未找到有足够证据支持的关系。', ['缺少支持关系的已审核断言或完整路径。'])
        available_evidence = {e['id'] for e in evidence}
        if any(not a['evidence_ids'] or not set(a['evidence_ids']) <= available_evidence for a in facts):
            raise ServiceError('incomplete_evidence', '图查询返回了缺少完整证据的断言。')
        if run['mode'] == 'fixture':
            labels = {'DIRECT_EQUITY':'直接持股', 'DISCLOSED_CONTROL':'明确披露控制', 'BRAND_OWNER':'品牌归属'}
            entity_names = {e['id']: e['canonical_name'] for e in all_entities}
            claims = [{'text': f"虚构资料披露：{entity_names.get(a['subject_id'], a['subject_id'])} → {entity_names.get(a['object_id'], a['object_id'])}（{labels[a['predicate']]}）。", 'assertion_ids':[a['id']], 'evidence_ids':a['evidence_ids']} for a in facts]
        else:
            draft = await model_call('compose_answer', self.model.draft, question,
                                     {'assertions': facts, 'evidence': evidence, 'paths': result['paths'], 'entities': resolved})
            claims = [c.model_dump() for c in draft.claims]
            if not validate_claims(claims, facts, evidence):
                draft = await model_call('repair_citations', self.model.draft, question,
                                         {'assertions':facts, 'evidence':evidence, 'paths':result['paths'], 'entities':resolved}, repair=True)
                claims = [c.model_dump() for c in draft.claims]
            result['gaps'] = draft.gaps
        if not validate_claims(claims, facts, evidence):
            raise ServiceError('invalid_citations', '模型引用校验失败；不能发布为有证据支持的回答。')
        result['claims'] = claims
        return finish('supported', '\n'.join(c['text'] for c in claims))
