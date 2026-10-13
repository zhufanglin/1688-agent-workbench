"""Evaluate JS inside the picman picker iframe (cross-origin child frame) via CDP.

Usage:
    python cdp_frame.py <pageTargetPrefix> <frameIdPrefix> "<js expression>"
"""
import json
import sys

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

page_prefix = sys.argv[1]
frame_prefix = sys.argv[2]
expr = sys.argv[3]


def find_frame(c, prefix, node=None):
    tree = c.send("Page.getFrameTree")
    found = []

    def walk(f):
        if f["frame"]["id"].startswith(prefix):
            found.append(f["frame"]["id"])
        for ch in f.get("childFrames", []) or []:
            walk(ch)

    walk(tree["frameTree"])
    return found[0] if found else None


t = next(x for x in targets() if x["id"].startswith(page_prefix))
c = CDP(t["webSocketDebuggerUrl"], timeout=30)
c.send("Page.enable")
fid = find_frame(c, frame_prefix)
if not fid:
    raise SystemExit("frame not found")
res = c.send("Page.createIsolatedWorld", {"frameId": fid, "worldName": "probe",
                                          "grantUniveralAccess": True})
ctx = res["executionContextId"]
r = c.send("Runtime.evaluate", {"contextId": ctx, "expression": expr,
                                "returnByValue": True, "awaitPromise": True})
if r.get("exceptionDetails"):
    print("EXC:", json.dumps(r["exceptionDetails"], ensure_ascii=False)[:800])
else:
    print(json.dumps(r.get("result", {}).get("value"), ensure_ascii=False, indent=1)[:4000])
c.close()
