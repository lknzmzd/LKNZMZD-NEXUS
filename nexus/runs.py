"""Fixed, deterministic data-only plan checker. Not an OS sandbox or AI worker."""
import json
from time import monotonic, time
from uuid import uuid4

from nexus.tasks import TaskError, timestamp

MAX_OUTPUT_BYTES = 2048
OPERATION = "plan_check"


def check_plan(plan):
    """No user-controlled code, file, network, subprocess or provider operation."""
    return {
        "mode": "deterministic_plan_check",
        "checks": {
            "title_present": bool(plan["title"].strip()),
            "description_present": bool(plan["description"].strip()),
            "limits_valid": (1 <= plan["max_tokens"] <= 100000
                             and 1 <= plan["max_seconds"] <= 1800
                             and 0 <= plan["max_cost_cents"] <= 500),
        },
        "model_tokens_used": 0,
        "provider_cost_cents": 0,
        "code_changes": False,
        "notice": "Plan metadata checked only; no code or AI execution.",
    }


class RunControl:
    def __init__(self, store, allowed, *, wall=time, clock=monotonic):
        self.store, self.allowed = store, frozenset(allowed)
        self.wall, self.clock = wall, clock

    def event(self, conn, run_id, action, status, note="", actor="system:fixed_checker"):
        conn.execute("INSERT INTO run_events(run_id,action,status,note,created_at,actor) VALUES(?,?,?,?,?,?)",
                     (run_id, action, status, note, timestamp(), actor))

    def recover(self, conn):
        rows = conn.execute("SELECT id FROM runs WHERE status='running' AND deadline<=?", (self.wall(),)).fetchall()
        for row in rows:
            self.finish(conn, row["id"], "failed", None, "expired_or_interrupted")

    def finish(self, conn, run_id, status, result, note):
        changed = conn.execute("""UPDATE runs SET status=?,result=?,deadline=NULL,updated_at=?
                                  WHERE id=? AND status='running'""",
                               (status, result, timestamp(), run_id)).rowcount
        if changed:
            self.event(conn, run_id, "finish", status, note)

    def task(self, conn, task_id):
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise TaskError("not_found")
        return row

    def current(self, conn, task_id):
        row = conn.execute("SELECT * FROM runs WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            return {"run": None, "events": [], "mode": OPERATION}
        data = dict(row)
        data["result"] = json.loads(data["result"]) if data["result"] is not None else None
        events = conn.execute("SELECT * FROM run_events WHERE run_id=? ORDER BY seq", (row["id"],))
        return {"run": data, "events": [dict(e) for e in events], "mode": OPERATION}

    def detail(self, task_id):
        with self.store.transaction() as conn:
            self.task(conn, task_id)
            self.recover(conn)
            return self.current(conn, task_id)

    def request(self, task_id, operation, note, actor="local_operator_unverified"):
        if operation != OPERATION:
            raise TaskError("invalid_operation")
        with self.store.transaction() as conn:
            self.recover(conn)
            task = self.task(conn, task_id)
            if task["status"] != "approved" or task["repository"] not in self.allowed:
                raise TaskError("invalid_transition")
            if self.current(conn, task_id)["run"]:
                raise TaskError("run_exists")
            run_id, now = str(uuid4()), timestamp()
            conn.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                         (run_id, task_id, operation, "pending_approval", None, None, now, now))
            self.event(conn, run_id, "request", "pending_approval", note, actor)
            return self.current(conn, task_id)

    def transition(self, task_id, action, note, actor="local_operator_unverified"):
        with self.store.transaction() as conn:
            self.recover(conn)
            task = self.task(conn, task_id)
            row = self.current(conn, task_id)["run"]
            if row is None:
                raise TaskError("not_found")
            if action == "approve" and row["status"] == "pending_approval" and task["status"] == "approved" and task["repository"] in self.allowed:
                target = "ready"
            elif action == "cancel" and row["status"] in ("pending_approval", "ready", "running"):
                target = "cancelled"
            else:
                raise TaskError("invalid_transition")
            conn.execute("UPDATE runs SET status=?,deadline=NULL,updated_at=? WHERE id=?",
                         (target, timestamp(), row["id"]))
            self.event(conn, row["id"], action, target, note, actor)
            return self.current(conn, task_id)

    def start(self, task_id, note, actor="local_operator_unverified"):
        with self.store.transaction() as conn:
            self.recover(conn)
            task = self.task(conn, task_id)
            row = self.current(conn, task_id)["run"]
            if (not row or row["status"] != "ready" or task["status"] != "approved"
                    or task["repository"] not in self.allowed or row["operation"] != OPERATION):
                raise TaskError("invalid_transition")
            plan = {key: task[key] for key in ("title", "description", "max_tokens", "max_seconds", "max_cost_cents")}
            budget = min(plan["max_seconds"], 5)
            if budget < 1:
                raise TaskError("invalid_operation")
            run_id = row["id"]
            deadline = self.wall() + budget
            conn.execute("UPDATE runs SET status='running',deadline=?,updated_at=? WHERE id=?",
                         (deadline, timestamp(), run_id))
            self.event(conn, run_id, "start", "running", note, actor)
        started = self.clock()
        try:
            if len(plan["title"]) > 120 or len(plan["description"]) > 4000:
                raise ValueError("input_limit")
            result = json.dumps(check_plan(plan), ensure_ascii=True)
            if len(result.encode("utf-8")) > MAX_OUTPUT_BYTES:
                raise ValueError("output_limit")
            if self.clock() - started >= budget or self.wall() >= deadline:
                status, result, reason = "failed", None, "time_budget_exceeded"
            else:
                status, reason = "succeeded", "fixed_check_completed"
        except Exception:
            status, result, reason = "failed", None, "fixed_check_failed"
        with self.store.transaction() as conn:
            self.recover(conn)
            self.finish(conn, run_id, status, result, reason)
            return self.current(conn, task_id)
