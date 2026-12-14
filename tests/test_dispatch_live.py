"""Actual local TCP + auth + worker protocol + real Docker on disposable CI."""
import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from sandbox.dispatch_client import once
from tests.test_dispatch import build,prepare,propose,approve,sign_in,REPO,HEADERS

pytestmark=pytest.mark.skipif(os.getenv("NEXUS_SANDBOX_LIVE")!="1",reason="disposable Linux CI only")


def test_real_dispatch_over_loopback(tmp_path,monkeypatch):
    image=os.environ["NEXUS_SANDBOX_IMAGE_ID"]
    app,store,dispatch,token=build(tmp_path,monkeypatch,image=image)
    listener=socket.socket()
    listener.bind(("127.0.0.1",0))
    listener.listen(32)
    port=listener.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(app,log_level="warning",access_log=False,proxy_headers=False))
    thread=threading.Thread(target=server.run,kwargs={"sockets":[listener]},daemon=True)
    thread.start()
    try:
        until=time.monotonic()+10
        while not server.started and time.monotonic()<until:
            time.sleep(.02)
        assert server.started
        url=f"http://127.0.0.1:{port}"
        with httpx.Client(base_url=url,trust_env=False,timeout=10) as op, httpx.Client(base_url=url,trust_env=False,timeout=10) as rev, httpx.Client(base_url=url,trust_env=False,timeout=10) as worker:
            sign_in(op,"operator")
            sign_in(rev,"reviewer")
            root=prepare(op,rev)
            j=propose(op,root)
            assert approve(rev,root,j).status_code==200
            monkeypatch.setenv("NEXUS_WORKER_TOKEN",token)
            result=once(worker,token,image,{REPO})
            assert result=={"status":"reported","job_id":j["id"]}
            stored=rev.get(root+"/dispatch").json()["job"]
            assert stored["report"]["cleanup"]=="verified_absent"
            assert all(stored["report"]["evidence"]["probes"].values())
            assert once(worker,token,image,{REPO})=={"status":"no_job"}
            print("Real TCP dispatch: accepted independent approval, one-time lease, fixed worker report and verified cleanup")
    finally:
        server.should_exit=True
        thread.join(timeout=10)
        listener.close()
    assert not thread.is_alive()
