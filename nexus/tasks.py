"""Durable local task control plane. No execution or model calls."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from uuid import uuid4

MAX_TASKS = 500
ROLES = [
    {"name": "Orchestrator", "responsibility": "Plan work and coordinate approval", "execution": "disabled"},
    {"name": "Developer", "responsibility": "Implement approved changes in a future isolated worker", "execution": "disabled"},
    {"name": "Reviewer", "responsibility": "Independently verify proposed changes in a future isolated worker", "execution": "disabled"},
]
TRANSITIONS = {
    "approve": ({"pending_approval"}, "approved"),
    "cancel": ({"pending_approval", "approved"}, "cancelled"),
    "close": ({"approved"}, "closed_manually"),
}


class TaskError(Exception):
    def __init__(self, code):
        self.code = code


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class TaskStore:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                conn.execute("""CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
                    repository TEXT NOT NULL, max_tokens INTEGER NOT NULL,
                    max_seconds INTEGER NOT NULL, max_cost_cents INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending_approval','approved','cancelled','closed_manually')),
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                )""")
                conn.execute("""CREATE TABLE IF NOT EXISTS audit (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES tasks(id),
                    action TEXT NOT NULL, from_status TEXT, to_status TEXT NOT NULL,
                    note TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL
                )""")
                conn.execute("CREATE INDEX IF NOT EXISTS audit_task ON audit(task_id, seq)")
                conn.execute("PRAGMA user_version=1")
                version = 1
            if version == 1:
                conn.execute("""CREATE TABLE runs (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL UNIQUE REFERENCES tasks(id),
                    operation TEXT NOT NULL CHECK(operation='plan_check'),
                    status TEXT NOT NULL CHECK(status IN ('pending_approval','ready','running','succeeded','failed','cancelled')),
                    deadline REAL, result TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                )""")
                conn.execute("""CREATE TABLE run_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs(id),
                    action TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL
                )""")
                conn.execute("CREATE INDEX run_events_run ON run_events(run_id,seq)")
                conn.execute("PRAGMA user_version=2")
                version = 2
            if version == 2:
                conn.execute("ALTER TABLE run_events ADD COLUMN actor TEXT NOT NULL DEFAULT 'local_operator_unverified'")
                conn.execute("PRAGMA user_version=3")
                version = 3
            if version == 3:
                conn.execute("""CREATE TABLE dispatch_jobs (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL UNIQUE REFERENCES tasks(id),
                    run_id TEXT NOT NULL UNIQUE REFERENCES runs(id), envelope TEXT NOT NULL,
                    envelope_hash TEXT NOT NULL, proposer TEXT NOT NULL, approver TEXT,
                    status TEXT NOT NULL CHECK(status IN ('pending_approval','queued','leased','reported','failed','cancelled','expired')),
                    deadline INTEGER NOT NULL, lease_until INTEGER, lease_digest TEXT, worker_key TEXT,
                    report TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                )""")
                conn.execute("""CREATE TABLE dispatch_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES dispatch_jobs(id),
                    action TEXT NOT NULL, status TEXT NOT NULL, actor TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL
                )""")
                conn.execute("CREATE INDEX dispatch_events_job ON dispatch_events(job_id,seq)")
                conn.execute("PRAGMA user_version=4")
            elif version != 4:
                raise TaskError("unsupported_schema")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def audit(self, conn, task_id, action, previous, status, note, now, actor):
        conn.execute("""INSERT INTO audit(task_id,action,from_status,to_status,note,actor,created_at)
                     VALUES(?,?,?,?,?,?,?)""",
                     (task_id, action, previous, status, note, actor, now))

    def create(self, data, actor="local_operator_unverified"):
        with self.transaction() as conn:
            if conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] >= MAX_TASKS:
                raise TaskError("capacity_reached")
            task_id, now = str(uuid4()), timestamp()
            conn.execute("""INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)""",
                         (task_id, data["title"], data["description"], data["repository"],
                          data["max_tokens"], data["max_seconds"], data["max_cost_cents"],
                          "pending_approval", now, now))
            self.audit(conn, task_id, "create", None, "pending_approval", "", now, actor)
            return dict(conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())

    def list(self, limit, offset):
        with self.transaction() as conn:
            total = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
            rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?", (limit, offset))
            return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset,
                    "capacity": MAX_TASKS, "execution": "disabled"}

    def get(self, task_id):
        with self.transaction() as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if task is None:
                raise TaskError("not_found")
            events = conn.execute("SELECT * FROM audit WHERE task_id=? ORDER BY seq", (task_id,))
            return {"task": dict(task), "audit": [dict(row) for row in events], "execution": "disabled"}

    def transition(self, task_id, action, note, actor="local_operator_unverified"):
        if action not in TRANSITIONS:
            raise TaskError("invalid_transition")
        allowed, target = TRANSITIONS[action]
        with self.transaction() as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if task is None:
                raise TaskError("not_found")
            if task["status"] not in allowed:
                raise TaskError("invalid_transition")
            now = timestamp()
            active = conn.execute("SELECT id FROM runs WHERE task_id=? AND status IN ('pending_approval','ready','running')", (task_id,)).fetchone()
            dispatch = conn.execute("SELECT id FROM dispatch_jobs WHERE task_id=? AND status IN ('pending_approval','queued','leased')", (task_id,)).fetchone()
            if dispatch and action == "close":
                raise TaskError("active_run")
            if dispatch and action == "cancel":
                conn.execute("UPDATE dispatch_jobs SET status='cancelled',lease_digest=NULL,updated_at=? WHERE id=?", (now, dispatch["id"]))
                conn.execute("INSERT INTO dispatch_events(job_id,action,status,actor,note,created_at) VALUES(?,?,?,?,?,?)",
                             (dispatch["id"], "task_cancelled", "cancelled", actor, "Parent task cancelled; worker termination not guaranteed", now))
            if active and action == "close":
                raise TaskError("active_run")
            if active and action == "cancel":
                conn.execute("UPDATE runs SET status='cancelled',updated_at=?,deadline=NULL WHERE id=?", (now, active["id"]))
                conn.execute("INSERT INTO run_events(run_id,action,status,note,created_at,actor) VALUES(?,?,?,?,?,?)",
                             (active["id"], "task_cancelled", "cancelled", "Parent task cancelled", now, actor))
            conn.execute("UPDATE tasks SET status=?,updated_at=? WHERE id=?", (target, now, task_id))
            self.audit(conn, task_id, action, task["status"], target, note, now, actor)
            return dict(conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())
