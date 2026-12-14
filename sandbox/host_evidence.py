"""Bounded host-native observations of a trusted experimental container.

No signature, remote trust, process-tree completeness or production authorization.
"""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from time import time

CID = re.compile(r"[0-9a-f]{64}",re.ASCII)
IMAGE = re.compile(r"sha256:[0-9a-f]{64}",re.ASCII)
NONCE = re.compile(r"[0-9a-f]{32}",re.ASCII)
FIELDS = ("cpu.max","memory.max","memory.swap.max","pids.max","memory.current","pids.current","cgroup.events")
LIMIT = 4096


def read_small(path):
    with path.open("rb") as stream:
        raw = stream.read(LIMIT+1)
    if len(raw)>LIMIT:
        raise ValueError("read_limit")
    return raw.decode("ascii").strip()


def process_identity(proc,pid):
    text=read_small(proc/str(pid)/"stat")
    fields=text[text.rindex(")")+2:].split()
    if len(fields)<20 or not fields[19].isdigit():
        raise ValueError("process_identity_invalid")
    return fields[19]  # Linux proc stat field 22 (starttime)


def unified_path(proc,pid):
    lines=read_small(proc/str(pid)/"cgroup").splitlines()
    paths=[line[3:] for line in lines if line.startswith("0::")]
    if len(paths)!=1:
        raise ValueError("cgroup_v2_missing")
    p=PurePosixPath(paths[0])
    if not p.is_absolute() or ".." in p.parts or p==PurePosixPath("/"):
        raise ValueError("cgroup_path_invalid")
    return p


def container_scope(path,cid):
    parts=path.parts[1:]
    positions=[i for i,p in enumerate(parts) if p in (cid,"docker-"+cid+".scope")]
    if len(positions)!=1:
        raise ValueError("container_scope_mismatch")
    return parts[:positions[0]+1]


def number(value):
    if not re.fullmatch(r"[0-9]{1,20}",value):
        raise ValueError("invalid_counter")
    return int(value)


def snapshot(info,cid,runtime,image,nonce,plan_hash,*,proc=Path("/proc"),root=Path("/sys/fs/cgroup"),clock=time):
    """Inspect-bound sample. No arbitrary path or raw process data leaves this function."""
    if not CID.fullmatch(cid) or not IMAGE.fullmatch(image) or not NONCE.fullmatch(nonce) or not CID.fullmatch(plan_hash):
        raise ValueError("invalid_binding")
    if runtime not in ("runc","runsc") or info.get("Id")!=cid or info.get("Image")!=image or info.get("HostConfig",{}).get("Runtime")!=runtime:
        raise ValueError("inspect_binding_mismatch")
    state=info.get("State",{})
    pid=state.get("Pid")
    if state.get("Running") is not True or type(pid) is not int or pid<=0:
        raise ValueError("container_not_running")
    identity=process_identity(proc,pid)
    path=unified_path(proc,pid)
    scope_parts=container_scope(path,cid)
    scope=root.joinpath(*scope_parts)
    # Scope is the exact ID-named ancestor of the inspected process; no symlinks.
    if root.resolve()!=root or any(root.joinpath(*scope_parts[:i]).is_symlink() for i in range(1,len(scope_parts)+1)):
        raise ValueError("cgroup_path_unsafe")
    raw={name:read_small(scope/name) for name in FIELDS}
    quota,period=raw["cpu.max"].split()
    q,p=number(quota),number(period)
    events=dict(line.split() for line in raw["cgroup.events"].splitlines())
    limits={"cpu_half_core":p>0 and q>0 and q*2==p,
            "memory_64_mib":raw["memory.max"]==str(64*1024*1024),
            "swap_zero":raw["memory.swap.max"]=="0","pids_32":raw["pids.max"]=="32"}
    if process_identity(proc,pid)!=identity or unified_path(proc,pid)!=path or events.get("populated")!="1":
        raise ValueError("observation_unstable")
    return {"schema":1,"container_id":cid,"runtime":runtime,"image_id":image,
            "nonce":nonce,"plan_hash":plan_hash,"sampled_at":int(clock()),
            "scope":"id_named_cgroup_of_inspected_pid","limits":limits,
            "memory_current_bytes":number(raw["memory.current"]),"pids_current":number(raw["pids.current"]),
            "all_limits_match":all(limits.values()),"attestation":"none",
            "whole_runtime_process_coverage":"unverified"}


def plan_digest(plan):
    return hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")).hexdigest()


def validate_binding(sample,*,cid,runtime,image,nonce,plan_hash,seen,now):
    if (sample["container_id"],sample["runtime"],sample["image_id"],sample["nonce"],sample["plan_hash"])!=(cid,runtime,image,nonce,plan_hash):
        raise ValueError("observation_binding_mismatch")
    if type(sample["sampled_at"]) is not int or not 0<=now-sample["sampled_at"]<=30:
        raise ValueError("observation_stale")
    if nonce in seen:
        raise ValueError("observation_replayed")
    seen.add(nonce)
    return sample
