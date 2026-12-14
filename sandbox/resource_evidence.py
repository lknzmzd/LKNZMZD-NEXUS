"""Bounded host counter observations, not independent attestation."""
from fractions import Fraction
from pathlib import Path
from time import monotonic_ns
from sandbox.host_evidence import read_small, number, container_scope, unified_path, process_identity

FAULTS=("cpu","memory","pids","timeout")
COUNTERS={"cpu.stat":("nr_throttled","throttled_usec"),
          "memory.events":("oom","oom_kill","max"),"pids.events":("max",)}
BINDINGS=("container_id","runtime","image_id","nonce","plan_hash")


def key_values(raw,keys):
    result={}
    for line in raw.splitlines():
        key,value=line.split()
        if key in keys:
            if key in result:
                raise ValueError("duplicate_counter")
            result[key]=number(value)
    if set(result)!=set(keys):
        raise ValueError("missing_counter")
    return result


def scope_observation(info,sample,*,proc=Path("/proc"),root=Path("/sys/fs/cgroup"),clock=monotonic_ns):
    if (info["Id"]!=sample["container_id"] or info["Image"]!=sample["image_id"]
        or info["HostConfig"]["Runtime"]!=sample["runtime"] or info["State"]["Running"] is not True):
        raise ValueError("binding_mismatch")
    pid=info["State"]["Pid"]
    if type(pid) is not int or pid<=0:
        raise ValueError("invalid_pid")
    identity=process_identity(proc,pid)
    path=unified_path(proc,pid)
    parts=container_scope(path,sample["container_id"])
    dirs=[root.joinpath(*parts[:i]) for i in range(1,len(parts)+1)]
    if root.resolve()!=root or any(d.is_symlink() for d in dirs):
        raise ValueError("unsafe_scope")
    scope=dirs[-1]
    counters={name+"."+key:val for name,keys in COUNTERS.items()
              for key,val in key_values(read_small(scope/name),keys).items()}
    caps={"cpu":[],"memory":[],"swap":[],"pids":[]}
    complete=True
    for d in dirs:
        for label,filename in (("cpu","cpu.max"),("memory","memory.max"),("swap","memory.swap.max"),("pids","pids.max")):
            try:
                raw=read_small(d/filename)
                if label=="cpu":
                    q,p=raw.split()
                    period=number(p)
                    if period<=0:
                        raise ValueError("invalid_period")
                    val=None if q=="max" else Fraction(number(q),period)
                else:
                    val=None if raw=="max" else number(raw)
                if val is not None:
                    caps[label].append(val)
            except (OSError,ValueError):
                complete=False
    effective={k:(float(min(v)) if k=="cpu" else min(v)) if v else None for k,v in caps.items()}
    roles={"sentry":0,"gofer":0,"other":0,"unavailable":0}
    try:
        members=read_small(scope/"cgroup.procs").splitlines()
        if len(members)>128:
            raise ValueError("member_limit")
        for member in members:
            try:
                n=number(member)
                if n<=0 or container_scope(unified_path(proc,n),sample["container_id"])!=parts:
                    raise ValueError("member_scope_changed")
                with (proc/str(n)/"cmdline").open("rb") as stream:
                    raw=stream.read(4097)
                if len(raw)>4096:
                    raise ValueError("argv_limit")
                argv=raw.split(b"\0")
                binary=argv[0].rsplit(b"/",1)[-1]
                role="sentry" if binary==b"runsc" and b"boot" in argv else "gofer" if binary==b"runsc" and b"gofer" in argv else "other"
                roles[role]+=1
            except (OSError,ValueError,IndexError):
                roles["unavailable"]+=1
    except (OSError,ValueError):
        roles=None
    if process_identity(proc,pid)!=identity or unified_path(proc,pid)!=path:
        raise ValueError("observation_unstable")
    return {**sample,"counter_sample_ns":clock(),"counters":counters,
            "effective_visible_caps":effective,"ancestor_reads_complete":complete,
            "direct_member_role_counts":roles,"whole_runtime_process_coverage":"unverified"}


def delta(first,last):
    if any(first[k]!=last[k] for k in BINDINGS):
        raise ValueError("series_binding_mismatch")
    if type(first["counter_sample_ns"]) is not int or type(last["counter_sample_ns"]) is not int or last["counter_sample_ns"]<=first["counter_sample_ns"]:
        raise ValueError("series_replay_or_order")
    keys={name+"."+key for name,ks in COUNTERS.items() for key in ks}
    if set(first["counters"])!=keys or set(last["counters"])!=keys:
        raise ValueError("series_schema_mismatch")
    result={}
    for k in keys:
        a,b=first["counters"][k],last["counters"][k]
        if type(a) is not int or type(b) is not int or a<0 or b<a:
            raise ValueError("counter_regression")
        result[k]=b-a
    return result


def summarize(series):
    if len(series)<2:
        return {"state":"unavailable","reason":"insufficient_samples"}
    try:
        for a,b in zip(series,series[1:]):
            delta(a,b)
        return {"state":"observed","samples":len(series),"first":series[0],"last":series[-1],
                "delta":delta(series[0],series[-1])}
    except (KeyError,ValueError,TypeError):
        return {"state":"unavailable","reason":"series_invalid"}


def classify(mode,report):
    if report.get("cleanup")=="not_started":
        return "runtime_unavailable" if report.get("status")=="unavailable" else "not_started"
    if report.get("cleanup")!="verified_absent":
        return "cleanup_unverified"
    series=report.get("resource_series",{})
    d=series.get("delta",{}) if series.get("state")=="observed" else {}
    first,last=series.get("first",{}),series.get("last",{})
    matched=first.get("all_limits_match") is True and last.get("all_limits_match") is True
    if mode=="cpu" and matched and d.get("cpu.stat.nr_throttled",0)>0 and d.get("cpu.stat.throttled_usec",0)>0:
        return "host_cpu_throttling_observed"
    if mode=="pids" and matched and d.get("pids.events.max",0)>0:
        return "host_pid_limit_event_observed"
    if mode=="memory" and matched and d.get("memory.events.oom_kill",0)>0:
        return "host_oom_kill_event_observed"
    if mode=="memory" and report.get("termination")=={"exit_code":137,"oom_killed":True}:
        return "daemon_reported_oom_kill"
    if mode=="timeout" and report.get("error")=="timeout":
        return "launcher_timeout_observed"
    return "enforcement_not_demonstrated"
