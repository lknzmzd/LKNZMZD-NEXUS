"""Trusted CI-only bounded fault fixtures, never a dispatch image."""
import json
import sys
import time
import threading

mode=json.load(sys.stdin)["title"]
observed=sys.argv[1:]==["--observe"]
if observed:
    time.sleep(1.5)
if mode=="timeout":
    time.sleep(60)
elif mode=="output":
    print("x"*10000,flush=True)
elif mode=="memory":
    data=bytearray(128*1024*1024)
    if observed:
        time.sleep(1)
    else:
        print(len(data),flush=True)
elif observed and mode=="cpu":
    until=time.monotonic()+2
    while time.monotonic()<until:
        pass
    time.sleep(.5)
elif observed and mode=="pids":
    done=threading.Event()
    threads=[]
    try:
        for _ in range(48):
            t=threading.Thread(target=done.wait,args=(4,))
            try:
                t.start()
            except (RuntimeError,OSError):
                break
            threads.append(t)
        time.sleep(1.5)
    finally:
        done.set()
        for t in threads:
            t.join(timeout=.2)
else:
    raise SystemExit(2)
if observed:
    print('{"fixture":"completed"}',flush=True)
