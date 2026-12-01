"""Validate a complete package before publishing any graph generation."""
import fcntl
import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

import relate

from .domain import Assertion, Entity, Evidence, Manifest, Report

MODELS = {'entities': Entity, 'reports': Report, 'evidence': Evidence, 'assertions': Assertion}


def safe_path(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError('package path escapes input directory')
    return path


def validate_package(input_dir: Path) -> dict:
    root = Path(input_dir).resolve()
    manifest = Manifest.model_validate(json.loads((root / 'manifest.json').read_text(encoding='utf-8'))).model_dump()
    expected = {f'{name}.jsonl' for name in MODELS}
    if set(manifest['files']) != expected:
        raise ValueError('manifest files must declare exactly the four JSONL inputs')
    package: dict[str, Any] = {'manifest': manifest}
    seen = set()
    for name, model in MODELS.items():
        filename = f'{name}.jsonl'
        raw = safe_path(root, filename).read_bytes()
        if hashlib.sha256(raw).hexdigest() != manifest['files'][filename]:
            raise ValueError(f'checksum mismatch: {filename}')
        rows = []
        for line in raw.decode('utf-8').splitlines():
            if not line.strip():
                continue
            row = model.model_validate(json.loads(line)).model_dump()
            if row['id'] in seen:
                raise ValueError(f'duplicate ID: {row["id"]}')
            if row['snapshot_id'] != manifest['snapshot_id']:
                raise ValueError('cross-snapshot record')
            seen.add(row['id'])
            rows.append(row)
        package[name] = rows
    entities = {r['id']: r for r in package['entities']}
    reports = {r['id']: r for r in package['reports']}
    evidence = {r['id']: r for r in package['evidence']}
    texts = {}
    for report in reports.values():
        if report['reporting_period'] != manifest['reporting_period']:
            raise ValueError('incompatible reporting period in snapshot')
        if report['local_path']:
            data = safe_path(root, report['local_path']).read_bytes()
            if hashlib.sha256(data).hexdigest() != report['sha256']:
                raise ValueError(f'source checksum mismatch: {report["id"]}')
        if report['normalized_text_path']:
            texts[report['id']] = safe_path(root, report['normalized_text_path']).read_text(encoding='utf-8')
    for item in evidence.values():
        if item['report_id'] not in reports:
            raise ValueError('dangling evidence report')
        if item['quote_match_status'] == 'matched':
            if item['report_id'] not in texts:
                raise ValueError('matched quote requires normalized text file')
            loc = json.loads(item['locator_json'])
            if texts[item['report_id']][loc['text_start']:loc['text_end']] != item['quote']:
                raise ValueError('quote does not match normalized text at locator')
    for item in package['assertions']:
        if item['subject_id'] not in entities or item['object_id'] not in entities:
            raise ValueError('dangling assertion entity')
        if item['observed_in_report_id'] not in reports:
            raise ValueError('dangling assertion report')
        if manifest['dataset_kind'] == 'fixture' and item['review_status'] == 'human_reviewed':
            raise ValueError('fixture cannot claim human review')
        if manifest['dataset_kind'] == 'live' and item['review_status'] == 'fixture_verified':
            raise ValueError('fixture status cannot enter live package')
        for eid in item['evidence_ids']:
            if eid not in evidence or evidence[eid]['report_id'] != item['observed_in_report_id']:
                raise ValueError('missing or incompatible assertion evidence')
            if item['review_status'] in ('human_reviewed', 'fixture_verified') and evidence[eid]['quote_match_status'] != 'matched':
                raise ValueError('answerable assertion requires matched evidence')
    package['counts'] = {key: len(package[key]) for key in MODELS}
    return package


def acquire_lock(runtime_dir: Path):
    runtime_dir.mkdir(parents=True, exist_ok=True)
    handle = (runtime_dir / '.lock').open('a+b')
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise RuntimeError('runtime is busy; stop service before importing or opening another reader') from exc
    return handle


def _verify_store(conn, package: dict, generation_id: str):
    labels = {'entities': 'Entity', 'reports': 'Report', 'evidence': 'Evidence', 'assertions': 'Assertion'}
    for name, label in labels.items():
        rows = [json.loads(dict(row)['payload']) for row in conn.execute(f'MATCH (n:{label}) RETURN n.payload AS payload ORDER BY n.id').fetchall()]
        if rows != sorted(package[name], key=lambda item: item['id']):
            raise RuntimeError(f'graph integrity mismatch: {name}')
    metadata = [json.loads(dict(row)['payload']) for row in conn.execute('MATCH (s:Snapshot) RETURN s.payload AS payload').fetchall()]
    if metadata != [dict(package['manifest'], generation_id=generation_id)]:
        raise RuntimeError('graph integrity mismatch: snapshot')
    expected = {'SUBJECT_OF': [], 'OBJECT': [], 'SUPPORTED_BY': [], 'IN_REPORT': []}
    for item in package['assertions']:
        expected['SUBJECT_OF'].append((item['subject_id'], item['id']))
        expected['OBJECT'].append((item['id'], item['object_id']))
        expected['SUPPORTED_BY'].extend((item['id'], eid) for eid in item['evidence_ids'])
    expected['IN_REPORT'] = [(item['id'], item['report_id']) for item in package['evidence']]
    for relation, edges in expected.items():
        rows = [dict(row) for row in conn.execute(f'MATCH (a)-[:{relation}]->(b) RETURN a.id AS a, b.id AS b').fetchall()]
        if sorted((row['a'], row['b']) for row in rows) != sorted(edges):
            raise RuntimeError(f'graph integrity mismatch: {relation}')


def _write_store(path: Path, package: dict, generation_id: str):
    conn = relate.connect(str(path))
    conn.statement_timeout = 10
    conn.autocommit = False
    labels = {'entities': 'Entity', 'reports': 'Report', 'evidence': 'Evidence', 'assertions': 'Assertion'}
    try:
        for name, label in labels.items():
            for item in package[name]:
                params = {'id': item['id'], 'sid': item['snapshot_id'], 'payload': json.dumps(item, ensure_ascii=False), 'status': item.get('review_status', ''), 'predicate': item.get('predicate', '')}
                conn.execute(f'CREATE (n:{label} {{id:$id, snapshot_id:$sid, payload:$payload, review_status:$status, predicate:$predicate}})', params)
        def edge(left, left_id, rel, right, right_id):
            conn.execute(f'MATCH (a:{left} {{id:$a, snapshot_id:$sid}}), (b:{right} {{id:$b, snapshot_id:$sid}}) CREATE (a)-[:{rel} {{snapshot_id:$sid}}]->(b)', {'a': left_id, 'b': right_id, 'sid': package['manifest']['snapshot_id']})
        for item in package['assertions']:
            edge('Entity', item['subject_id'], 'SUBJECT_OF', 'Assertion', item['id'])
            edge('Assertion', item['id'], 'OBJECT', 'Entity', item['object_id'])
            for eid in item['evidence_ids']:
                edge('Assertion', item['id'], 'SUPPORTED_BY', 'Evidence', eid)
        for item in package['evidence']:
            edge('Evidence', item['id'], 'IN_REPORT', 'Report', item['report_id'])
        metadata = dict(package['manifest'], generation_id=generation_id)
        conn.execute('CREATE (:Snapshot {id:$sid, payload:$payload})', {'sid': metadata['snapshot_id'], 'payload': json.dumps(metadata, ensure_ascii=False)})
        conn.commit()
        conn.autocommit = True
        _verify_store(conn, package, generation_id)
        for name, label in labels.items():
            count = dict(conn.execute(f'MATCH (n:{label}) RETURN count(n) AS n').fetchone())['n']
            if count != package['counts'][name]:
                raise RuntimeError(f'graph count mismatch: {name}')
        expected_edges = sum(2 + len(a['evidence_ids']) for a in package['assertions']) + len(package['evidence'])
        actual_edges = dict(conn.execute('MATCH ()-[r]->() RETURN count(r) AS n').fetchone())['n']
        if expected_edges != actual_edges:
            raise RuntimeError('graph reference count mismatch')
    except Exception:
        if not conn.autocommit:
            conn.rollback()
        raise
    finally:
        conn.close()


def import_package(input_dir: Path, runtime_dir: Path) -> dict:
    package = validate_package(input_dir)
    runtime = Path(runtime_dir).resolve()
    lock = acquire_lock(runtime)
    staging = None
    try:
        digest = hashlib.sha256(json.dumps(package, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        generation_id = digest[:24]
        generations = runtime / 'generations'
        generations.mkdir(exist_ok=True)
        destination = generations / generation_id
        active_file = runtime / 'active.json'
        if active_file.exists():
            active = json.loads(active_file.read_text())
            if active['generation_id'] == generation_id and (destination / 'graph.rl').is_file():
                conn = relate.connect(str(destination / 'graph.rl'), read_only=True)
                try:
                    _verify_store(conn, package, generation_id)
                finally:
                    conn.close()
                return {'generation_id': generation_id, 'snapshot_id': package['manifest']['snapshot_id'], 'counts': package['counts'], 'unchanged': True}
        staging = generations / f'.staging-{uuid.uuid4().hex}'
        staging.mkdir()
        _write_store(staging / 'graph.rl', package, generation_id)
        # Source bytes are copied only from validated in-package paths.
        for report in package['reports']:
            for key in ('local_path', 'normalized_text_path'):
                if report[key]:
                    source = safe_path(Path(input_dir), report[key])
                    target = safe_path(staging / 'sources', report[key])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
        (staging / 'manifest.json').write_text(json.dumps(package['manifest'], ensure_ascii=False, indent=2), encoding='utf-8')
        if destination.exists():
            # Verify an older generation before making it active again.
            conn = relate.connect(str(destination / 'graph.rl'), read_only=True)
            try:
                conn.statement_timeout = 10
                _verify_store(conn, package, generation_id)
            finally:
                conn.close()
            shutil.rmtree(staging)
        else:
            staging.rename(destination)
        staging = None
        active = {'generation_id': generation_id, 'manifest_sha256': hashlib.sha256(json.dumps(package['manifest'], sort_keys=True).encode()).hexdigest(), 'package_sha256': digest}
        temporary = runtime / f'.active-{uuid.uuid4().hex}.json'
        with temporary.open('w', encoding='utf-8') as stream:
            json.dump(active, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, active_file)
        return {'generation_id': generation_id, 'snapshot_id': package['manifest']['snapshot_id'], 'counts': package['counts'], 'unchanged': False}
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)
        lock.close()
