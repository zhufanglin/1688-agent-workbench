"""Click 保存草稿 and print the draftSubmit response body.

Usage: python cdp_save.py <pagePrefix> [seconds]
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

page_prefix = sys.argv[1]
wait_s = float(sys.argv[2]) if len(sys.argv) > 2 else 12.0
want = []          # requestIds of interest
results = []


def sink(msg):
    m = msg.get("method")
    if m == "Network.responseReceived":
        r = msg["params"]["response"]
        if "draftsubmit" in r["url"].lower() or "qualitycal" in r["url"].lower():
            want.append((msg["params"]["requestId"], r["url"], r["status"]))
    elif m == "Network.loadingFinished":
        pass


t = next(x for x in targets() if x["id"].startswith(page_prefix))
c = CDP(t["webSocketDebuggerUrl"], timeout=60, event_sink=sink)
c.send("Runtime.enable")
c.send("Network.enable", {"maxPostDataSize": 10 * 1024 * 1024})

# dismiss any blocking popover first
c.eval("""(()=>{const b=[...document.querySelectorAll('button')].find(x=>x.offsetParent&&x.textContent.trim()==='我知道了');if(b)b.click();return !!b})()""")

r = c.eval("""(()=>{const b=document.getElementById('saveDraftButton');if(!b)return null;
  b.scrollIntoView({block:'center'});const q=b.getBoundingClientRect();
  return {x:q.x+q.width/2,y:q.y+q.height/2}})()""")
for etype, btn, btns in (("mouseMoved", "none", 0), ("mousePressed", "left", 1), ("mouseReleased", "left", 0)):
    c.send("Input.dispatchMouseEvent", {"type": etype, "x": r["x"], "y": r["y"],
                                        "button": btn, "buttons": btns, "clickCount": 1})
    time.sleep(0.1)
print("clicked 保存草稿 at", round(r["x"]), round(r["y"]))
time.sleep(wait_s)

for rid, url, status in want:
    print("=" * 70)
    print("RESP", status, url.split("?")[0])
    try:
        body = c.send("Network.getResponseBody", {"requestId": rid})
        text = body.get("body", "")
        if body.get("base64Encoded"):
            print("(base64 body, %d chars)" % len(text))
        else:
            print(text[:1500])
    except Exception as e:  # noqa: BLE001
        print("body unavailable:", e)

# post-save toast
print("=" * 70)
print("toasts:", c.eval("""(()=>{const t=[...document.querySelectorAll('[class*=message],[class*=toast],[class*=notification]')]
  .filter(e=>e.offsetParent&&e.innerText.trim()).map(e=>e.innerText.replace(/\\s+/g,' ').slice(0,60));
  const errs=[...new Set([...document.querySelectorAll('*')].filter(e=>e.children.length===0&&e.offsetParent&&/必填|不能为空|不满足/.test(e.textContent)&&e.textContent.trim().length<50).map(e=>e.textContent.trim()))];
  return {msgs:t.slice(0,5),errs}})()"""))
c.close()
