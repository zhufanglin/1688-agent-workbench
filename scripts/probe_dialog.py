"""Inspect the 插入图片 jQuery UI dialog: tabs, iframes, and their reachability."""
import json
import sys

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

TARGET_ID = sys.argv[1] if len(sys.argv) > 1 else "96AB44B17954"

PROBE = r"""
(() => {
  const dlg = document.querySelector('.ui-dialog');
  if (!dlg) return {err: 'no dialog'};
  const iframes = [...dlg.querySelectorAll('iframe')].map(f => {
    const r = f.getBoundingClientRect();
    let inner = null;
    try {
      const d = f.contentDocument;
      inner = d ? (d.documentElement.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 200)
                : 'NO-DOC(cross-origin)';
    } catch (e) { inner = 'THROW:' + e.message.slice(0, 60); }
    return { src: (f.src || '').slice(0, 120), w: Math.round(r.width), h: Math.round(r.height),
             x: Math.round(r.x), y: Math.round(r.y), id: f.id, cls: String(f.className).slice(0, 50),
             inner };
  });
  const clickables = [...dlg.querySelectorAll('a,button,li,span,div')]
    .filter(e => e.offsetParent && e.textContent.trim().length > 0
                 && e.children.length === 0 && e.textContent.trim().length < 12)
    .map(e => e.textContent.trim());
  const fileInputs = [...dlg.querySelectorAll('input[type=file]')].length;
  const r0 = dlg.getBoundingClientRect();
  return { rect: {x: Math.round(r0.x), y: Math.round(r0.y), w: Math.round(r0.width), h: Math.round(r0.height)},
           iframes, texts: [...new Set(clickables)].slice(0, 30), fileInputs,
           outerHead: dlg.outerHTML.slice(0, 400) };
})()
"""

t = None
for x in targets():
    if x["id"].startswith(TARGET_ID):
        t = x
        break
if t is None:
    raise SystemExit("target not found")

c = CDP(t["webSocketDebuggerUrl"], timeout=15)
c.send("Runtime.enable")
res = c.eval(PROBE)
print(json.dumps(res, ensure_ascii=False, indent=1)[:4000])
c.close()
