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
            elif version != 1:
                raise TaskError("unsupported_schema")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def audit(self, conn, task_id, action, previous, status, note, now):
        conn.execute("""INSERT INTO audit(task_id,action,from_status,to_status,note,actor,created_at)
                     VALUES(?,?,?,?,?,?,?)""",
                     (task_id, action, previous, status, note, "local_operator_unverified", now))

    def create(self, data):
        with self.transaction() as conn:
            if conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] >= MAX_TASKS:
                raise TaskError("capacity_reached")
            task_id, now = str(uuid4()), timestamp()
            conn.execute("""INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)""",
                         (task_id, data["title"], data["description"], data["repository"],
                          data["max_tokens"], data["max_seconds"], data["max_cost_cents"],
                          "pending_approval", now, now))
            self.audit(conn, task_id, "create", None, "pending_approval", "", now)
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

    def transition(self, task_id, action, note):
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
            conn.execute("UPDATE tasks SET status=?,updated_at=? WHERE id=?", (target, now, task_id))
            self.audit(conn, task_id, action, task["status"], target, note, now)
            return dict(conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())
