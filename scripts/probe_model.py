"""Explicit real-provider contract probe on synthetic evidence, not live-data acceptance."""
import asyncio
import json
import os
from pathlib import Path

from fintrace.model import ModelClient, validate_claims
from fintrace.runs import now


async def main():
    key = os.getenv('LLM_API_KEY') or os.getenv('SENSENOVA_API_KEY')
    base = os.getenv('LLM_BASE_URL') or ('https://token.sensenova.cn/v1' if os.getenv('SENSENOVA_API_KEY') else '')
    model = os.getenv('LLM_MODEL') or ('sensenova-6.8-flash-lite' if os.getenv('SENSENOVA_API_KEY') else '')
    if not all([key, base, model]):
        raise SystemExit('blocked: model configuration missing')
    client = ModelClient(base, key, model)
    question = '虚构测试公司 A 到虚构测试公司 D 有哪些持股路径？'
    plan = await client.plan(question)
    assertion = {'id': 'fixture-a1', 'subject_id': 'fixture-A', 'object_id': 'fixture-B', 'predicate':'DIRECT_EQUITY', 'evidence_ids':['fixture-e1']}
    evidence = {'id':'fixture-e1','quote':'虚构软件测试资料：虚构测试公司 A 直接持有虚构测试公司 B 的 100% 股权。','report_id':'fixture-report','pdf_page_index':1,'report':{'title':'虚构测试报告','reporting_period':'fixture-only'}}
    draft = await client.draft('虚构测试公司 A 和虚构测试公司 B 有什么关系？', {'assertions':[assertion], 'evidence':[evidence]})
    claims = [c.model_dump() for c in draft.claims]
    valid = validate_claims(claims, [assertion], [evidence])
    result = {'scope':'真实模型协议探针；证据明确虚构，不是人工审核真实资料验收', 'time':now(), 'model':model,
              'base_url':base, 'plan':plan.model_dump(), 'draft':draft.model_dump(), 'citation_valid':valid,
              'plan_valid':plan.intent == 'relation_paths' and len(plan.entities) == 2}
    path = Path('artifacts/model-probe.json')
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not valid or not result['plan_valid']:
        raise SystemExit(1)


if __name__ == '__main__':
    asyncio.run(main())
