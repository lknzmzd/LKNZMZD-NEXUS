"""Bounded Docker daemon observations. Exit 137 alone never establishes OOM."""
import json
import re
from time import monotonic, sleep, time_ns

CID=re.compile(r"[a-f0-9]{64}",re.ASCII)
IMAGE=re.compile(r"sha256:[a-f0-9]{64}",re.ASCII)


def inspect_state(raw,cid,image,runtime):
    item,=json.loads(raw)
    if item["Id"]!=cid or item["Image"]!=image or item["HostConfig"]["Runtime"]!=runtime:
        raise ValueError("termination_binding_mismatch")
    state=item["State"]
    if state["Status"]!="exited" or state["Running"] is not False:
        return None
    if type(state["ExitCode"]) is not int or not 0<=state["ExitCode"]<=255 or type(state["OOMKilled"]) is not bool:
        raise ValueError("invalid_termination")
    return {"exit_code":state["ExitCode"],"oom_killed":state["OOMKilled"]},bool(state.get("Error"))


def event_summary(raw,cid,since_ns,until_ns):
    """Only exact local container events in the bounded execution window; never emit attributes."""
    if len(raw)>16384 or not CID.fullmatch(cid) or since_ns>until_ns:
        raise ValueError("invalid_event_window")
    lines=raw.splitlines()
    if len(lines)>32:
        raise ValueError("event_count_limit")
    events=[]
    for line in lines:
        item=json.loads(line)
        if item.get("Type")!="container" or item.get("scope")!="local" or item.get("Actor",{}).get("ID")!=cid:
            raise ValueError("event_binding_mismatch")
        stamp=item.get("timeNano")
        action=item.get("Action")
        if type(stamp) is not int or not since_ns<=stamp<=until_ns or action not in ("start","oom","die"):
            raise ValueError("event_window_mismatch")
        if events and stamp<events[-1][0]:
            raise ValueError("event_order_mismatch")
        exit_code=None
        if action=="die":
            exit_code=item["Actor"].get("Attributes",{}).get("exitCode")
            if not isinstance(exit_code,str) or not re.fullmatch(r"[0-9]{1,3}",exit_code):
                raise ValueError("invalid_die_event")
        events.append((stamp,action,exit_code))
    start=[t for t,a,_ in events if a=="start"]
    oom=[t for t,a,_ in events if a=="oom"]
    die=[(t,e) for t,a,e in events if a=="die"]
    return {"state":"observed","event_count":len(events),"start_events":len(start),
            "oom_events":len(oom),"die_events":len(die),
            "ordered_oom_then_exit_137":len(start)==1 and len(die)==1 and die[0][1]=="137" and any(start[0]<=t<=die[0][0] for t in oom)}


def observe_termination(call,cid,image,runtime,since_ns,*,error_type,clock=monotonic,wall=time_ns,pause=sleep):
    if not CID.fullmatch(cid) or not IMAGE.fullmatch(image) or runtime not in ("runc","runsc"):
        raise ValueError("invalid_termination_binding")
    # Bounded observation after worker exit, not a workload retry or timeout extension.
    deadline=clock()+2.0
    samples=[]
    last=None
    runtime_error=False
    for _ in range(10):
        remaining=deadline-clock()
        if remaining<=0:
            break
        try:
            observed=inspect_state(call(["container","inspect",cid],timeout=min(0.5,remaining)),cid,image,runtime)
            if observed is not None:
                state,runtime_error=observed
                if last is not None and state["exit_code"]!=last["exit_code"]:
                    return None,False,{"state":"inconsistent","samples":samples,"events":{"state":"unavailable"}}
                last=state
                samples.append(state["oom_killed"])
                if state["exit_code"]!=137 or state["oom_killed"]:
                    break
        except (error_type,ValueError,TypeError,KeyError,AttributeError,UnicodeError):
            pass
        pause(min(.15,max(0,deadline-clock())))
    result={"state":"observed" if last else "unavailable","samples":samples,
            "events":{"state":"not_requested"}}
    if last and last["exit_code"]==137:
        # Docker retains a bounded recent event history. Missing events are not evidence of no OOM.
        until=wall()+200_000_000
        def stamp(ns):
            return str(ns//1_000_000_000)+"."+str(ns%1_000_000_000).zfill(9)
        try:
            raw=call(["events","--since",stamp(since_ns),"--until",stamp(until),
                      "--filter","type=container","--filter","container="+cid,
                      "--filter","event=start","--filter","event=oom","--filter","event=die",
                      "--format","{{json .}}"],timeout=2,cap=16384)
            result["events"]=event_summary(raw,cid,since_ns,until)
        except (error_type,ValueError,TypeError,KeyError,AttributeError,UnicodeError):
            result["events"]={"state":"unavailable"}
    return last,runtime_error,result
