"""Read-only Relate access owned by one dedicated connection thread."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import threading

import relate

from .domain import PREDICATES
from .ingestion import acquire_lock, safe_path


class NeighborRows(list):
    """List-compatible result with scan-budget metadata for API callers."""
    def __init__(self):
        super().__init__()
        self.truncated = False
        self.scanned_assertions = 0
        self.warnings = []


class GraphService:
    def __init__(self, runtime_dir: Path):
        self.runtime_dir = Path(runtime_dir).resolve()
        self._lock = acquire_lock(self.runtime_dir)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='fintrace-relate')
        self._closed = False
        self._conn = None
        self._generation_id = None
        self._store_path = None
        self._gate = threading.Lock()
        try:
            self._call(self._open)
        except Exception:
            self._executor.shutdown(wait=True)
            self._lock.close()
            raise

    def _open(self):
        active = self.runtime_dir / 'active.json'
        if not active.exists():
            return
        metadata = json.loads(active.read_text())
        generation = metadata['generation_id']
        if not isinstance(generation, str) or not re.fullmatch(r'[a-f0-9]{24}', generation):
            raise ValueError('invalid generation id')
        self._generation_id = generation
        self._store_path = self.runtime_dir / 'generations' / generation / 'graph.rl'
        self._conn = relate.connect(str(self._store_path), read_only=True)
        self._conn.statement_timeout = 5

    def _call(self, fn, *args):
        with self._gate:
            if self._closed:
                raise RuntimeError('graph service is closed')
            future = self._executor.submit(fn, *args)
        return future.result()

    def _rows(self, query, params=None):
        if self._conn is None:
            return []
        return [dict(row) for row in self._conn.execute(query, params or {}).fetchall()]

    def _snapshots(self):
        result = []
        for row in self._rows('MATCH (s:Snapshot) RETURN s.payload AS payload ORDER BY s.id'):
            item = json.loads(row['payload'])
            item['id'] = item['snapshot_id']
            for label, key in [('Entity', 'entity_count'), ('Assertion', 'assertion_count'), ('Report', 'report_count'), ('Evidence', 'evidence_count')]:
                item[key] = self._rows(f'MATCH (n:{label} {{snapshot_id:$sid}}) RETURN count(n) AS n', {'sid': item['id']})[0]['n']
            item['total_assertion_count'] = item['assertion_count']
            status = 'fixture_verified' if item['dataset_kind'] == 'fixture' else 'human_reviewed'
            item['assertion_count'] = self._rows('MATCH (a:Assertion {snapshot_id:$sid, review_status:$status}) RETURN count(a) AS n', {'sid': item['id'], 'status': status})[0]['n']
            result.append(item)
        return result

    def snapshots(self) -> list[dict]:
        return self._call(self._snapshots)

    def stats(self) -> dict:
        snapshots = self.snapshots()
        return {'relate_version': importlib.metadata.version('relate-db'), 'generation_id': self._generation_id, 'store_path': str(self._store_path) if self._store_path else None, 'status': 'ready' if self._conn is not None else 'empty', 'read_only': True, 'snapshots': snapshots, 'entity_count': sum(s['entity_count'] for s in snapshots), 'assertion_count': sum(s['assertion_count'] for s in snapshots), 'report_count': sum(s['report_count'] for s in snapshots), 'evidence_count': sum(s['evidence_count'] for s in snapshots)}

    def _review_status(self, snapshot_id):
        rows = self._rows('MATCH (s:Snapshot {id:$sid}) RETURN s.payload AS payload', {'sid': snapshot_id})
        if not rows:
            return None
        kind = json.loads(rows[0]['payload'])['dataset_kind']
        return 'fixture_verified' if kind == 'fixture' else 'human_reviewed'

    def entities(self, snapshot_id: str, q: str) -> list[dict]:
        if not isinstance(q, str) or len(q) > 300:
            raise ValueError('entity query must be a string of at most 300 characters')
        def query():
            rows = self._rows('MATCH (n:Entity {snapshot_id:$sid}) RETURN n.payload AS payload ORDER BY n.id', {'sid': snapshot_id})
            result = []
            for row in rows:
                item = json.loads(row['payload'])
                item['aliases'] = json.loads(item['aliases_json'])
                if not q or any(q.casefold() in value.casefold() for value in [item['canonical_name'], *item['aliases']]):
                    result.append(item)
            return result
        return self._call(query)

    def _assertions(self, snapshot_id, ids):
        status = self._review_status(snapshot_id)
        if status is None or not ids:
            return []
        rows = self._rows('MATCH (s:Entity {snapshot_id:$sid})-[:SUBJECT_OF]->(a:Assertion {snapshot_id:$sid, review_status:$status})-[:OBJECT]->(o:Entity {snapshot_id:$sid}) WHERE a.id IN $ids RETURN a.payload AS payload ORDER BY a.id', {'sid': snapshot_id, 'status': status, 'ids': ids})
        items = [json.loads(row['payload']) for row in rows]
        return [item for item in items if self._support(snapshot_id, item) is not None]

    def assertions(self, snapshot_id: str, ids: list[str]) -> list[dict]:
        if not isinstance(ids, list) or len(ids) > 1000 or any(not isinstance(i, str) for i in ids):
            raise ValueError('assertion ids must contain at most 1000 strings')
        return self._call(self._assertions, snapshot_id, ids)

    def _candidate_neighbors(self, snapshot_id, entity_id, predicates, direction, limit, after=''):
        status = self._review_status(snapshot_id)
        if status is None:
            return []
        anchor = 's' if direction == 'out' else 'o'
        rows = self._rows('MATCH (s:Entity {snapshot_id:$sid})-[:SUBJECT_OF]->(a:Assertion {snapshot_id:$sid, review_status:$status})-[:OBJECT]->(o:Entity {snapshot_id:$sid}) ' + f'WHERE {anchor}.id=$id AND a.predicate IN $predicates AND a.id > $after RETURN a.payload AS payload ORDER BY a.id LIMIT $limit', {'sid': snapshot_id, 'id': entity_id, 'status': status, 'predicates': predicates, 'limit': limit, 'after': after})
        return [json.loads(row['payload']) for row in rows]

    def _support(self, snapshot_id, assertion):
        rows = self._rows('MATCH (a:Assertion {snapshot_id:$sid, id:$id})-[:SUPPORTED_BY]->(e:Evidence {snapshot_id:$sid})-[:IN_REPORT]->(r:Report {snapshot_id:$sid}) RETURN e.payload AS payload, r.payload AS report ORDER BY e.id', {'sid': snapshot_id, 'id': assertion['id']})
        expected_ids = set(assertion['evidence_ids'])
        if not expected_ids or len(rows) != len(expected_ids):
            return None
        evidence = []
        for row in rows:
            item = json.loads(row['payload'])
            item['report'] = json.loads(row['report'])
            item['locator'] = json.loads(item['locator_json'])
            if (item['quote_match_status'] != 'matched' or item['report_id'] != assertion['observed_in_report_id']
                    or item['report']['id'] != item['report_id'] or item['snapshot_id'] != snapshot_id
                    or item['report']['snapshot_id'] != snapshot_id):
                return None
            evidence.append(item)
        return evidence if {item['id'] for item in evidence} == expected_ids else None

    def _neighbors(self, snapshot_id, entity_id, predicates, direction, limit):
        result = NeighborRows()
        after = ''
        while len(result) < limit and result.scanned_assertions < 1000:
            batch_size = min(100, 1000 - result.scanned_assertions)
            candidates = self._candidate_neighbors(snapshot_id, entity_id, predicates, direction, batch_size, after)
            if not candidates:
                break
            for item in candidates:
                result.scanned_assertions += 1
                after = item['id']
                if self._support(snapshot_id, item) is None:
                    result.warnings.append(f'missing_evidence:{item["id"]}')
                    continue
                result.append(item)
                if len(result) >= limit:
                    break
            if len(candidates) < batch_size:
                break
        result.truncated = result.scanned_assertions >= 1000
        return result

    def neighbors(self, snapshot_id: str, entity_id: str, predicates=None, direction='out', limit=50) -> list[dict]:
        if direction not in ('out', 'in'):
            raise ValueError('direction must be out or in')
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('limit must be an integer between 1 and 1000')
        predicates = list(PREDICATES) if predicates is None else predicates
        if not isinstance(predicates, list) or any(p not in PREDICATES for p in predicates):
            raise ValueError('unknown predicate')
        return self._call(self._neighbors, snapshot_id, entity_id, predicates, direction, limit)

    def _report(self, snapshot_id, report_id):
        rows = self._rows('MATCH (r:Report {snapshot_id:$sid, id:$id}) RETURN r.payload AS payload', {'sid': snapshot_id, 'id': report_id})
        return json.loads(rows[0]['payload']) if rows else None

    def report(self, snapshot_id: str, report_id: str) -> dict | None:
        return self._call(self._report, snapshot_id, report_id)

    def _evidence(self, snapshot_id, evidence_id):
        rows = self._rows('MATCH (e:Evidence {snapshot_id:$sid, id:$id})-[:IN_REPORT]->(r:Report {snapshot_id:$sid}) RETURN e.payload AS payload, r.payload AS report', {'sid': snapshot_id, 'id': evidence_id})
        if not rows:
            return None
        result = json.loads(rows[0]['payload'])
        result['report'] = json.loads(rows[0]['report'])
        result['locator'] = json.loads(result['locator_json'])
        return result

    def evidence(self, snapshot_id: str, id: str) -> dict | None:
        return self._call(self._evidence, snapshot_id, id)

    def report_file(self, snapshot_id: str, report_id: str) -> Path | None:
        report = self.report(snapshot_id, report_id)
        if report is None or not report.get('local_path') or not report.get('redistribution_allowed', False):
            return None
        if self._store_path is None:
            return None
        sources = safe_path(self._store_path.parent, 'sources')
        path = safe_path(sources, report['local_path'])
        if path.suffix.lower() != '.pdf' or not path.is_file():
            return None
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != report['sha256'] or not data.startswith(b'%PDF-'):
            raise ValueError('report file integrity check failed')
        return path

    def evidence_text_source(self, snapshot_id: str, evidence_id: str) -> dict | None:
        """Expose an explicitly distributable original fixture TXT, never a PDF extraction."""
        item = self.evidence(snapshot_id, evidence_id)
        if item is None or self._call(self._review_status, snapshot_id) != 'fixture_verified':
            return None
        report, locator = item['report'], item['locator']
        relative = report.get('local_path')
        if (not relative or not report.get('redistribution_allowed', False)
                or report.get('normalized_text_path') != relative
                or locator.get('source_format') != 'fixture_text'
                or self._store_path is None):
            return None
        sources = safe_path(self._store_path.parent, 'sources')
        path = safe_path(sources, relative)
        if path.suffix.lower() != '.txt' or not path.is_file():
            return None
        if path.stat().st_size > 1024 * 1024:
            raise ValueError('text source exceeds viewer limit')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != report['sha256']:
            raise ValueError('text source integrity check failed')
        text = raw.decode('utf-8')
        start, end = locator.get('text_start'), locator.get('text_end')
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                or item['quote_match_status'] != 'matched' or text[start:end] != item['quote']):
            raise ValueError('text source quote locator mismatch')
        return {'evidence': item, 'text': text, 'text_start': start, 'text_end': end}

    def paths(self, snapshot_id: str, source_id: str, target_id: str, max_depth=3, predicates=None) -> dict:
        if type(max_depth) is not int or not 1 <= max_depth <= 3:
            raise ValueError('max_depth must be an integer between 1 and 3')
        predicates = list(PREDICATES) if predicates is None else predicates
        if not isinstance(predicates, list) or any(p not in PREDICATES for p in predicates):
            raise ValueError('unknown predicate')
        return self._call(self._paths, snapshot_id, source_id, target_id, max_depth, predicates)

    def _paths(self, snapshot_id, source_id, target_id, max_depth, predicates):
        result = {'paths': [], 'assertions': [], 'evidence': [], 'truncated': False, 'warnings': [], 'conflicts': []}
        if source_id == target_id or self._review_status(snapshot_id) is None:
            return result
        queue = deque([([source_id], [], None)])
        scanned = 0
        selected = {}
        evidence = {}
        while queue:
            entity_ids, assertion_ids, period = queue.popleft()
            if len(assertion_ids) >= max_depth:
                continue
            if scanned >= 1000:
                result['truncated'] = True
                break
            candidates = self._candidate_neighbors(snapshot_id, entity_ids[-1], predicates, 'out', 1000 - scanned)
            for item in candidates:
                scanned += 1
                if item['object_id'] in entity_ids:
                    continue
                sources = self._support(snapshot_id, item)
                if sources is None:
                    result['warnings'].append(f'missing_evidence:{item["id"]}')
                    continue
                next_period = sources[0]['report']['reporting_period']
                if period is not None and next_period != period:
                    result['warnings'].append(f'incompatible_reporting_period:{item["id"]}')
                    continue
                selected[item['id']] = item
                evidence.update({e['id']: e for e in sources})
                next_entities = [*entity_ids, item['object_id']]
                next_assertions = [*assertion_ids, item['id']]
                if item['object_id'] == target_id:
                    result['paths'].append({'entity_ids': next_entities, 'assertion_ids': next_assertions})
                    if len(result['paths']) > 20:
                        result['paths'] = result['paths'][:20]
                        result['truncated'] = True
                        queue.clear()
                        break
                elif len(next_assertions) < max_depth:
                    queue.append((next_entities, next_assertions, next_period))
            if scanned >= 1000:
                result['truncated'] = True
                break
        used_assertions = {aid for path in result['paths'] for aid in path['assertion_ids']}
        result['assertions'] = [selected[aid] for aid in sorted(used_assertions)]
        used_evidence = {eid for a in result['assertions'] for eid in a['evidence_ids']}
        result['evidence'] = [evidence[eid] for eid in sorted(used_evidence)]
        groups = {}
        for item in result['assertions']:
            if item['conflict_group_id']:
                groups.setdefault(item['conflict_group_id'], []).append(item['id'])
        result['conflicts'] = [{'conflict_group_id': group, 'assertion_ids': sorted(ids)} for group, ids in sorted(groups.items())]
        result['warnings'] = sorted(set(result['warnings']))
        result['paths'].sort(key=lambda p: (len(p['assertion_ids']), p['assertion_ids']))
        result['scanned_assertions'] = scanned
        return result

    def close(self):
        with self._gate:
            if self._closed:
                return
            self._closed = True
            future = self._executor.submit(self._conn.close) if self._conn is not None else None
        try:
            if future is not None:
                future.result()
        finally:
            self._executor.shutdown(wait=True)
            self._lock.close()
