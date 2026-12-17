"""Deterministic comparison of retained advice, never a truth or consensus score."""
from nexus.planning import digest, SECRET_PATTERN
from nexus.engineering_review import bounded_text
from nexus.critique_schema import validate, SCHEMA
import json

MAX_NOTES=12
DISPOSITIONS=("investigate","defer","propose_followup")


def comparison(row,version,critiques):
    record=version["record"]
    finding=record["finding"]
    evidence=finding["evidence"]
    if digest(evidence)!=record["evidence_hash"]:
        raise ValueError("evidence_hash_mismatch")
    points=[]
    unknowns=[{"source":"analyst","text":v} for v in record["unknowns"]]
    verification=[{"source":"analyst","text":finding["verification"]}]
    identities=[]
    for c in sorted(critiques,key=lambda x:x["id"]):
        if c["revision"]!=version["revision"]:
            continue
        if c["record_hash"]!=version["record_hash"] or digest(c["result"])!=c["result_hash"]:
            raise ValueError("critique_binding_mismatch")
        result=c["result"]
        # Revalidate stored references, not only the JSON checksum.
        original={k:result[k] for k in SCHEMA["required"]}
        validated=validate(original,{"input":json.dumps({"finding":finding})},SECRET_PATTERN)
        if validated!=result:
            raise ValueError("critique_schema_mismatch")
        source={"critique_id":c["id"],"actor":c["actor"],"model":c["reported_model"]}
        identities.append({**source,"result_hash":c["result_hash"]})
        for group in ("agreements","disagreements"):
            for p in result[group]:
                points.append({**source,"kind":group,"reason":p["reason"],"reference":p["reference"]})
        unknowns.extend({**source,"text":v} for v in result["unknowns"])
        verification.extend({**source,"text":v} for v in result["verification"])
    binding={"schema":1,"review_id":row["id"],"revision":version["revision"],
             "record_hash":version["record_hash"],"critiques":identities}
    return {"binding":binding,"snapshot_hash":digest(binding),
            "scope":record["scope"],"evidence":evidence,"analyst_model":record["reported_model"],
            "hypothesis":finding["rationale"],"proposal":finding["proposal"],
            "points":points,"unknowns":unknowns,"verification":verification,
            "state":"no_retained_critique" if not identities else "disagreement_present" if any(p["kind"]=="disagreements" for p in points) else "no_explicit_disagreement",
            "independent_evidence":False,"execution_authorized":False}


def validate_note(disposition,note):
    if disposition not in DISPOSITIONS:
        raise ValueError("invalid_disposition")
    bounded_text(note,800)
    if SECRET_PATTERN.search(note):
        raise ValueError("possible_secret_detected")
