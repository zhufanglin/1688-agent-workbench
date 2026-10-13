"""Minimal CDP client for the 1688 draft page.

Why this exists: the 1688 publish page renders some UI (e.g. the 插入图片 dialog)
into DOM that plain `document.querySelectorAll` / agent-browser `eval` cannot see
(shadow roots / iframes). This client talks raw CDP so we can:
  - walk the full node tree with `pierce=True`
  - dispatch real mouse events at coordinates
  - catch the native file chooser and push files into it

Usage:
    python cdp_client.py targets
    python cdp_client.py tree <keyword>          # dump nodes whose text/attrs contain keyword
    python cdp_client.py files                   # list all input[type=file] in full tree
"""
import json
import sys
import threading
import time
import urllib.request

import websocket

PORT = 9222


def http_json(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=5) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def targets():
    return http_json("/json")


def pick_target(match="draftId"):
    for t in targets():
        if t.get("type") == "page" and match in t.get("url", ""):
            return t
    raise SystemExit(f"no page target matching {match!r}")


class CDP:
    """Threaded CDP client: one reader thread owns the socket.

    A single reader thread is mandatory. Two threads calling `recv()` steal each
    other's frames, which shows up as bogus WebSocketTimeoutException on send().
    """

    def __init__(self, ws_url, timeout=20, event_sink=None):
        # Chrome rejects CDP handshakes that carry an Origin header (403).
        self.ws = websocket.create_connection(ws_url, timeout=timeout,
                                              max_size=200 * 1024 * 1024,
                                              suppress_origin=True)
        # The reader thread blocks in recv() while the page is idle. If the socket
        # keeps a timeout, recv() raises after that idle period and the thread dies,
        # which surfaces later as a bogus "send timed out".
        self.ws.settimeout(None)
        self._id = 0
        self.events = []
        self._pending = {}
        self._lock = threading.Lock()
        self._event_sink = event_sink
        self._alive = True
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self):
        while self._alive:
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                return
            mid = msg.get("id")
            if mid is not None:
                with self._lock:
                    q = self._pending.pop(mid, None)
                if q is not None:   # NOTE: an empty list is falsy — `if q:` would drop every reply
                    q.append(msg)
                continue
            self.events.append(msg)
            if self._event_sink:
                try:
                    self._event_sink(msg)
                except Exception:
                    pass

    def send(self, method, params=None, wait=True, timeout=30):
        with self._lock:
            self._id += 1
            mid = self._id
            q = []
            self._pending[mid] = q
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        if not wait:
            return None
        end = time.time() + timeout
        while time.time() < end:
            if q:
                msg = q[0]
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            time.sleep(0.02)
        raise TimeoutError(f"{method} timed out after {timeout}s")

    def drain(self, seconds=1.0, keep=False):
        """Collect events for a fixed window."""
        start = len(self.events)
        time.sleep(seconds)
        collected = self.events[start:]
        if not keep:
            del self.events[start:]
        return collected

    def close(self):
        self._alive = False
        try:
            self.ws.close()
        except Exception:
            pass

    def eval(self, expr, await_promise=False):
        r = self.send("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": await_promise,
            "userGesture": True,
        })
        if r.get("exceptionDetails"):
            raise RuntimeError(json.dumps(r["exceptionDetails"])[:600])
        return r.get("result", {}).get("value")

    def click_at(self, x, y, click_count=1):
        for etype in ("mouseMoved", "mousePressed", "mouseReleased"):
            p = {"type": etype, "x": x, "y": y, "button": "left",
                 "buttons": 1 if etype == "mousePressed" else 0,
                 "clickCount": click_count}
            if etype == "mouseMoved":
                p["button"] = "none"
            self.send("Input.dispatchMouseEvent", p)


def flatten(node, out=None, depth=0):
    """Depth-first walk of a CDP DOM.Node tree."""
    if out is None:
        out = []
    out.append((depth, node))
    for ch in node.get("children", []) or []:
        flatten(ch, out, depth + 1)
    if node.get("contentDocument"):
        flatten(node["contentDocument"], out, depth + 1)
    for sr in node.get("shadowRoots", []) or []:
        flatten(sr, out, depth + 1)
    return out


def node_text(node):
    parts = []
    for a in node.get("attributes", []) or []:
        parts.append(a)
    return " ".join(parts)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "targets"
    if cmd == "targets":
        for t in targets():
            print(t.get("type"), "|", t.get("title", "")[:30], "|", t.get("url", "")[:80],
                  "|", t.get("id", "")[:20])
        return

    c = CDP(pick_target()["webSocketDebuggerUrl"])
    c.send("DOM.enable")
    c.send("Runtime.enable")

    if cmd == "files":
        doc = c.send("DOM.getDocument", {"depth": -1, "pierce": True})
        for depth, n in flatten(doc["root"]):
            if n.get("nodeName") == "INPUT":
                attrs = node_text(n)
                if "file" in attrs.lower():
                    print(f"[{n['nodeId']}] depth={depth} {attrs[:200]}")
    elif cmd == "tree":
        kw = sys.argv[2]
        doc = c.send("DOM.getDocument", {"depth": -1, "pierce": True})
        hits = 0
        for depth, n in flatten(doc["root"]):
            blob = node_text(n) + (n.get("nodeValue") or "")
            if kw in blob:
                print(f"[{n['nodeId']}] <{n.get('nodeName')}> depth={depth} {blob[:300]}")
                hits += 1
                if hits > 40:
                    break
        print("hits:", hits)
    elif cmd == "eval":
        print(json.dumps(c.eval(sys.argv[2]), ensure_ascii=False))
    c.close()


if __name__ == "__main__":
    main()
