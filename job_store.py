"""Durable job metadata. Chapter bodies remain in the existing checkpoint files."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path


class JobStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS chapters (
                job_id TEXT, idx INTEGER, data TEXT NOT NULL, PRIMARY KEY(job_id, idx))""")

    def index_chapters(self, job_id, rows, replace=False):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            if replace:
                db.execute("DELETE FROM chapters WHERE job_id=?", (job_id,))
            db.executemany("INSERT OR REPLACE INTO chapters VALUES (?,?,?)",
                           ((job_id, row["index"], json.dumps(row, ensure_ascii=False)) for row in rows))

    def chapters(self, job_id, after=-1):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            return [json.loads(data) for data, in db.execute(
                "SELECT data FROM chapters WHERE job_id=? AND idx>? ORDER BY idx", (job_id, after))]

    def save(self, job_id, job, parameters=None):
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        job.setdefault("created_at", now)
        job["updated_at"] = now
        # Credentials are deliberately session-only. Restored jobs may need browser login again.
        safe = {key: value for key, value in (parameters or {}).items() if key != "cookies"}
        payload = json.dumps({"job": job, "parameters": safe}, ensure_ascii=False)
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("INSERT OR REPLACE INTO jobs VALUES (?, ?)", (job_id, payload))

    def load(self):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT id, data FROM jobs").fetchall()
        return {key: json.loads(value) for key, value in rows}
