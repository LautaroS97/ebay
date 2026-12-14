import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


class Store:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'lab.sqlite3'
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, started_at TEXT NOT NULL, status TEXT NOT NULL, report TEXT NOT NULL)')
            for run_id, raw in db.execute("SELECT id, report FROM runs WHERE status='running'").fetchall():
                report = json.loads(raw)
                report.update(status='interrupted', ended_at=now(), note='Process restarted before suite finished.')
                db.execute('UPDATE runs SET status=?, report=? WHERE id=?', ('interrupted',json.dumps(report),run_id))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def save(self, report):
        with self.connect() as db:
            db.execute('INSERT INTO runs VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET status=excluded.status, report=excluded.report',
                       (report['run_id'], report['started_at'], report['status'], json.dumps(report, ensure_ascii=False)))
            # Keep bounded history (50 runs, including partial results).
            db.execute('DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY started_at DESC, id DESC LIMIT 50)')

    def get(self, run_id=None):
        with self.connect() as db:
            if run_id:
                row = db.execute('SELECT report FROM runs WHERE id=?', (run_id,)).fetchone()
            else:
                row = db.execute('SELECT report FROM runs ORDER BY started_at DESC, id DESC LIMIT 1').fetchone()
        return json.loads(row[0]) if row else None

    def list(self):
        with self.connect() as db:
            rows = db.execute('SELECT report FROM runs ORDER BY started_at DESC, id DESC LIMIT 50').fetchall()
        return [{k:r.get(k) for k in ('run_id','trigger','status','started_at','ended_at','summary')} for (raw,) in rows for r in [json.loads(raw)]]
