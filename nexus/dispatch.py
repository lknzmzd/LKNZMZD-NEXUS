"""Durable local dispatch queue. The web service never launches a container."""
import hmac
import json
import os
import secrets
from time import time
from uuid import uuid4

from nexus.dispatch_contract import (ACTOR, IMAGE, TOKEN, JOB_SECONDS, LEASE_SECONDS, PLAN_FIELDS,
    VERSION, POLICY, OPERATION, canonical, digest, secret_digest, validate_envelope, validate_report)
from nexus.tasks import TaskError, timestamp

ACTIVE = ("pending_approval","queued","leased")


class Dispatch:
    def __init__(self, store, allowed, image="", token="", *, clock=time):
        self.store, self.allowed, self.clock = store, frozenset(allowed), clock
        self.image = image if IMAGE.fullmatch(image) else ""
        self.key = secret_digest(token) if TOKEN.fullmatch(token) else ""
        self.enabled = bool(self.image and self.key)

    @classmethod
    def from_env(cls, store, allowed):
        return cls(store, allowed, os.getenv("NEXUS_WORKER_IMAGE_ID",""), os.getenv("NEXUS_WORKER_TOKEN",""))

    def authenticate(self, token):
        return bool(self.enabled and TOKEN.fullmatch(token) and hmac.compare_digest(self.key, secret_digest(token)))

    def require_enabled(self):
        if not self.enabled:
            raise TaskError("worker_disabled")

    def event(self, c, job, action, state, actor, note):
        c.execute("INSERT INTO dispatch_events(job_id,action,status,actor,note,created_at) VALUES(?,?,?,?,?,?)",
                  (job, action, state, actor, note, timestamp()))

    def sweep(self, c, now):
        for row in c.execute("""SELECT id FROM dispatch_jobs WHERE status IN ('pending_approval','queued','leased')
                   AND (deadline<=? OR (status='leased' AND lease_until<=?))""",(now,now)).fetchall():
            c.execute("UPDATE dispatch_jobs SET status='expired',lease_digest=NULL,updated_at=? WHERE id=?",(timestamp(),row["id"]))
            self.event(c,row["id"],"expire","expired","system:dispatch","Deadline/lease expired; no automatic retry")

    def recover(self):
        with self.store.transaction() as c:
            self.sweep(c,int(self.clock()))

    def get(self,c,task_id):
        return c.execute("SELECT * FROM dispatch_jobs WHERE task_id=?",(task_id,)).fetchone()

    def view(self,c,row):
        if row is None:
            return {"enabled":self.enabled,"job":None,"events":[]}
        public = {key:row[key] for key in ("id","task_id","run_id","envelope_hash","proposer","approver","status","deadline","lease_until","created_at","updated_at")}
        public["envelope"] = json.loads(row["envelope"])
        public["report"] = json.loads(row["report"]) if row["report"] else None
        return {"enabled":self.enabled,"job":public,
                "events":[dict(e) for e in c.execute("SELECT * FROM dispatch_events WHERE job_id=? ORDER BY seq",(row["id"],))]}

    def detail(self,task_id):
        with self.store.transaction() as c:
            self.sweep(c,int(self.clock()))
            if c.execute("SELECT 1 FROM tasks WHERE id=?",(task_id,)).fetchone() is None:
                raise TaskError("not_found")
            return self.view(c,self.get(c,task_id))

    def histories(self,c,task_id,run_id):
        a = {r["action"]:r["actor"] for r in c.execute("SELECT action,actor FROM audit WHERE task_id=? ORDER BY seq",(task_id,))}
        r = {x["action"]:x["actor"] for x in c.execute("SELECT action,actor FROM run_events WHERE run_id=? ORDER BY seq",(run_id,))}
        actors = (a.get("create",""),a.get("approve",""),r.get("request",""),r.get("approve",""))
        if not all(ACTOR.fullmatch(actor) for actor in actors) or actors[0]==actors[1] or actors[2]==actors[3]:
            raise TaskError("independent_history_required")
        return actors

    def request(self,task_id,actor,note):
        self.require_enabled()
        with self.store.transaction() as c:
            now=int(self.clock())
            task=c.execute("SELECT * FROM tasks WHERE id=?",(task_id,)).fetchone()
            if task is None:
                raise TaskError("not_found")
            run=c.execute("SELECT * FROM runs WHERE task_id=?",(task_id,)).fetchone()
            if self.get(c,task_id) or task["status"]!="approved" or task["repository"] not in self.allowed or not run or run["status"]!="ready" or run["operation"]!="plan_check":
                raise TaskError("invalid_transition")
            creator,_,requester,_=self.histories(c,task_id,run["id"])
            if actor!=requester or not ACTOR.fullmatch(actor):
                raise TaskError("independent_history_required")
            plan={key:task[key] for key in PLAN_FIELDS}
            job=str(uuid4())
            envelope={"version":VERSION,"policy":POLICY,"operation":OPERATION,"job_id":job,
                      "task_id":task_id,"run_id":run["id"],"repository":task["repository"],
                      "image_id":self.image,"plan":plan,"input_hash":digest(plan),
                      "timeout_seconds":min(10,plan["max_seconds"]),"deadline":now+JOB_SECONDS}
            try:
                validate_envelope(envelope,self.allowed,self.image,now)
            except (ValueError,TypeError,UnicodeError):
                raise TaskError("invalid_envelope") from None
            stamp=timestamp()
            c.execute("""INSERT INTO dispatch_jobs(id,task_id,run_id,envelope,envelope_hash,proposer,status,deadline,created_at,updated_at)
                         VALUES(?,?,?,?,?,?,'pending_approval',?,?,?)""",
                      (job,task_id,run["id"],canonical(envelope),digest(envelope),actor,envelope["deadline"],stamp,stamp))
            # Reserve the one execution path atomically: legacy in-process run is superseded, never executed.
            c.execute("UPDATE runs SET status='cancelled',deadline=NULL,updated_at=? WHERE id=?",(stamp,run["id"]))
            c.execute("INSERT INTO run_events(run_id,action,status,note,created_at,actor) VALUES(?,?,?,?,?,?)",
                      (run["id"],"superseded_by_dispatch","cancelled","Replaced by independently approved dispatch; no in-process execution",stamp,actor))
            self.event(c,job,"request","pending_approval",actor,note)
            return self.view(c,self.get(c,task_id))

    def checked(self,c,row,now):
        try:
            e=json.loads(row["envelope"])
            validate_envelope(e,self.allowed,self.image,now)
            task=c.execute("SELECT * FROM tasks WHERE id=?",(row["task_id"],)).fetchone()
            run=c.execute("SELECT * FROM runs WHERE id=?",(row["run_id"],)).fetchone()
            if (digest(e)!=row["envelope_hash"] or e["job_id"]!=row["id"] or e["task_id"]!=row["task_id"]
                or e["run_id"]!=row["run_id"] or e["deadline"]!=row["deadline"]
                or task is None or task["status"]!="approved" or task["repository"]!=e["repository"]
                or e["plan"]!={key:task[key] for key in PLAN_FIELDS}
                or run is None or run["task_id"]!=row["task_id"] or run["status"]!="cancelled"):
                raise ValueError()
            creator,_,requester,_=self.histories(c,row["task_id"],row["run_id"])
            if requester!=row["proposer"]:
                raise ValueError()
            if row["status"] in ("queued","leased") and (not ACTOR.fullmatch(row["approver"] or "") or row["approver"] in (creator,requester)):
                raise ValueError()
            return e,creator
        except (ValueError,TypeError,KeyError,UnicodeError):
            raise TaskError("dispatch_policy_mismatch") from None

    def decide(self,task_id,action,actor,note,expected_hash):
        self.recover()
        with self.store.transaction() as c:
            row=self.get(c,task_id)
            if row is None:
                raise TaskError("not_found")
            now=int(self.clock())
            if row["status"] not in ACTIVE or row["deadline"]<=now or (row["status"]=="leased" and row["lease_until"]<=now):
                raise TaskError("invalid_transition")
            if action=="cancel":
                target="cancelled"
                c.execute("UPDATE dispatch_jobs SET status=?,lease_digest=NULL,updated_at=? WHERE id=?",(target,timestamp(),row["id"]))
            elif action=="approve" and row["status"]=="pending_approval":
                self.require_enabled()
                _,creator=self.checked(c,row,now)
                if not ACTOR.fullmatch(actor) or actor in (creator,row["proposer"]):
                    raise TaskError("independent_approval_required")
                if expected_hash!=row["envelope_hash"]:
                    raise TaskError("approval_hash_mismatch")
                target="queued"
                c.execute("UPDATE dispatch_jobs SET status=?,approver=?,updated_at=? WHERE id=?",(target,actor,timestamp(),row["id"]))
            else:
                raise TaskError("invalid_transition")
            self.event(c,row["id"],action,target,actor,note)
            return self.view(c,self.get(c,task_id))

    def claim(self):
        self.require_enabled()
        self.recover()
        with self.store.transaction() as c:
            now=int(self.clock())
            # Retain lease barrier after cancellation/expiry until its original end.
            if c.execute("SELECT 1 FROM dispatch_jobs WHERE lease_until>? LIMIT 1",(now,)).fetchone():
                return None
            row=c.execute("SELECT * FROM dispatch_jobs WHERE status='queued' AND deadline>=? ORDER BY created_at,id LIMIT 1",(now+LEASE_SECONDS,)).fetchone()
            if row is None:
                return None
            e,_=self.checked(c,row,now)
            token=secrets.token_urlsafe(32)
            until=now+LEASE_SECONDS
            c.execute("UPDATE dispatch_jobs SET status='leased',lease_until=?,lease_digest=?,worker_key=?,updated_at=? WHERE id=?",
                      (until,secret_digest(token),self.key,timestamp(),row["id"]))
            self.event(c,row["id"],"claim","leased","worker:local","One-time lease; no automatic retry")
            return {"envelope":e,"envelope_hash":row["envelope_hash"],"lease_token":token,"lease_until":until}

    def report(self,job_id,lease_token,envelope_hash,report):
        self.require_enabled()
        self.recover()
        with self.store.transaction() as c:
            now=int(self.clock())
            row=c.execute("SELECT * FROM dispatch_jobs WHERE id=?",(job_id,)).fetchone()
            if (row is None or row["status"]!="leased" or row["lease_until"]<=now
                or row["worker_key"]!=self.key or not row["lease_digest"]
                or not TOKEN.fullmatch(lease_token) or not hmac.compare_digest(row["lease_digest"],secret_digest(lease_token))
                or envelope_hash!=row["envelope_hash"]):
                raise TaskError("invalid_lease")
            e,_=self.checked(c,row,now)
            try:
                validate_report(report,e)
            except (ValueError,TypeError,KeyError,UnicodeError):
                raise TaskError("invalid_report") from None
            state="reported" if report["status"]=="passed" else "failed"
            # Retain original lease barrier even after a report: it is not an attestation of process exit.
            c.execute("UPDATE dispatch_jobs SET status=?,report=?,lease_digest=NULL,updated_at=? WHERE id=?",
                      (state,canonical(report),timestamp(),job_id))
            self.event(c,job_id,"report",state,"worker:local","Credential-authenticated report; runtime not independently attested")
            return {"status":state,"job_id":job_id}
