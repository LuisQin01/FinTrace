"""Real Relate 1.4.0 probe. All stored statements are fictional."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.metadata
import json
from pathlib import Path
import platform
import threading

import relate


def probe(path):
    result = {'version': importlib.metadata.version('relate-db'), 'os': platform.platform(), 'architecture': platform.machine(), 'python': platform.python_version(), 'store': str(path.resolve()), 'worker_thread': threading.get_ident(), 'dataset_kind': 'fixture'}
    conn = relate.connect(str(path))
    def counts():
        return {label: dict(conn.execute(f'MATCH (n:{label}) RETURN count(n) AS n').fetchone())['n'] for label in ('Entity', 'Assertion', 'Evidence', 'Report')}
    def insert():
        conn.autocommit = False
        try:
            for label, key in [('Entity', 'A'), ('Entity', 'B'), ('Assertion', 'a1'), ('Evidence', 'ev1'), ('Report', 'r1')]:
                conn.execute(f'MERGE (n:{label} {{id:$id}}) SET n.snapshot_id=$snapshot, n.name=$name', {'id': key, 'snapshot': 'm0', 'name': "虚构 O'Reilly $name"})
            for left, left_id, relation, right, right_id in [('Entity', 'A', 'SUBJECT_OF', 'Assertion', 'a1'), ('Assertion', 'a1', 'OBJECT', 'Entity', 'B'), ('Assertion', 'a1', 'SUPPORTED_BY', 'Evidence', 'ev1'), ('Evidence', 'ev1', 'IN_REPORT', 'Report', 'r1')]:
                conn.execute(f'MATCH (a:{left} {{id:$a}}), (b:{right} {{id:$b}}) MERGE (a)-[:{relation}]->(b)', {'a': left_id, 'b': right_id})
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True
    query = 'MATCH (a:Entity {id:$id})-[:SUBJECT_OF]->(s:Assertion)-[:OBJECT]->(b:Entity) RETURN s.id AS assertion_id, b.id AS entity_id, b.name AS name'
    try:
        insert()
        result['counts_before'] = counts()
        result['initial_rows'] = [dict(row) for row in conn.execute(query, {'id': 'A'}).fetchall()]
        insert()
        result['counts_after'] = counts()
    finally:
        conn.close()
    conn = relate.connect(str(path), read_only=True)
    try:
        result['reopened_rows'] = [dict(row) for row in conn.execute(query, {'id': 'A'}).fetchall()]
        result['read_only_rejected'] = False
        try:
            conn.execute('CREATE (:Forbidden {id:$id})', {'id': 'must-not-write'})
        except Exception as exc:
            result['read_only_rejected'] = True
            result['read_only_error'] = f'{type(exc).__name__}: {exc}'
        conn.statement_timeout = 0.001
        result['timeout_raised'] = False
        try:
            conn.execute('UNWIND range(1, 1000000) AS i RETURN sum(i) AS total').fetchall()
        except Exception as exc:
            result['timeout_raised'] = True
            result['timeout_error'] = f'{type(exc).__name__}: {exc}'
        conn.statement_timeout = 5
        result['recovered_after_timeout'] = dict(conn.execute('RETURN $v AS value', {'v': 42}).fetchone())['value'] == 42
    finally:
        conn.close()
    result['passed'] = result['counts_before'] == result['counts_after'] and result['initial_rows'] == result['reopened_rows'] and result['read_only_rejected'] and result['timeout_raised'] and result['recovered_after_timeout']
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--store', type=Path, required=True)
    args = parser.parse_args()
    args.store.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='relate-m0') as executor:
        output = executor.submit(probe, args.store).result(timeout=25)
    print(json.dumps(output, ensure_ascii=False, indent=2))
    raise SystemExit(0 if output['passed'] else 1)
