import json
import pytest
from sandbox.termination import event_summary,inspect_state,observe_termination

CID="a"*64
IMAGE="sha256:"+"b"*64


def state(oom,code=137,**changes):
    return json.dumps([{"Id":CID,"Image":IMAGE,"HostConfig":{"Runtime":"runc"},
                        "State":{"Status":"exited","Running":False,"ExitCode":code,"OOMKilled":oom},**changes}]).encode()


def event(action,stamp,code=None,cid=CID):
    return {"Type":"container","scope":"local","Action":action,"timeNano":stamp,
            "Actor":{"ID":cid,"Attributes":{"exitCode":code,"private":"never log"}}}


def raw(events):
    return "\n".join(json.dumps(x) for x in events).encode()


def test_event_window_and_order():
    result=event_summary(raw([event("start",100),event("oom",110),event("die",120,"137")]),CID,90,130)
    assert result["ordered_oom_then_exit_137"]
    assert "private" not in str(result)
    assert not event_summary(raw([event("start",100),event("die",120,"137")]),CID,90,130)["ordered_oom_then_exit_137"]
    assert not event_summary(raw([event("start",100),event("oom",110),event("die",120,"1")]),CID,90,130)["ordered_oom_then_exit_137"]


@pytest.mark.parametrize("events",[
    [event("oom",110,cid="c"*64)],[event("oom",89)],[event("oom",131)],
    [event("oom",120),event("start",100)],[event("kill",110)], [event("die",110,None)],
])
def test_bad_event_evidence(events):
    with pytest.raises(ValueError):
        event_summary(raw(events),CID,90,130)


def test_inspect_binding_and_strict_types():
    assert inspect_state(state(False),CID,IMAGE,"runc")[0]=={"exit_code":137,"oom_killed":False}
    for data in (state(True,Id="c"*64),state(True,Image="sha256:"+"c"*64),state(True,HostConfig={"Runtime":"runsc"}),state(1),state(True,True)):
        with pytest.raises(ValueError):
            inspect_state(data,CID,IMAGE,"runc")


class Failure(Exception):
    pass


def test_late_oom_state_is_observed_not_invented():
    replies=iter([state(False),state(False),state(True)])
    def call(args,**kw):
        assert CID in args or "container="+CID in args
        if args[0]=="events":
            return raw([event("start",100),event("oom",110),event("die",120,"137")])
        return next(replies)
    final,_,obs=observe_termination(call,CID,IMAGE,"runc",90,error_type=Failure,clock=lambda:0,wall=lambda:130,pause=lambda _:None)
    assert final=={"exit_code":137,"oom_killed":True}
    assert obs["samples"]==[False,False,True]
    assert obs["events"]["ordered_oom_then_exit_137"]


def test_exit_137_and_events_do_not_override_false_state():
    def call(args,**kw):
        if args[0]=="events":
            return raw([event("start",100),event("oom",110),event("die",120,"137")])
        return state(False)
    final,_,obs=observe_termination(call,CID,IMAGE,"runc",90,error_type=Failure,clock=lambda:0,wall=lambda:130,pause=lambda _:None)
    assert final=={"exit_code":137,"oom_killed":False}
    assert len(obs["samples"])==10 and obs["events"]["ordered_oom_then_exit_137"]


def test_daemon_failure_and_inconsistent_exit_fail_closed():
    def call(args,**kw):
        raise Failure()
    final,_,obs=observe_termination(call,CID,IMAGE,"runc",90,error_type=Failure,clock=lambda:0,pause=lambda _:None)
    assert final is None and obs["state"]=="unavailable"
    replies=iter([state(False),state(False,1)])
    final,_,obs=observe_termination(lambda *a,**k:next(replies),CID,IMAGE,"runc",90,error_type=Failure,clock=lambda:0,pause=lambda _:None)
    assert final is None and obs["state"]=="inconsistent"
