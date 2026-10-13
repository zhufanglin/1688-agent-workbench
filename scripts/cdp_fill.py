"""Type into a React-controlled input over CDP (real click + real keystrokes).

Reliable where `element.value = x` is not: React ignores direct value writes.

Usage:
    python cdp_fill.py <pagePrefix> <framePrefix|MAIN> <finderJS> <text> [--no-clear]

<finderJS> must be a JS expression evaluating to the target element.
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

page_prefix, frame_prefix, finder, text = sys.argv[1:5]
no_clear = "--no-clear" in sys.argv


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


t = next(x for x in targets() if x["id"].startswith(page_prefix))
c = CDP(t["webSocketDebuggerUrl"], timeout=40)
c.send("Runtime.enable")
c.send("Page.enable")

ctx = None
if frame_prefix != "MAIN":
    ctx = c.send("Page.createIsolatedWorld",
                 {"frameId": frame_id_of(c, frame_prefix), "worldName": "filler"})["executionContextId"]

p = {"returnByValue": True, "userGesture": True}
if ctx:
    p["contextId"] = ctx

rect = c.send("Runtime.evaluate", dict(p, expression=f"""
(() => {{
  const el = ({finder});
  if (!el) return null;
  el.scrollIntoView({{block: 'center'}});
  const r = el.getBoundingClientRect();
  const f = el.ownerDocument.defaultView.frameElement;
  let ox = 0, oy = 0;
  if (f) {{ const fr = f.getBoundingClientRect(); ox = fr.x; oy = fr.y; }}
  return {{ x: r.x + r.width / 2 + ox, y: r.y + r.height / 2 + oy,
            before: el.value, ph: el.placeholder || '' }};
}})()
"""))["result"].get("value")
if not rect:
    raise SystemExit("input not found")
print("before:", json.dumps(rect, ensure_ascii=False))

x, y = rect["x"], rect["y"]
for etype, buttons in (("mouseMoved", 0), ("mousePressed", 1), ("mouseReleased", 0)):
    c.send("Input.dispatchMouseEvent", {"type": etype, "x": x, "y": y,
                                        "button": "left" if etype != "mouseMoved" else "none",
                                        "buttons": buttons, "clickCount": 1})
    time.sleep(0.06)

if not no_clear:
    # Ctrl+A then Delete
    for ktype in ("rawKeyDown", "keyUp"):
        c.send("Input.dispatchKeyEvent", {
            "type": ktype, "modifiers": 2, "key": "a", "code": "KeyA",
            "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65})
    for ktype in ("rawKeyDown", "keyUp"):
        c.send("Input.dispatchKeyEvent", {
            "type": ktype, "key": "Backspace", "code": "Backspace",
            "windowsVirtualKeyCode": 8, "nativeVirtualKeyCode": 8})

c.send("Input.insertText", {"text": text})
time.sleep(0.4)

after = c.send("Runtime.evaluate", dict(p, expression=f"""
(() => {{
  const el = ({finder});
  return el ? el.value : null;
}})()
"""))["result"].get("value")

# blur so React commits the value
for ktype in ("rawKeyDown", "keyUp"):
    c.send("Input.dispatchKeyEvent", {"type": ktype, "key": "Tab", "code": "Tab",
                                      "windowsVirtualKeyCode": 9, "nativeVirtualKeyCode": 9})
print("typed:", json.dumps(text, ensure_ascii=False), "-> after:", json.dumps(after, ensure_ascii=False))
c.close()
