"""Explicit second-pass AI critique. No human decision or task mutation."""
import hmac
import json
from uuid import uuid4

from nexus.planning import canonical,digest,MODEL,ENDPOINT,MAX_OUTPUT_TOKENS,SECRET_PATTERN,TIMEOUT
from nexus.independent_review import ReviewError,HEX
from nexus.critique_schema import NAME,INSTRUCTIONS,SCHEMA

ATTEMPTS=3
WINDOW=86400
EXPIRY=600


class Critiques:
    def __init__(self,reviews,provider=None):
        self.reviews=reviews
        self.provider=provider

    def now(self):
        return int(self.reviews.clock())

    def current(self,c,actor,role,rid,revision,record_hash):
        if role not in ("operator","reviewer","admin"):
            raise ReviewError("permission_denied")
        row=self.reviews.get_row(c,rid,actor,role)
        if row["revision"]!=revision or row["state"]!="pending":
            raise ReviewError("revision_conflict")
        item=c.execute("SELECT record,record_hash FROM revisions WHERE review_id=? AND revision=?",(rid,revision)).fetchone()
        record=json.loads(item["record"])
        if item["record_hash"]!=record_hash or digest(record)!=record_hash or record["evidence_hash"]!=digest(record["finding"]["evidence"]):
            raise ReviewError("record_integrity_mismatch")
        if record["scope"]["repository"] not in self.reviews.allowed:
            raise ReviewError("permission_denied")
        return record

    def payload(self,record):
        # Exclude usernames, local IDs, reviewer notes, review decisions and timestamps.
        data={"scope":record["scope"],"finding":record["finding"],"unknowns":record["unknowns"]}
        if SECRET_PATTERN.search(json.dumps(data,ensure_ascii=False)):
            raise ReviewError("possible_secret_detected")
        return {"model":MODEL,"instructions":INSTRUCTIONS,"input":canonical(data),"tools":[],"store":False,
                "max_output_tokens":MAX_OUTPUT_TOKENS,
                "text":{"format":{"type":"json_schema","name":NAME,"strict":True,"schema":SCHEMA}}}

    def status(self,role):
        if role not in ("operator","reviewer","admin"):
            raise ReviewError("permission_denied")
        if self.provider is None:
            return {"enabled":False,"attempts_remaining":0,"limit":ATTEMPTS}
        with self.reviews.transaction() as c:
            n=c.execute("SELECT COUNT(*) FROM critique_attempts WHERE attempted>?",(self.now()-WINDOW,)).fetchone()[0]
            return {"enabled":True,"attempts_remaining":max(0,ATTEMPTS-n),"limit":ATTEMPTS}

    def preview(self,actor,role,rid,revision,record_hash):
        if self.provider is None:
            raise ReviewError("critique_disabled")
        with self.reviews.transaction() as c:
            now=self.now()
            record=self.current(c,actor,role,rid,revision,record_hash)
            payload=self.payload(record)
            c.execute("DELETE FROM critique_attempts WHERE status='preview' AND created<=?",(now-EXPIRY,))
            if c.execute("SELECT COUNT(*) FROM critique_attempts WHERE status='preview' AND actor=?",(actor,)).fetchone()[0]>=10:
                raise ReviewError("preview_limit")
            if c.execute("SELECT COUNT(*) FROM critique_attempts").fetchone()[0]>=10000:
                raise ReviewError("review_capacity")
            pid=str(uuid4())
            ph=digest(payload)
            c.execute("""INSERT INTO critique_attempts(id,actor,review_id,revision,record_hash,payload_hash,status,created)
                         VALUES(?,?,?,?,?,?,'preview',?)""",(pid,actor,rid,revision,record_hash,ph,now))
            return {"id":pid,"payload":payload,"payload_hash":ph,"endpoint":ENDPOINT,
                    "expires_at":now+EXPIRY,"notice":"Same model; correlated critique, not independent evidence."}

    def reserve(self,actor,role,pid,expected_hash):
        if self.provider is None:
            raise ReviewError("critique_disabled")
        with self.reviews.transaction() as c:
            now=self.now()
            row=c.execute("SELECT * FROM critique_attempts WHERE id=? AND actor=?",(pid,actor)).fetchone()
            if row is None:
                raise ReviewError("not_found")
            if row["status"]!="preview" or not row["created"]<=now<row["created"]+EXPIRY:
                raise ReviewError("receipt_consumed")
            record=self.current(c,actor,role,row["review_id"],row["revision"],row["record_hash"])
            payload=self.payload(record)
            if digest(payload)!=row["payload_hash"] or expected_hash!=row["payload_hash"]:
                raise ReviewError("record_integrity_mismatch")
            if c.execute("SELECT COUNT(*) FROM critique_attempts WHERE attempted>?",(now-WINDOW,)).fetchone()[0]>=ATTEMPTS:
                raise ReviewError("critique_budget")
            if c.execute("SELECT 1 FROM critique_attempts WHERE status='sending' AND attempted>?",(now-TIMEOUT-30,)).fetchone():
                raise ReviewError("critique_in_progress")
            c.execute("UPDATE critique_attempts SET status='sending',attempted=? WHERE id=?",(now,pid))
            return payload

    def finish(self,actor,role,pid,outcome):
        with self.reviews.transaction() as c:
            now=self.now()
            row=c.execute("SELECT * FROM critique_attempts WHERE id=? AND actor=? AND status='sending'",(pid,actor)).fetchone()
            if row is None:
                raise ReviewError("not_found")
            try:
                self.current(c,actor,role,row["review_id"],row["revision"],row["record_hash"])
            except ReviewError:
                # The paid attempt remains counted; stale output is not returned or retained.
                outcome={"status":"rejected","error":"revision_changed_during_request","usage":outcome.get("usage")}
            result=outcome.get("result") if outcome["status"]=="completed" else None
            rh=digest(result) if result is not None else None
            c.execute("""UPDATE critique_attempts SET status=?,finished=?,result_hash=?,usage=?,error=?,reported_model=?
                         WHERE id=?""",(outcome["status"],now,rh,canonical(outcome.get("usage")),outcome.get("error"),outcome.get("reported_model"),pid))
            response={"id":pid,**outcome,"execution_authorized":False,"independent_evidence":False}
            if result is not None:
                receipt={"domain":"critique-v1","actor":actor,"id":pid,"review_id":row["review_id"],
                         "revision":row["revision"],"record_hash":row["record_hash"],"payload_hash":row["payload_hash"],
                         "result":result,"result_hash":rh,"reported_model":outcome["reported_model"],"issued":now,"expires":now+EXPIRY}
                response["receipt"]={"record":receipt,"signature":self.reviews.signature(receipt)}
            return response

    def retain(self,actor,role,receipt):
        with self.reviews.transaction() as c:
            now=self.now()
            try:
                r=receipt["record"]
                sig=receipt["signature"]
                if set(receipt)!={"record","signature"} or not isinstance(sig,str) or not HEX.fullmatch(sig) or not hmac.compare_digest(self.reviews.signature(r),sig):
                    raise ValueError()
                if r["domain"]!="critique-v1" or r["actor"]!=actor or digest(r["result"])!=r["result_hash"]:
                    raise ValueError()
                if not r["issued"]<=now<r["expires"]:
                    raise ReviewError("receipt_expired")
            except ReviewError:
                raise
            except (ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError):
                raise ReviewError("invalid_receipt") from None
            self.current(c,actor,role,r["review_id"],r["revision"],r["record_hash"])
            row=c.execute("SELECT * FROM critique_attempts WHERE id=? AND actor=?",(r["id"],actor)).fetchone()
            if row is None or row["status"]!="completed" or any(row[k]!=r[k] for k in ("review_id","revision","record_hash","payload_hash","result_hash","reported_model")):
                raise ReviewError("receipt_consumed")
            if c.execute("SELECT COUNT(*) FROM critiques WHERE review_id=? AND revision=?",(r["review_id"],r["revision"])).fetchone()[0]>=3:
                raise ReviewError("review_capacity")
            c.execute("INSERT INTO critiques VALUES(?,?,?,?,?,?,?,?,?)",(r["id"],r["review_id"],r["revision"],r["record_hash"],actor,
                       canonical(r["result"]),r["result_hash"],r["reported_model"],now))
            c.execute("UPDATE critique_attempts SET status='retained' WHERE id=?",(r["id"],))
            return {"retained":True,"id":r["id"],"execution_authorized":False}
