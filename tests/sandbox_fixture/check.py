"""Trusted CI-only fault injection image. Never use as a runtime worker."""
import json
import sys
import time

mode = json.load(sys.stdin)["title"]
if mode == "timeout":
    time.sleep(60)
elif mode == "output":
    print("x" * 10000, flush=True)
elif mode == "memory":
    data = bytearray(128 * 1024 * 1024)
    print(len(data), flush=True)
else:
    raise SystemExit(2)
