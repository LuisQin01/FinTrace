import argparse
import asyncio
from dataclasses import replace
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile

from dotenv import load_dotenv

from .config import Settings


def output(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(prog='fintrace')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('doctor', 'graph-check', 'serve', 'import-data', 'validate-data', 'evaluate'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--store', type=Path, default=None)
        if name in ('import-data', 'validate-data'):
            cmd.add_argument('--input', required=True, type=Path)
        if name == 'serve':
            cmd.add_argument('--host', default='127.0.0.1')
            cmd.add_argument('--port', type=int, default=8000)
        if name == 'evaluate':
            cmd.add_argument('--cases', required=True, type=Path)
            cmd.add_argument('--mode', choices=['live', 'fixture', 'fixture_model'], default='live')
            cmd.add_argument('--output', type=Path, default=Path('artifacts/evaluation.jsonl'))
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.store is not None:
        settings = replace(settings, runtime_dir=args.store.resolve())
    try:
        if args.command == 'doctor':
            output({'python':sys.version.split()[0], 'relate_version':importlib.metadata.version('relate-db'),
                    'storage_status':'present' if (settings.runtime_dir / 'active.json').is_file() else 'empty',
                    'runtime_dir':str(settings.runtime_dir), 'model_configured':settings.model_configured,
                    'model':settings.model, 'provider':settings.provider})
        elif args.command in ('validate-data', 'import-data'):
            from .ingestion import import_package, validate_package
            if args.command == 'validate-data':
                package = validate_package(args.input)
                output({'status':'valid', 'manifest':package['manifest'], 'counts':package['counts']})
            else:
                output(import_package(args.input, settings.runtime_dir))
        elif args.command == 'graph-check':
            from .graph import GraphService
            graph = GraphService(settings.runtime_dir)
            try:
                output(graph.stats())
            finally:
                graph.close()
        elif args.command == 'serve':
            import uvicorn
            from .api import create_app
            uvicorn.run(create_app(settings), host=args.host, port=args.port, workers=1)
        elif args.command == 'evaluate':
            asyncio.run(evaluate(settings, args.cases, args.mode, args.output))
    except (ValueError, RuntimeError, OSError) as exc:
        output({'status':'failed', 'error':str(exc)})
        raise SystemExit(1) from None


def _save_evaluation(output_path, records):
    """Publish a complete JSONL checkpoint without truncating the previous one."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=output_path.parent,
                                         prefix=f'.{output_path.name}.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(output_path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _evaluation_cases(cases_path, mode):
    cases = []
    seen = set()
    for line_number, line in enumerate(cases_path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except ValueError as exc:
            raise ValueError(f'Evaluation line {line_number}: invalid JSON') from exc
        if not isinstance(case, dict):
            raise ValueError(f'Evaluation line {line_number}: expected an object')
        for field, limit in (('case_id', None), ('question', 1000), ('snapshot_id', 200)):
            value = case.get(field)
            if not isinstance(value, str) or not value.strip() or (limit is not None and len(value) > limit):
                raise ValueError(f'Evaluation line {line_number}: invalid {field}')
        if case['case_id'] in seen:
            raise ValueError(f'Evaluation line {line_number}: duplicate case_id')
        seen.add(case['case_id'])
        selected = case.get('selected_entity_ids', [])
        if (not isinstance(selected, list) or len(selected) > 2
                or any(not isinstance(value, str) or not value.strip() for value in selected)):
            raise ValueError(f'Evaluation line {line_number}: invalid selected_entity_ids')
        if 'mode' in case and case['mode'] != mode:
            raise ValueError(f'Evaluation line {line_number}: case mode does not match --mode')
        cases.append(case)
    if not cases:
        raise ValueError('Evaluation cases must not be empty')
    return cases


async def evaluate(settings, cases_path, mode, output_path):
    from .graph import GraphService
    from .runs import RunStore
    from .service import InvestigationService
    if mode not in {'live', 'fixture', 'fixture_model'}:
        raise ValueError('Unknown evaluation mode')
    if mode in {'live', 'fixture_model'} and not settings.model_configured:
        raise ValueError('Model evaluation blocked: configure LLM_BASE_URL, LLM_MODEL, LLM_API_KEY')
    cases = _evaluation_cases(cases_path, mode)
    graph = GraphService(settings.runtime_dir)
    store = None
    records = []
    try:
        snapshots = {s['snapshot_id']:s for s in graph.snapshots()}
        expected_kind = 'live' if mode == 'live' else 'fixture'
        for case in cases:
            snap = snapshots.get(case['snapshot_id'])
            if not snap or snap['dataset_kind'] != expected_kind:
                raise ValueError(f"Evaluation snapshot/mode mismatch: {case['case_id']}")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation rejects files, directories and even dangling symlinks.
        # Reserve before opening RunStore so output errors cannot create runs.
        with output_path.open('x', encoding='utf-8') as stream:
            stream.flush()
            os.fsync(stream.fileno())
        store = RunStore(settings.runtime_dir / 'runs.sqlite3')
        service = InvestigationService(settings, graph, store)
        for case in cases:
            snap = snapshots[case['snapshot_id']]
            run = store.create(question=case['question'], snapshot_id=case['snapshot_id'], mode=mode, generation_id=snap['generation_id'])
            record = {'case_id':case['case_id'], 'input':case, 'run':run,
                      'human_judgment':None, 'judged_by':None,
                      'note':'人工判定未完成；模型自评不替代人工评测。'}
            records.append(record)
            _save_evaluation(output_path, records)
            try:
                await service.execute(run['run_id'], case.get('selected_entity_ids', []))
            finally:
                record['run'] = store.get(run['run_id'])
                _save_evaluation(output_path, records)
        output({'output':str(output_path), 'cases':len(records), 'completed':sum(r['run']['status']=='completed' for r in records), 'human_scored':0})
    finally:
        graph.close()
        if store is not None:
            store.close()
