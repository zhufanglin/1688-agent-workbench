"""Probe every draft tab: which one is visible, what dialogs/masks it has."""
import sys

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

PROBE = r"""
(() => {
  const vis = document.visibilityState;
  const masks = [...document.querySelectorAll('div,section')].filter(e => {
    const s = getComputedStyle(e);
    const r = e.getBoundingClientRect();
    return (s.position === 'fixed' || s.position === 'absolute')
      && r.width > 300 && r.height > 150
      && (parseInt(s.zIndex || '0', 10) >= 100)
      && s.display !== 'none' && s.visibility !== 'hidden';
  }).map(e => ({
    cls: String(e.className).slice(0, 60),
    z: getComputedStyle(e).zIndex,
    w: Math.round(e.getBoundingClientRect().width),
    h: Math.round(e.getBoundingClientRect().height),
    text: (e.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 90)
  })).filter(o => o.text.length > 2);
  const fileInputs = [...document.querySelectorAll('input[type=file]')].length;
  return { vis, masks: masks.slice(0, 6), fileInputs,
           mainImgText: ([...document.querySelectorAll('*')]
             .find(e => e.textContent === '添加图片') ? 'found' : 'none') };
})()
"""

for t in targets():
    if t.get("type") != "page" or "publish.htm" not in t.get("url", ""):
        continue
    try:
        c = CDP(t["webSocketDebuggerUrl"], timeout=10)
        r = c.eval(PROBE)
        c.close()
    except Exception as e:  # noqa: BLE001
        print(t["id"][:12], "ERR", str(e)[:80])
        continue
    print("=" * 70)
    print(t["id"][:12], t["url"].split("?")[1][:40] if "?" in t["url"] else "")
    print("  visibility:", r["vis"], "| file inputs:", r["fileInputs"], "| 添加图片:", r["mainImgText"])
    for m in r["masks"]:
        print("   mask", m["z"], f'{m["w"]}x{m["h"]}', m["cls"], "|", m["text"][:80])
