"""Real (trusted) mouse click helper over CDP.

Usage:
    python cdp_click.py <pagePrefix> <framePrefix|MAIN> <mode> <target> [--text-only]

mode:
    sel   -> target is a CSS selector
    text  -> target is exact visible text (leaf elements)
    id    -> target is an element id (adds '#')
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402


def js_find(mode, target):
    if mode == "js":
        return f"({target})"
    if mode == "sel":
        return f"document.querySelector({json.dumps(target)})"
    if mode == "id":
        return f"document.getElementById({json.dumps(target)})"
    if mode == "text":
        t = json.dumps(target)
        return ("[...document.querySelectorAll('*')]"
                f".find(e => e.children.length === 0 && e.offsetParent && e.textContent.trim() === {t})")
    raise SystemExit("bad mode")


def frame_id_of(c, prefix):
    tree = c.send("Page.getFrameTree")
    hit = []

    def walk(f):
        if f["frame"]["id"].startswith(prefix):
            hit.append(f["frame"]["id"])
        for ch in f.get("childFrames", []) or []:
            walk(ch)

    walk(tree["frameTree"])
    return hit[0] if hit else None


page_prefix, frame_prefix, mode, target = sys.argv[1:5]

t = next(x for x in targets() if x["id"].startswith(page_prefix))
c = CDP(t["webSocketDebuggerUrl"], timeout=40)
c.send("Runtime.enable")
c.send("Page.enable")
c.send("DOM.enable")

if frame_prefix == "MAIN":
    ctx = None
else:
    fid = frame_id_of(c, frame_prefix)
    ctx = c.send("Page.createIsolatedWorld", {"frameId": fid, "worldName": "clicker"})["executionContextId"]

params = {"returnByValue": True, "userGesture": True}
if ctx:
    params["contextId"] = ctx

rect = c.send("Runtime.evaluate", dict(params, expression=f"""
(() => {{
  const el = {js_find(mode, target)};
  if (!el) return null;
  el.scrollIntoView({{block: 'center'}});
  const r = el.getBoundingClientRect();
  const f = el.ownerDocument.defaultView.frameElement;
  let ox = 0, oy = 0;
  if (f) {{ const fr = f.getBoundingClientRect(); ox = fr.x; oy = fr.y; }}
  return {{ x: r.x + r.width / 2 + ox, y: r.y + r.height / 2 + oy,
            w: Math.round(r.width), h: Math.round(r.height),
            text: (el.textContent || '').trim().slice(0, 30),
            tag: el.tagName + '.' + String(el.className).slice(0, 30) }};
}})()
"""))["result"].get("value")

if not rect:
    raise SystemExit(f"element not found: {mode} {target}")
print("target:", json.dumps(rect, ensure_ascii=False))

x, y = rect["x"], rect["y"]
for etype, buttons in (("mouseMoved", 0), ("mousePressed", 1), ("mouseReleased", 0)):
    c.send("Input.dispatchMouseEvent", {
        "type": etype, "x": x, "y": y, "button": "left" if etype != "mouseMoved" else "none",
        "buttons": buttons, "clickCount": 1})
    time.sleep(0.08)
print("clicked at", round(x), round(y))
c.close()
