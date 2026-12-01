#!/usr/bin/env python3
"""Prepare a separate reviewed live package; never import or activate a runtime."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import tempfile
import shutil
import sys

from review_candidates import (JSONL, load_package, local_path, meaningful, read_json,
                               timestamp, validate_decisions)
from fintrace.domain import Manifest
from fintrace.ingestion import MODELS, validate_package


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def asset_hashes(package):
    return {r['id']: {
        'pdf': digest(local_path(package['root'], r['local_path']).read_bytes()),
        'normalized_text': digest(local_path(package['root'], r['normalized_text_path']).read_bytes())}
        for r in package['reports']}


def validate_permissions(permissions, source, decisions_raw, source_assets, report_ids):
    def shape(value, fields):
        if not isinstance(value, dict) or set(value) != set(fields):
            raise ValueError('权限文件字段缺失、多余或结构不合法')

    shape(permissions, ('schema_version', 'source', 'decisions_sha256', 'source_assets_sha256', 'reports'))
    if permissions['schema_version'] != 'reviewed-package-permissions-1':
        raise ValueError('权限 schema_version 不支持')
    if (permissions['source'] != source or permissions['decisions_sha256'] != digest(decisions_raw)
            or permissions['source_assets_sha256'] != source_assets):
        raise ValueError('权限绑定不匹配：源包、原始决策或来源文件已变更')
    if not isinstance(permissions['reports'], list):
        raise ValueError('权限 reports 必须为数组')
    rights = {}
    for item in permissions['reports']:
        shape(item, ('report_id', 'redistribution_allowed', 'reviewer', 'reviewed_at', 'reference'))
        rid = item['report_id']
        if not isinstance(rid, str) or rid not in report_ids or rid in rights:
            raise ValueError('权限报告ID未知、重复或不被保留')
        if type(item['redistribution_allowed']) is not bool:
            raise ValueError('redistribution_allowed 必须显式为 JSON true 或 false')
        if not meaningful(item['reviewer']) or not meaningful(item['reference']):
            raise ValueError('权限必须提供可追溯审核者和依据出处')
        timestamp(item['reviewed_at'])
        rights[rid] = item
    if set(rights) != report_ids:
        raise ValueError('权限遗漏保留报告')
    return rights


def publish_exclusive(staging, output):
    """Atomic rename with kernel-enforced no-clobber, including empty directories."""
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        rename = libc.renamex_np
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        args = (os.fsencode(staging), os.fsencode(output), 4)  # RENAME_EXCL
    elif sys.platform.startswith('linux') and hasattr(libc, 'renameat2'):
        rename = libc.renameat2
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        args = (-100, os.fsencode(staging), -100, os.fsencode(output), 1)  # AT_FDCWD / RENAME_NOREPLACE
    else:
        raise OSError('平台不支持原子且禁止覆盖的目录发布')
    rename.restype = ctypes.c_int
    if rename(*args) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(output))


def prepare_package(package_dir, decisions_path, permissions_path, output, snapshot_id):
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise ValueError('输出已存在，禁止覆盖')
    output = output.resolve()
    if output.is_relative_to(Path(package_dir).resolve()):
        raise ValueError('输出不能位于源包目录内')
    try:
        package = load_package(package_dir)
    except (AttributeError, KeyError, TypeError, IndexError) as exc:
        raise ValueError(f'源包结构不合法：{exc}') from exc
    # Candidate is the sole manifest-kind exception. Validate every source row,
    # including records that pruning will discard; never write this view back.
    Manifest.model_validate(dict(package['manifest'], dataset_kind='live'))
    for name, model in MODELS.items():
        for item in package[name]:
            model.model_validate(item)
    if not meaningful(snapshot_id) or snapshot_id == package['manifest']['snapshot_id'] or len(snapshot_id) > 200:
        raise ValueError('必须指定有效且不同于源包的新 snapshot_id（最多200字符）')
    decisions_raw = Path(decisions_path).read_bytes()
    permissions_raw = Path(permissions_path).read_bytes()
    state = read_json(decisions_raw)
    permissions = read_json(permissions_raw)
    validation = validate_decisions(package, state)
    if not validation['complete']:
        raise ValueError(json.dumps(validation, ensure_ascii=False))
    decisions = {item['assertion_id']: item for item in state['decisions']}
    accepted = [dict(item, review_status='human_reviewed',
                     reviewer=decisions[item['id']]['reviewer'],
                     reviewed_at=decisions[item['id']]['reviewed_at'])
                for item in package['assertions'] if decisions[item['id']]['status'] == 'accepted']
    if not accepted:
        raise ValueError('全部拒绝：没有可组装的 accepted 断言')
    entity_ids = {item[key] for item in accepted for key in ('subject_id', 'object_id')}
    evidence_ids = {eid for item in accepted for eid in item['evidence_ids']}
    report_ids = {item['observed_in_report_id'] for item in accepted}
    rows = dict(assertions=accepted,
                entities=[dict(r) for r in package['entities'] if r['id'] in entity_ids],
                evidence=[dict(r) for r in package['evidence'] if r['id'] in evidence_ids],
                reports=[dict(r) for r in package['reports'] if r['id'] in report_ids])
    source_assets = asset_hashes(package)
    rights = validate_permissions(permissions, state['source'], decisions_raw, source_assets, report_ids)
    staging = Path(tempfile.mkdtemp(prefix='.reviewed-staging-', dir=output.parent))
    try:
        (staging / 'sources').mkdir()
        for index, report in enumerate(rows['reports']):
            for key, suffix in (('local_path', 'pdf'), ('normalized_text_path', 'txt')):
                raw = local_path(package['root'], report[key]).read_bytes()
                asset_key = 'pdf' if key == 'local_path' else 'normalized_text'
                if digest(raw) != source_assets[report['id']][asset_key]:
                    raise ValueError('复制期间来源文件漂移')
                report[key] = f'sources/{index}.{suffix}'
                (staging / report[key]).write_bytes(raw)
            report['redistribution_allowed'] = rights[report['id']]['redistribution_allowed']
        for records in rows.values():
            for item in records:
                item['snapshot_id'] = snapshot_id
        hashes = {}
        for name in JSONL:
            raw = ''.join(json.dumps(item, ensure_ascii=False) + '\n'
                          for item in rows[Path(name).stem]).encode('utf-8')
            (staging / name).write_bytes(raw)
            hashes[name] = digest(raw)
        manifest = dict(package['manifest'], dataset_kind='live', snapshot_id=snapshot_id, files=hashes)
        write_json(staging / 'manifest.json', manifest)
        (staging / 'audit').mkdir()
        (staging / 'audit/decisions.json').write_bytes(decisions_raw)
        (staging / 'audit/permissions.json').write_bytes(permissions_raw)
        write_json(staging / 'audit/provenance.json', dict(
            schema_version='reviewed-package-audit-1', source=state['source'],
            output_snapshot_id=snapshot_id,
            output_manifest_sha256=digest((staging / 'manifest.json').read_bytes()),
            decisions_sha256=digest(decisions_raw), permissions_sha256=digest(permissions_raw),
            source_assets_sha256=source_assets,
            accepted_assertion_ids=[a['id'] for a in accepted],
            rejected_assertion_ids=[d['assertion_id'] for d in state['decisions'] if d['status'] == 'rejected']))
        validated = validate_package(staging)
        current_hashes = {name: digest(local_path(package['root'], name).read_bytes())
                          for name in package['sha256']}
        if (current_hashes != package['sha256'] or asset_hashes(package) != source_assets
                or Path(decisions_path).read_bytes() != decisions_raw
                or Path(permissions_path).read_bytes() != permissions_raw):
            raise ValueError('组装期间输入发生变更，必须重新确认')
        publish_exclusive(staging, output)
        return dict(output=str(output), snapshot_id=snapshot_id, counts=validated['counts'])
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--decisions', type=Path, required=True)
    parser.add_argument('--permissions', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--snapshot-id', required=True)
    args = parser.parse_args(argv)
    try:
        result = prepare_package(args.package, args.decisions, args.permissions, args.output, args.snapshot_id)
        print(json.dumps(dict(valid=True, **result), ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps(dict(valid=False, errors=[str(exc)]), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
