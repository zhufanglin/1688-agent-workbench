"""Record the draftSubmit request payload while saving.

Usage: python cdp_net.py <pagePrefix> [seconds]
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

page_prefix = sys.argv[1]
wait_s = float(sys.argv[2]) if len(sys.argv) > 2 else 12.0

captured = []


def sink(msg):
    m = msg.get("method")
    if m == "Network.requestWillBeSent":
        req = msg["params"]["request"]
        if "submit" in req["url"].lower() or "draft" in req["url"].lower():
            captured.append({"kind": "REQ", "url": req["url"], "method": req["method"],
                             "postData": req.get("postData") or ""})
    elif m == "Network.responseReceived":
        r = msg["params"]["response"]
        if "submit" in r["url"].lower() or "draft" in r["url"].lower():
            captured.append({"kind": "RESP", "url": r["url"], "status": r["status"]})


t = next(x for x in targets() if x["id"].startswith(page_prefix))
c = CDP(t["webSocketDebuggerUrl"], timeout=60, event_sink=sink)
c.send("Runtime.enable")
c.send("Network.enable", {"maxPostDataSize": 10 * 1024 * 1024})

r = c.eval("""(()=>{const b=document.getElementById('saveDraftButton');if(!b)return null;
  b.scrollIntoView({block:'center'});const r=b.getBoundingClientRect();
  return {x:r.x+r.width/2,y:r.y+r.height/2}})()""")
if not r:
    raise SystemExit("save button not found")
for etype, btn, btns in (("mouseMoved", "none", 0), ("mousePressed", "left", 1), ("mouseReleased", "left", 0)):
    c.send("Input.dispatchMouseEvent", {"type": etype, "x": r["x"], "y": r["y"],
                                        "button": btn, "buttons": btns, "clickCount": 1})
    time.sleep(0.1)
print("clicked save at", round(r["x"]), round(r["y"]))

time.sleep(wait_s)

for item in captured:
    print("=" * 70)
    if item["kind"] == "RESP":
        print("RESP", item["status"], item["url"][:120])
    else:
        print("REQ", item["method"], item["url"][:140])
        pd = item["postData"]
        if pd:
            # 1688 posts form-encoded; print only the keys we care about plus a summary
            keys = ["address", "deliver", "freight", "template", "logistics", "shipping",
                    "weight", "weightUnit", "row", "sku", "title", "catId", "sendGoods"]
            print("  postData length:", len(pd))
            print("  postData head:", pd[:1200])
            for k in keys:
                idx = 0
                hits = 0
                while True:
                    idx = pd.lower().find(k.lower(), idx)
                    if idx < 0 or hits >= 3:
                        break
                    print(f"   ~{k}:", pd[max(0, idx - 40):idx + 90].replace("\n", " "))
                    idx += 1
                    hits += 1
c.close()
