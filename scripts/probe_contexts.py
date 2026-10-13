"""Find the execution context of the picman picker iframe inside a page target."""
import json
import sys

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

TARGET_ID = sys.argv[1] if len(sys.argv) > 1 else "96AB44B17954"

t = next(x for x in targets() if x["id"].startswith(TARGET_ID))
c = CDP(t["webSocketDebuggerUrl"], timeout=15)
c.send("Runtime.enable")
c.send("Page.enable")
c.eval("1+1")
evs = c.drain(1.5)
ctxs = []
for e in evs:
    if e.get("method") == "Runtime.executionContextCreated":
        ctx = e["params"]["context"]
        ctxs.append({"id": ctx["id"], "origin": ctx.get("origin", ""),
                     "name": ctx.get("name", ""),
                     "aux": ctx.get("auxData", {}).get("frameId", "")[:12]})
print("contexts found:", len(ctxs))
for x in ctxs:
    print(" ", x["id"], "|", x["origin"][:55], "|", x["name"][:20], "|", x["aux"])

tree = c.send("Page.getFrameTree")
def walk(f, d=0):
    fr = f["frame"]
    print("  " * d, fr["id"][:12], fr["url"][:90])
    for ch in f.get("childFrames", []) or []:
        walk(ch, d + 1)
print("--- frame tree ---")
walk(tree["frameTree"])
c.close()
