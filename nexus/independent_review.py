"""Local human review queue. Never authorizes execution or certifies a diagnosis."""
from contextlib import contextmanager
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
from time import time
from uuid import uuid4

from nexus.planning import canonical,digest,SECRET_PATTERN
from nexus.engineering_review import bounded_text
from nexus.synthesis import comparison,validate_note,MAX_NOTES

RECEIPT_SECONDS=600
RETENTION_SECONDS=90*86400
CAPACITY=500
MAX_REVISIONS=5
HEX=re.compile(r"[0-9a-f]{64}",re.ASCII)


class ReviewError(Exception):
    pass


class Reviews:
    def __init__(self,path,allowed,*,clock=time):
        self.path=Path(path)
        self.allowed=frozenset(allowed)
        self.clock=clock
        self.key=secrets.token_bytes(32)

    def signature(self,record):
        return hmac.new(self.key,canonical(record).encode("ascii"),hashlib.sha256).hexdigest()

    def receipts(self,actor,payload,outcome):
        # Issued only by the API after a completed, validated response and ledger commit.
        r=outcome.get("result",{})
        if outcome.get("status")!="completed" or r.get("assessment_status")!="unverified_hypotheses":
            return []
        now=int(self.clock())
        result=[]
        for index,finding in enumerate(r["findings"]):
            record={"schema":1,"actor":actor,"request_id":outcome["id"],"index":index,
                    "payload_hash":digest(payload),"reported_model":outcome["reported_model"],
                    "scope":r["scope"],"finding":finding,"unknowns":r["unknowns"],
                    "evidence_hash":digest(finding["evidence"]),"issued":now,"expires":now+RECEIPT_SECONDS}
            result.append({"record":record,"signature":self.signature(record)})
        return result

    def verify_receipt(self,actor,receipt):
        try:
            if not isinstance(receipt,dict) or set(receipt)!={"record","signature"}:
                raise ValueError()
            record=receipt["record"]
            signature=receipt["signature"]
            if not isinstance(signature,str) or not HEX.fullmatch(signature):
                raise ValueError()
            if not hmac.compare_digest(self.signature(record),signature):
                raise ValueError()
            if record["actor"]!=actor or record["schema"]!=1:
                raise ValueError()
            if not record["issued"]<=int(self.clock())<record["expires"]:
                raise ReviewError("receipt_expired")
            if record["scope"]["repository"] not in self.allowed or record["evidence_hash"]!=digest(record["finding"]["evidence"]):
                raise ValueError()
            # The signature is local provenance, not a provider signature.
            return record
        except ReviewError:
            raise
        except (ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError):
            raise ReviewError("invalid_receipt") from None

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        c=sqlite3.connect(self.path,timeout=5)
        c.row_factory=sqlite3.Row
        try:
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA secure_delete=ON")
            c.execute("BEGIN IMMEDIATE")
            version=c.execute("PRAGMA user_version").fetchone()[0]
            if version==0:
                c.execute("""CREATE TABLE reviews (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, repository TEXT NOT NULL,
                    revision INTEGER NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','accepted','rejected')),
                    created INTEGER NOT NULL, expires INTEGER NOT NULL
                )""")
                c.execute("""CREATE TABLE revisions (
                    review_id TEXT NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
                    revision INTEGER NOT NULL, record TEXT NOT NULL, record_hash TEXT NOT NULL,
                    submitted INTEGER NOT NULL, reviewer TEXT, decision TEXT, note TEXT, decided INTEGER,
                    PRIMARY KEY(review_id,revision)
                )""")
                c.execute("""CREATE TABLE used_receipts (
                    request_id TEXT NOT NULL, finding_index INTEGER NOT NULL, expires INTEGER NOT NULL,
                    PRIMARY KEY(request_id,finding_index)
                )""")
                c.execute("PRAGMA user_version=1")
                version=1
            if version==1:
                c.execute("""CREATE TABLE critique_attempts (
                    id TEXT PRIMARY KEY, actor TEXT NOT NULL, review_id TEXT NOT NULL,
                    revision INTEGER NOT NULL, record_hash TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL, created INTEGER NOT NULL, attempted INTEGER, finished INTEGER,
                    result_hash TEXT, usage TEXT, error TEXT, reported_model TEXT
                )""")
                c.execute("CREATE INDEX critique_attempt_time ON critique_attempts(attempted)")
                c.execute("""CREATE TABLE critiques (
                    id TEXT PRIMARY KEY, review_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    record_hash TEXT NOT NULL, actor TEXT NOT NULL, result TEXT NOT NULL,
                    result_hash TEXT NOT NULL, reported_model TEXT NOT NULL, retained INTEGER NOT NULL,
                    FOREIGN KEY(review_id,revision) REFERENCES revisions(review_id,revision) ON DELETE CASCADE
                )""")
                c.execute("PRAGMA user_version=2")
                version=2
            if version==2:
                c.execute("""CREATE TABLE synthesis_notes (
                    review_id TEXT NOT NULL, revision INTEGER NOT NULL, sequence INTEGER NOT NULL,
                    actor TEXT NOT NULL, disposition TEXT NOT NULL, note TEXT NOT NULL,
                    snapshot_hash TEXT NOT NULL, binding TEXT NOT NULL, created INTEGER NOT NULL,
                    PRIMARY KEY(review_id,revision,sequence),
                    FOREIGN KEY(review_id,revision) REFERENCES revisions(review_id,revision) ON DELETE CASCADE
                )""")
                c.execute("PRAGMA user_version=3")
                version=3
            if version==3:
                c.execute("""CREATE TABLE project_memory (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, repository TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('human_note','review_reference')),
                    title TEXT, body TEXT, source TEXT,
                    review_id TEXT, revision INTEGER, record_hash TEXT,
                    content_hash TEXT NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
                    verifier TEXT, verification TEXT, verified_at INTEGER,
                    UNIQUE(owner,content_hash),
                    FOREIGN KEY(review_id,revision) REFERENCES revisions(review_id,revision) ON DELETE CASCADE,
                    CHECK((kind='human_note' AND title IS NOT NULL AND body IS NOT NULL AND source IS NOT NULL
                           AND review_id IS NULL AND revision IS NULL AND record_hash IS NULL)
                          OR (kind='review_reference' AND title IS NULL AND body IS NULL AND source IS NULL
                           AND review_id IS NOT NULL AND revision IS NOT NULL AND record_hash IS NOT NULL))
                )""")
                c.execute("PRAGMA user_version=4")
            elif version!=4:
                raise ReviewError("unsupported_schema")
            now=int(self.clock())
            c.execute("DELETE FROM reviews WHERE expires<=?",(now,))
            c.execute("DELETE FROM project_memory WHERE expires<=?",(now,))
            c.execute("DELETE FROM used_receipts WHERE expires<=?",(now,))
            c.execute("DELETE FROM critique_attempts WHERE created<=? AND (attempted IS NULL OR attempted<=?)",(now-RETENTION_SECONDS,now-RETENTION_SECONDS))
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def visible(self,row,actor,role):
        return row is not None and (row["owner"]==actor or role in ("reviewer","admin"))

    def get_row(self,c,rid,actor,role):
        row=c.execute("SELECT * FROM reviews WHERE id=?",(rid,)).fetchone()
        if not self.visible(row,actor,role):
            raise ReviewError("not_found")
        return row

    def view(self,c,row):
        versions=[]
        for r in c.execute("SELECT * FROM revisions WHERE review_id=? ORDER BY revision",(row["id"],)):
            item=dict(r)
            item["record"]=json.loads(item["record"])
            if digest(item["record"])!=item["record_hash"]:
                raise ReviewError("record_integrity_mismatch")
            versions.append(item)
        critiques=[]
        for item in c.execute("SELECT * FROM critiques WHERE review_id=? ORDER BY retained,id",(row["id"],)):
            entry=dict(item)
            entry["result"]=json.loads(entry["result"])
            if digest(entry["result"])!=entry["result_hash"]:
                raise ReviewError("record_integrity_mismatch")
            critiques.append(entry)
        comparisons=[]
        try:
            for v in versions:
                result=comparison(row,v,critiques)
                notes=[]
                for n in c.execute("SELECT * FROM synthesis_notes WHERE review_id=? AND revision=? ORDER BY sequence",(row["id"],v["revision"])):
                    entry=dict(n)
                    entry["binding"]=json.loads(entry["binding"])
                    if digest(entry["binding"])!=entry["snapshot_hash"] or entry["binding"]["review_id"]!=row["id"] or entry["binding"]["revision"]!=v["revision"] or entry["binding"]["record_hash"]!=v["record_hash"]:
                        raise ValueError("note_binding_mismatch")
                    entry["current_snapshot"]=entry["snapshot_hash"]==result["snapshot_hash"]
                    notes.append(entry)
                comparisons.append({**result,"notes":notes,"note_sequence":len(notes)})
        except (ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError):
            raise ReviewError("record_integrity_mismatch") from None
        return {**dict(row),"revisions":versions,"critiques":critiques,"comparisons":comparisons,"execution_authorized":False}

    def add_synthesis_note(self,rid,actor,role,revision,snapshot_hash,expected_sequence,disposition,note):
        if role not in ("operator","reviewer","admin"):
            raise ReviewError("permission_denied")
        try:
            validate_note(disposition,note)
        except (ValueError,TypeError,UnicodeError):
            raise ReviewError("invalid_note") from None
        if type(revision) is not int or type(expected_sequence) is not int:
            raise ReviewError("revision_conflict")
        with self.transaction() as c:
            row=self.get_row(c,rid,actor,role)
            if row["revision"]!=revision or row["state"]!="pending":
                raise ReviewError("revision_conflict")
            view=self.view(c,row)
            current=view["comparisons"][-1]
            if current["snapshot_hash"]!=snapshot_hash or current["note_sequence"]!=expected_sequence:
                raise ReviewError("synthesis_conflict")
            if expected_sequence>=MAX_NOTES:
                raise ReviewError("review_capacity")
            c.execute("INSERT INTO synthesis_notes VALUES(?,?,?,?,?,?,?,?,?)",
                      (rid,revision,expected_sequence+1,actor,disposition,note,snapshot_hash,
                       canonical(current["binding"]),int(self.clock())))
            return self.view(c,row)

    def list(self,actor,role):
        with self.transaction() as c:
            rows=c.execute("SELECT * FROM reviews ORDER BY created DESC,id DESC").fetchall()
            return {"items":[self.view(c,r) for r in rows if self.visible(r,actor,role)],"retention_days":90,"execution_authorized":False}

    def consume(self,c,record):
        try:
            c.execute("INSERT INTO used_receipts VALUES(?,?,?)",(record["request_id"],record["index"],record["expires"]))
        except sqlite3.IntegrityError:
            raise ReviewError("receipt_consumed") from None

    def submit(self,actor,receipt,rid=None,expected_revision=None):
        with self.transaction() as c:
            record=self.verify_receipt(actor,receipt)
            now=int(self.clock())
            repo=record["scope"]["repository"]
            if rid is None:
                if c.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]>=CAPACITY:
                    raise ReviewError("review_capacity")
                rid=str(uuid4())
                revision=1
                c.execute("INSERT INTO reviews VALUES(?,?,?,?,'pending',?,?)",
                          (rid,actor,repo,revision,now,now+RETENTION_SECONDS))
            else:
                row=self.get_row(c,rid,actor,"operator")
                if row["owner"]!=actor or row["state"]!="rejected" or row["revision"]!=expected_revision or row["repository"]!=repo:
                    raise ReviewError("revision_conflict")
                revision=row["revision"]+1
                if revision>MAX_REVISIONS:
                    raise ReviewError("revision_limit")
                c.execute("UPDATE reviews SET revision=?,state='pending' WHERE id=?",(revision,rid))
            self.consume(c,record)
            c.execute("INSERT INTO revisions(review_id,revision,record,record_hash,submitted) VALUES(?,?,?,?,?)",
                      (rid,revision,canonical(record),digest(record),now))
            return self.view(c,c.execute("SELECT * FROM reviews WHERE id=?",(rid,)).fetchone())

    def decide(self,rid,actor,role,revision,record_hash,decision,note):
        if role not in ("reviewer","admin"):
            raise ReviewError("permission_denied")
        if type(revision) is not int or decision not in ("accepted","rejected"):
            raise ReviewError("invalid_decision")
        try:
            bounded_text(note,500)
        except (ValueError,UnicodeError):
            raise ReviewError("invalid_note") from None
        if SECRET_PATTERN.search(note):
            raise ReviewError("possible_secret_detected")
        with self.transaction() as c:
            row=self.get_row(c,rid,actor,role)
            if row["owner"]==actor:
                raise ReviewError("self_review_denied")
            if row["revision"]!=revision or row["state"]!="pending":
                raise ReviewError("revision_conflict")
            current=c.execute("SELECT record,record_hash FROM revisions WHERE review_id=? AND revision=?",(rid,revision)).fetchone()
            if current["record_hash"]!=record_hash or digest(json.loads(current["record"]))!=record_hash:
                raise ReviewError("record_integrity_mismatch")
            c.execute("UPDATE revisions SET reviewer=?,decision=?,note=?,decided=? WHERE review_id=? AND revision=?",
                      (actor,decision,note,int(self.clock()),rid,revision))
            c.execute("UPDATE reviews SET state=? WHERE id=?",(decision,rid))
            return self.view(c,c.execute("SELECT * FROM reviews WHERE id=?",(rid,)).fetchone())

    def delete(self,rid,actor,role):
        with self.transaction() as c:
            row=self.get_row(c,rid,actor,role)
            if row["owner"]!=actor and role!="admin":
                raise ReviewError("permission_denied")
            c.execute("DELETE FROM reviews WHERE id=?",(rid,))
            return {"deleted":True,"id":rid}
