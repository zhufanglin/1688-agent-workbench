"""Cold-load the draft in a fresh tab while capturing XHR payloads.

Question answered: does 1688 store 发货地址 / 运费模板 / 发货时间 on the server for
a DRAFT, or does the 保存草稿 endpoint accept them but drop them?

Usage: python cdp_server_check.py <needle> [needle ...]
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_browser import B, browser_ws  # noqa: E402

DRAFT = "https://offer-new.1688.com/popular/publish.htm?draftId=6aa66093e4b0b49e2e8873c4"
needles = sys.argv[1:]

b = B(browser_ws())
# close the stuck tab first
for tid, sid in list(b.sessions.items()):
    pass
r = b.send("Target.getTargets")
for t in r["targetInfos"]:
    if t["targetId"].startswith("CC4076DF2C0E"):
        b.send("Target.closeTarget", {"targetId": t["targetId"]})
        print("closed stuck tab CC4076DF2C0E")

tid = b.send("Target.createTarget", {"url": "about:blank"})["targetId"]
sid = b.attach(tid)
print("new tab:", tid[:12])

resp = {}


def collect():
    """Read frames off the browser socket and dispatch by sessionId."""
    end = time.time() + 30
    b.ws.settimeout(1.0)
    while time.time() < end:
        try:
            msg = json.loads(b.ws.recv())
        except Exception:
            continue
        if msg.get("method") == "Network.responseReceived":
            p = msg["params"]
            if p.get("type") in ("XHR", "Fetch", "Document"):
                resp[p["requestId"]] = p["response"]["url"]
        elif msg.get("method") == "Target.attachedToTarget":
            b.sessions[msg["params"]["targetInfo"]["targetId"]] = msg["params"]["sessionId"]


b.send("Network.enable", {"maxPostDataSize": 20 * 1024 * 1024}, session_id=sid)
b.send("Page.enable", {}, session_id=sid)
b.send("Page.navigate", {"url": DRAFT}, session_id=sid)
collect()

print("responses:", len(resp))
hits = 0
for rid, url in resp.items():
    if "1688.com" not in url and "alicdn" not in url:
        continue
    try:
        body = json.loads(json.dumps(b.send("Network.getResponseBody", {"requestId": rid},
                                            session_id=sid)))
    except Exception:
        continue
    text = body.get("body", "")
    if body.get("base64Encoded"):
        continue
    for n in needles:
        if n in text:
            i = text.find(n)
            print("-" * 70)
            print(f"HIT {n} -> {url[:110]}")
            print("   ...", text[max(0, i - 200):i + 200].replace("\n", " "))
            hits += 1
            break
print("=" * 70)
print("hits:", hits, "| tab:", tid[:12])
b.ws.settimeout(15)
b.close() if hasattr(b, "close") else None
