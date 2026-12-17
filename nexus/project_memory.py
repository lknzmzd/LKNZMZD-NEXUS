"""Explicit local project memory. Retrieval is deterministic, never a provider input."""
import json
from uuid import uuid4

from nexus.engineering_review import bounded_text
from nexus.independent_review import ReviewError
from nexus.planning import digest, SECRET_PATTERN

CAPACITY=500
PAGE_SIZE=25
DAYS=(30,90,365)
ROLES=("operator","reviewer","admin")


def clean(value,limit):
    try:
        bounded_text(value,limit)
        if SECRET_PATTERN.search(value):
            raise ValueError()
    except (ValueError,TypeError,UnicodeError):
        raise ReviewError("invalid_memory_text") from None
    return value


class Memory:
    def __init__(self,reviews):
        self.reviews=reviews

    def access(self,role):
        if role not in ROLES:
            raise ReviewError("permission_denied")

    def get(self,c,mid,actor,role):
        self.access(role)
        row=c.execute("SELECT * FROM project_memory WHERE id=?",(mid,)).fetchone()
        if row is None or not self.reviews.visible(row,actor,role):
            raise ReviewError("not_found")
        return row

    def identity(self,row):
        if row["kind"]=="human_note":
            return {k:row[k] for k in ("kind","repository","title","body","source")}
        return {k:row[k] for k in ("kind","repository","review_id","revision","record_hash")}

    def view(self,c,row,actor,role):
        item=dict(row)
        if digest(self.identity(row))!=row["content_hash"]:
            raise ReviewError("record_integrity_mismatch")
        if row["kind"]=="review_reference":
            parent=self.reviews.get_row(c,row["review_id"],actor,role)
            v=c.execute("SELECT * FROM revisions WHERE review_id=? AND revision=?",(row["review_id"],row["revision"])).fetchone()
            if v is None or v["record_hash"]!=row["record_hash"]:
                raise ReviewError("record_integrity_mismatch")
            record=json.loads(v["record"])
            if digest(record)!=row["record_hash"] or record["scope"]["repository"]!=row["repository"] or digest(record["finding"]["evidence"])!=record["evidence_hash"]:
                raise ReviewError("record_integrity_mismatch")
            item.update(title=record["finding"]["title"],body=record["finding"]["rationale"],
                        source={"review_id":row["review_id"],"revision":row["revision"],"record_hash":row["record_hash"],
                                "commit":record["scope"]["commit"],"evidence":record["finding"]["evidence"],
                                "request_id":record["request_id"],"model":record["reported_model"],
                                "review_decision":v["decision"],"current_revision":parent["revision"]==row["revision"]},
                        classification="unverified_ai_hypothesis")
        else:
            item["classification"]="separate_account_verification" if row["verifier"] else "human_observation"
        item["execution_authorized"]=False
        return item

    def insert(self,c,actor,identity,expires):
        if c.execute("SELECT COUNT(*) FROM project_memory").fetchone()[0]>=CAPACITY:
            raise ReviewError("review_capacity")
        h=digest(identity)
        if c.execute("SELECT 1 FROM project_memory WHERE owner=? AND content_hash=?",(actor,h)).fetchone():
            raise ReviewError("memory_duplicate")
        mid=str(uuid4())
        c.execute("""INSERT INTO project_memory(id,owner,repository,kind,title,body,source,review_id,revision,record_hash,content_hash,created,expires)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (mid,actor,identity["repository"],identity["kind"],identity.get("title"),identity.get("body"),identity.get("source"),
                   identity.get("review_id"),identity.get("revision"),identity.get("record_hash"),h,int(self.reviews.clock()),expires))
        return c.execute("SELECT * FROM project_memory WHERE id=?",(mid,)).fetchone()

    def create(self,actor,role,repository,title,body,source,days):
        self.access(role)
        if not isinstance(repository,str) or repository not in self.reviews.allowed:
            raise ReviewError("invalid_memory_repository")
        if type(days) is not int or days not in DAYS:
            raise ReviewError("invalid_retention")
        identity={"kind":"human_note","repository":repository,"title":clean(title,100),
                  "body":clean(body,2000),"source":clean(source,500)}
        with self.reviews.transaction() as c:
            row=self.insert(c,actor,identity,int(self.reviews.clock())+days*86400)
            return self.view(c,row,actor,role)

    def pin(self,actor,role,rid,revision,record_hash):
        self.access(role)
        with self.reviews.transaction() as c:
            parent=self.reviews.get_row(c,rid,actor,role)
            if type(revision) is not int or parent["revision"]!=revision:
                raise ReviewError("revision_conflict")
            if parent["repository"] not in self.reviews.allowed:
                raise ReviewError("invalid_memory_repository")
            identity={"kind":"review_reference","repository":parent["repository"],"review_id":rid,
                      "revision":revision,"record_hash":record_hash}
            row=self.insert(c,actor,identity,parent["expires"])
            # Validation before commit; a mismatch rolls back insertion.
            return self.view(c,row,actor,role)

    def verify(self,actor,role,mid,content_hash,verification):
        if role not in ("reviewer","admin"):
            raise ReviewError("permission_denied")
        verification=clean(verification,800)
        with self.reviews.transaction() as c:
            row=self.get(c,mid,actor,role)
            if row["owner"]==actor:
                raise ReviewError("self_review_denied")
            if row["kind"]!="human_note" or row["verifier"] is not None or row["content_hash"]!=content_hash:
                raise ReviewError("memory_conflict")
            self.view(c,row,actor,role)
            c.execute("UPDATE project_memory SET verifier=?,verification=?,verified_at=? WHERE id=?",
                      (actor,verification,int(self.reviews.clock()),mid))
            return self.view(c,self.get(c,mid,actor,role),actor,role)

    def list(self,actor,role,repository="",query="",classification="",page=1):
        self.access(role)
        if repository and repository not in self.reviews.allowed:
            raise ReviewError("invalid_memory_repository")
        if classification not in ("","human_observation","separate_account_verification","unverified_ai_hypothesis"):
            raise ReviewError("invalid_memory_filter")
        if not isinstance(query,str) or len(query)>100 or type(page) is not int or not 1<=page<=20:
            raise ReviewError("invalid_memory_filter")
        with self.reviews.transaction() as c:
            items=[]
            for row in c.execute("SELECT * FROM project_memory ORDER BY created DESC,id DESC"):
                if not self.reviews.visible(row,actor,role) or (repository and row["repository"]!=repository):
                    continue
                # A demoted reviewer must not retain access to another owner's review via a pin.
                if row["kind"]=="review_reference":
                    parent=c.execute("SELECT * FROM reviews WHERE id=?",(row["review_id"],)).fetchone()
                    if not self.reviews.visible(parent,actor,role):
                        continue
                item=self.view(c,row,actor,role)
                if classification and item["classification"]!=classification:
                    continue
                if query.casefold() not in (" ".join((item["title"],item["body"],item["repository"],json.dumps(item["source"],ensure_ascii=False)))).casefold():
                    continue
                items.append(item)
            start=(page-1)*PAGE_SIZE
            return {"items":items[start:start+PAGE_SIZE],"total":len(items),"page":page,"page_size":PAGE_SIZE,
                    "execution_authorized":False}

    def delete(self,actor,role,mid):
        with self.reviews.transaction() as c:
            row=self.get(c,mid,actor,role)
            if row["owner"]!=actor and role!="admin":
                raise ReviewError("permission_denied")
            c.execute("DELETE FROM project_memory WHERE id=?",(mid,))
            return {"deleted":True,"id":mid}
