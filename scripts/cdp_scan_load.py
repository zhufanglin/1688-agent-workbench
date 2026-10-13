"""Reload the draft page and scan every XHR/fetch response for our test values.

Answers one question: did the server actually STORE 发货地址 / 运费模板 / 发货时间?
If the values show up in the reload payloads, storage works and only the re-render
is missing them.

Usage: python cdp_scan_load.py <pagePrefix> <needle1> [needle2 ...]
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

page_prefix = sys.argv[1]
needles = sys.argv[2:]

seen = {}          # requestId -> url


def sink(msg):
    m = msg.get("method")
    if m == "Network.responseReceived":
        p = msg["params"]
        rt = p.get("type", "")
        if rt in ("XHR", "Fetch", "Document"):
            seen[p["requestId"]] = p["response"]["url"][:150]


t = next(x for x in targets() if x["id"].startswith(page_prefix))
c = CDP(t["webSocketDebuggerUrl"], timeout=90, event_sink=sink)
c.send("Network.enable", {"maxPostDataSize": 20 * 1024 * 1024})
c.send("Page.enable")
c.send("Page.reload", {"ignoreCache": False})
time.sleep(12)

print("captured responses:", len(seen))
hits = 0
for rid, url in seen.items():
    if not any(k in url for k in ("1688.com", "alicdn", "alibaba")):
        continue
    try:
        body = c.send("Network.getResponseBody", {"requestId": rid, "timeout": 8})
    except Exception:
        continue
    text = body.get("body", "")
    if body.get("base64Encoded"):
        continue
    for n in needles:
        if n in text:
            idx = text.find(n)
            print("-" * 70)
            print(f"HIT {n}  in {url}")
            print("   ...", text[max(0, idx - 180):idx + 180].replace("\n", " "))
            hits += 1
            break
print("=" * 70)
print("total hits:", hits)
c.close()
