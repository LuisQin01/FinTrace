#!/usr/bin/env python3
"""Copy an explicitly selected review scope into a separate candidate package."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import tempfile

from review_candidates import JSONL, load_package, local_path, meaningful, read_json
from prepare_reviewed_package import asset_hashes, digest, publish_exclusive, write_json
from fintrace.domain import Manifest
from fintrace.ingestion import MODELS


def no_symlinks(path):
    path = Path(path).absolute()
    if '..' in path.parts:
        raise ValueError('路径不能包含 ..')
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError(f'路径禁止符号链接：{part}')
    return path


def source_file(root, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError('来源文件必须为包内相对路径')
    path = no_symlinks(root / relative)
    local_path(root, relative)
    if not path.is_file():
        raise ValueError(f'来源必须为普通文件：{relative}')
    return path


def checked_asset_hashes(package):
    for report in package['reports']:
        for key in ('local_path', 'normalized_text_path'):
            source_file(package['root'], report[key])
    return asset_hashes(package)


def verify_unchanged(package):
    current = {name: digest(source_file(package['root'], name).read_bytes())
               for name in package['sha256']}
    if current != package['sha256'] or checked_asset_hashes(package) != package['assets_sha256']:
        raise ValueError('组装期间源包或来源资产发生变更／漂移')


def validate_candidate(root):
    root = no_symlinks(root)
    raw = {name: source_file(root, name).read_bytes() for name in ('manifest.json', *JSONL)}
    # Bind whole assets, including unquoted text, before the shared validation.
    reports = [read_json(line) for line in raw['reports.jsonl'].decode('utf-8').splitlines() if line.strip()]
    for report in reports:
        MODELS['reports'].model_validate(report)
    source_assets = checked_asset_hashes(dict(root=root, reports=reports))
    package = load_package(root)
    if package['sha256'] != {name: digest(data) for name, data in raw.items()}:
        raise ValueError('校验期间源包五文件漂移')
    package['assets_sha256'] = source_assets
    verify_unchanged(package)
    # Candidate is the only manifest schema exception, in memory only.
    # Never serialize this validation view or fill defaults into source rows.
    Manifest.model_validate(dict(package['manifest'], dataset_kind='live'))
    for name, model in MODELS.items():
        for row in package[name]:
            model.model_validate(row)
    return package


def prepare_scope(package_dir, assertion_ids, output, snapshot_id):
    package_dir = no_symlinks(package_dir)
    output = no_symlinks(output)
    if output.exists():
        raise ValueError('输出已存在，禁止覆盖')
    if output.is_relative_to(package_dir) or any(
            parent.exists() and parent.samefile(package_dir) for parent in output.parents):
        raise ValueError('输出不能位于源包目录内')
    if not isinstance(assertion_ids, (list, tuple)):
        raise ValueError('assertion_ids 必须为显式列表')
    if not assertion_ids:
        raise ValueError('断言选择必须非空')
    if any(not meaningful(identifier) or len(identifier) > 200 for identifier in assertion_ids):
        raise ValueError('断言ID必须有效，且最多200字符')
    if len(set(assertion_ids)) != len(assertion_ids):
        raise ValueError('断言ID重复')
    package = validate_candidate(package_dir)
    if (not meaningful(snapshot_id) or len(snapshot_id) > 200
            or snapshot_id == package['manifest']['snapshot_id']):
        raise ValueError('必须指定有效且不同于源包的新 snapshot_id（最多200字符）')
    selected = set(assertion_ids)
    unknown = selected - {a['id'] for a in package['assertions']}
    if unknown:
        raise ValueError('未知断言ID：' + json.dumps(sorted(unknown), ensure_ascii=False))
    assertions = [dict(a) for a in package['assertions'] if a['id'] in selected]
    groups = {a['conflict_group_id'] for a in assertions if a.get('conflict_group_id')}
    missing = {}
    for a in package['assertions']:
        group = a.get('conflict_group_id')
        if group in groups and a['id'] not in selected:
            missing.setdefault(group, []).append(a['id'])
    if missing:
        raise ValueError('冲突组选择不完整，缺少断言ID：' + json.dumps(missing, ensure_ascii=False))
    report_ids = {a['observed_in_report_id'] for a in assertions}
    entity_ids = {a[key] for a in assertions for key in ('subject_id', 'object_id')}
    rows = dict(assertions=assertions,
                entities=[dict(e) for e in package['entities'] if e['id'] in entity_ids],
                reports=[dict(r) for r in package['reports'] if r['id'] in report_ids],
                evidence=[dict(e) for e in package['evidence'] if e['report_id'] in report_ids])
    source_assets = {key: value for key, value in package['assets_sha256'].items() if key in report_ids}
    staging = Path(tempfile.mkdtemp(prefix='.scope-staging-', dir=output.parent))
    try:
        (staging / 'sources').mkdir()
        for index, report in enumerate(rows['reports']):
            for key, suffix in (('local_path', 'pdf'), ('normalized_text_path', 'txt')):
                raw = source_file(package['root'], report[key]).read_bytes()
                asset_key = 'pdf' if key == 'local_path' else 'normalized_text'
                if digest(raw) != source_assets[report['id']][asset_key]:
                    raise ValueError('复制期间来源资产漂移')
                report[key] = f'sources/{index}.{suffix}'
                (staging / report[key]).write_bytes(raw)
        hashes = {}
        for name in JSONL:
            records = rows[Path(name).stem]
            for item in records:
                item['snapshot_id'] = snapshot_id
            raw = ''.join(json.dumps(item, ensure_ascii=False) + '\n' for item in records).encode('utf-8')
            (staging / name).write_bytes(raw)
            hashes[name] = digest(raw)
        write_json(staging / 'manifest.json', dict(package['manifest'], snapshot_id=snapshot_id, files=hashes))
        (staging / 'audit').mkdir()
        write_json(staging / 'audit/provenance.json', dict(
            schema_version='candidate-review-scope-1',
            source=dict(snapshot_id=package['manifest']['snapshot_id'], sha256=package['sha256']),
            selected_assertion_ids=list(assertion_ids), output_snapshot_id=snapshot_id,
            output_manifest_sha256=digest((staging / 'manifest.json').read_bytes()),
            source_assets_sha256=source_assets))
        staged = validate_candidate(staging)
        if staged['assets_sha256'] != source_assets:
            raise ValueError('复制后来源资产完整哈希校验失败')
        verify_unchanged(package)
        no_symlinks(output)
        publish_exclusive(staging, output)
        return dict(output=str(output), snapshot_id=snapshot_id,
                    counts={name: len(records) for name, records in rows.items()})
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--assertion-id', action='append', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--snapshot-id', required=True)
    args = parser.parse_args(argv)
    try:
        result = prepare_scope(args.package, args.assertion_id, args.output, args.snapshot_id)
        print(json.dumps(dict(valid=True, **result), ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError) as exc:
        print(json.dumps(dict(valid=False, errors=[str(exc)]), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
