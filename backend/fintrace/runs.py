"""Durable run metadata. No graph facts are stored as a substitute graph."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


TERMINAL = {'completed', 'failed', 'cancelled', 'interrupted'}
ALLOWED = {'queued': {'running', 'cancelled', 'interrupted', 'failed'},
           'running': TERMINAL | {'cancelling'},
           'cancelling': {'cancelled', 'interrupted'}}


class RunStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, status TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL)')
        self.db.commit()

    def create(self, *, question: str, snapshot_id: str, mode: str, generation_id: str,
               parent_run_id: str | None = None) -> dict:
        run = dict(run_id=uuid.uuid4().hex, status='queued', revision=0,
                   question=question, snapshot_id=snapshot_id, mode=mode,
                   generation_id=generation_id, parent_run_id=parent_run_id,
                   created_at=now(), updated_at=now(), events=[], result=None, error=None)
        with self.lock, self.db:
            self.db.execute('INSERT INTO runs VALUES (?,?,?,?)',
                            (run['run_id'], 'queued', 0, json.dumps(run, ensure_ascii=False)))
        return run

    def get(self, run_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute('SELECT payload FROM runs WHERE id=?', (run_id,)).fetchone()
            return json.loads(row['payload']) if row else None

    def transition(self, run_id: str, status: str, *, expected_revision: int,
                   result: dict | None = None, error: dict | None = None) -> bool:
        with self.lock, self.db:
            run = self.get(run_id)
            if not run or run['revision'] != expected_revision or status not in ALLOWED.get(run['status'], set()):
                return False
            run.update(status=status, revision=expected_revision + 1, updated_at=now())
            if result is not None:
                run['result'] = result
            if error is not None:
                run['error'] = error
            return self.db.execute('UPDATE runs SET status=?, revision=?, payload=? WHERE id=? AND revision=?',
                                   (status, run['revision'], json.dumps(run, ensure_ascii=False), run_id, expected_revision)).rowcount == 1

    def event(self, run_id: str, tool: str, **details):
        with self.lock, self.db:
            run = self.get(run_id)
            if not run or run['status'] in TERMINAL:
                return
            run['events'].append(dict(time=now(), tool=tool, **details))
            run['updated_at'] = now()
            self.db.execute('UPDATE runs SET payload=? WHERE id=? AND revision=?',
                            (json.dumps(run, ensure_ascii=False), run_id, run['revision']))

    def save_partial(self, run_id: str, result: dict):
        with self.lock, self.db:
            run = self.get(run_id)
            if not run or run['status'] != 'running':
                return
            run['partial_result'] = result
            self.db.execute('UPDATE runs SET payload=? WHERE id=? AND revision=?',
                            (json.dumps(run, ensure_ascii=False), run_id, run['revision']))

    def cancel(self, run_id: str) -> dict | None:
        with self.lock:
            run = self.get(run_id)
            if run and run['status'] not in TERMINAL:
                self.transition(run_id, 'cancelled', expected_revision=run['revision'])
            return self.get(run_id)

    def interrupt_pending(self) -> int:
        with self.lock:
            rows = self.db.execute("SELECT id FROM runs WHERE status IN ('queued','running','cancelling')").fetchall()
            for row in rows:
                run = self.get(row['id'])
                self.transition(row['id'], 'interrupted', expected_revision=run['revision'],
                                error={'code': 'process_interrupted', 'message': '服务已重启；请创建新的调查。', 'retryable': True})
            return len(rows)

    def close(self):
        with self.lock:
            self.db.close()
