"""List all browser-level targets (including OOPIFs / iframes) via the browser endpoint."""
import json
import sys
import urllib.request

import websocket

PORT = 9222


def browser_ws():
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=5) as r:
        return json.loads(r.read().decode())["webSocketDebuggerUrl"]


class B:
    def __init__(self, url):
        self.ws = websocket.create_connection(url, timeout=15, suppress_origin=True,
                                              max_size=100 * 1024 * 1024)
        self.i = 0
        self.sessions = {}

    def send(self, method, params=None, session_id=None):
        self.i += 1
        mid = self.i
        msg = {"id": mid, "method": method, "params": params or {}}
        if session_id:
            msg["sessionId"] = session_id
        self.ws.send(json.dumps(msg))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == mid:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})
            if m.get("method") == "Target.attachedToTarget":
                p = m["params"]
                self.sessions[p["targetInfo"]["targetId"]] = p["sessionId"]

    def attach(self, target_id):
        r = self.send("Target.attachToTarget", {"targetId": target_id, "flatten": True})
        sid = r["sessionId"]
        self.sessions[target_id] = sid
        return sid


if __name__ == "__main__":
    b = B(browser_ws())
    r = b.send("Target.getTargets")
    for t in r["targetInfos"]:
        print(t["type"], "|", t["targetId"][:12], "|", t.get("title", "")[:34],
              "|", t["url"][:95])
