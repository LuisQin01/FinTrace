"""Build explicitly fictional software-test inputs; no human review claimed."""
import hashlib
import json
from pathlib import Path

BASE = Path(__file__).parent / 'demo'
BASE.mkdir(parents=True, exist_ok=True)
(BASE / 'sources').mkdir(exist_ok=True)
text = '虚构软件测试材料，不是真实财报。\n虚构甲持有虚构乙60%。\n虚构乙持有虚构丙75%。\n虚构丙拥有虚构星品牌。\n虚构甲持有虚构乙40%。（与60%冲突）\n虚构丙持有虚构甲10%，构成测试环。\n虚构甲与孤立公司仅在材料共现，未披露关系。\n'
(BASE / 'sources/report.txt').write_text(text, encoding='utf-8')
sha = lambda data: hashlib.sha256(data).hexdigest()
sid = 'fixture-2025'
entities = [{'id': eid, 'snapshot_id': sid, 'canonical_name': name, 'entity_type': typ, 'aliases_json': json.dumps(aliases, ensure_ascii=False)} for eid, name, typ, aliases in [('A', '虚构甲', 'company', ['甲', '同名主体']), ('B', '虚构乙', 'company', ['乙']), ('C', '虚构丙', 'company', ['丙']), ('D', '虚构星品牌', 'brand', ['星品牌']), ('E', '虚构同名公司', 'company', ['同名主体']), ('F', '虚构孤立公司', 'company', ['孤立公司'])]]
reports = [{'id': 'r1', 'snapshot_id': sid, 'title': '虚构测试报告（非真实财报）', 'publisher': 'FinTrace 软件测试', 'source_url': 'https://example.invalid/fictional-report.txt', 'reporting_period': '2025', 'retrieved_at': '2026-11-30T00:00:00+08:00', 'sha256': sha(text.encode()), 'source_rights_note': '项目生成的虚构测试文本，可随软件分发；不是人工审核事实。', 'local_path': 'sources/report.txt', 'normalized_text_path': 'sources/report.txt', 'redistribution_allowed': True}]
evidence, assertions = [], []
for index, (subject, predicate, obj, pct, quote) in enumerate([('A', 'DIRECT_EQUITY', 'B', '60', '虚构甲持有虚构乙60%。'), ('B', 'DIRECT_EQUITY', 'C', '75', '虚构乙持有虚构丙75%。'), ('C', 'BRAND_OWNER', 'D', None, '虚构丙拥有虚构星品牌。'), ('A', 'DIRECT_EQUITY', 'B', '40', '虚构甲持有虚构乙40%。（与60%冲突）'), ('C', 'DIRECT_EQUITY', 'A', '10', '虚构丙持有虚构甲10%，构成测试环。')], 1):
    start = text.index(quote)
    evidence.append({'id': f'ev{index}', 'snapshot_id': sid, 'report_id': 'r1', 'quote': quote, 'pdf_page_index': 1, 'locator_json': json.dumps({'pdf_page_index': 1, 'text_start': start, 'text_end': start + len(quote), 'normalization_version': '1', 'source_format': 'fixture_text'}, ensure_ascii=False), 'quote_match_status': 'matched'})
    assertions.append({'id': f'a{index}', 'snapshot_id': sid, 'subject_id': subject, 'predicate': predicate, 'object_id': obj, 'review_status': 'fixture_verified', 'observed_in_report_id': 'r1', 'equity_pct_decimal': pct, 'conflict_group_id': 'equity-A-B' if index in (1, 4) else None, 'evidence_ids': [f'ev{index}']})
files = {}
for name, rows in [('entities', entities), ('reports', reports), ('evidence', evidence), ('assertions', assertions)]:
    data = ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows).encode()
    (BASE / f'{name}.jsonl').write_bytes(data)
    files[f'{name}.jsonl'] = sha(data)
manifest = {'schema_version': '1', 'normalization_version': '1', 'snapshot_id': sid, 'dataset_kind': 'fixture', 'title': '虚构软件测试资料（非真实财报，无人工审核）', 'version': '1.0', 'reporting_period': '2025', 'files': files}
(BASE / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
(BASE / 'questions.jsonl').write_text('\n'.join(json.dumps(row, ensure_ascii=False) for row in [{'question': '虚构甲到虚构星品牌有哪些路径？', 'expected': 'conflicting_evidence', 'source_id': 'A', 'target_id': 'D'}, {'question': '同名主体持有哪些公司？', 'expected': 'needs_clarification', 'candidates': ['A', 'E']}, {'question': '虚构甲是否与虚构孤立公司存在关系？', 'expected': 'insufficient_evidence', 'source_id': 'A', 'target_id': 'F'}, {'question': '虚构乙到虚构星品牌有哪些关系路径？', 'expected': 'supported', 'source_id': 'B', 'target_id': 'D'}]) + '\n', encoding='utf-8')
print(json.dumps({'fixture': str(BASE), 'counts': {key: len(value) for key, value in [('entities', entities), ('reports', reports), ('evidence', evidence), ('assertions', assertions)]}}, ensure_ascii=False))
