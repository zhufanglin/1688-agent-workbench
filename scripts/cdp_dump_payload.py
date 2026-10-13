"""Save the 保存草稿 click and dump the FULL draftSubmit payload to a file.

Usage: python cdp_dump_payload.py <pagePrefix> <outFile> [seconds]
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

page_prefix, out_file = sys.argv[1], sys.argv[2]
wait_s = float(sys.argv[3]) if len(sys.argv) > 3 else 14.0
payloads = []


def sink(msg):
    if msg.get("method") == "Network.requestWillBeSent":
        req = msg["params"]["request"]
        if "draftsubmit" in req["url"].lower() and req.get("postData"):
            payloads.append(req["postData"])


t = next(x for x in targets() if x["id"].startswith(page_prefix))
c = CDP(t["webSocketDebuggerUrl"], timeout=60, event_sink=sink)
c.send("Runtime.enable")
c.send("Network.enable", {"maxPostDataSize": 20 * 1024 * 1024})
c.eval("""(()=>{const b=[...document.querySelectorAll('button')].find(x=>x.offsetParent&&x.textContent.trim()==='我知道了');if(b)b.click();return true})()""")
r = c.eval("""(()=>{const b=document.getElementById('saveDraftButton');b.scrollIntoView({block:'center'});
  const q=b.getBoundingClientRect();return {x:q.x+q.width/2,y:q.y+q.height/2}})()""")
for etype, btn, btns in (("mouseMoved", "none", 0), ("mousePressed", "left", 1), ("mouseReleased", "left", 0)):
    c.send("Input.dispatchMouseEvent", {"type": etype, "x": r["x"], "y": r["y"],
                                        "button": btn, "buttons": btns, "clickCount": 1})
    time.sleep(0.1)
time.sleep(wait_s)

if not payloads:
    raise SystemExit("no draftSubmit payload captured")
body = payloads[-1]
with open(out_file, "w", encoding="utf-8") as fh:
    fh.write(body)
print("saved payload:", len(body), "chars ->", out_file)

# analyse
try:
    data = json.loads(body)
except Exception as e:  # noqa: BLE001
    print("not JSON:", e)
    data = None

if data:
    fv = data.get("formValues", {})
    print("formValues keys:", sorted(fv.keys()))
    for k in ("cbuSendAddress", "freight", "officialLogistics", "buyerProtection",
              "processServiceTrade", "customExtraService"):
        if k in fv:
            print("-" * 60)
            print(k, "=>", json.dumps(fv[k], ensure_ascii=False)[:700])
c.close()
