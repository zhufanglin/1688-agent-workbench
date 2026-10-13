"""诊断：主图一次推 5 张时为什么只选中 4 张。

只读当前页面状态：弹层还开着吗、计数是多少、有没有失败提示、相册最近几张。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222

STATE = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const slots = [...document.querySelectorAll('.module-picture-cover-wrapper')].slice(0, 6)
    .map((slot, i) => ({slot: i + 1, hasImg: !!slot.querySelector('img'),
                        text: (slot.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 20)}));
  const counter = text.match(/要插入的图片\\s*[（(]\\s*(\\d+)\\s*\\/\\s*(\\d+)\\s*[）)]/);
  const dialogs = [...document.querySelectorAll('.ui-dialog,[class*=dialog]')]
    .filter(d => { const r = d.getBoundingClientRect();
                   return r.width > 200 && r.height > 120; })
    .map(d => (d.innerText || '').replace(/\\s+/g, ' ').slice(0, 120));
  const uploadHints = (text.match(/上传[^ ]{0,14}|格式[^ ]{0,10}|过大[^ ]{0,10}|不能超过[^ ]{0,12}/g) || []).slice(0, 8);
  return {
    url: location.href.slice(0, 90),
    draft_id: (location.href.match(/draftId=([0-9a-zA-Z]+)/) || [null, null])[1],
    slots,
    main_image_count: document.querySelectorAll(
      '.module-picture-cover-wrapper img').length,
    picker_open: /要插入的图片/.test(text),
    picker_counter: counter ? {selected: Number(counter[1]), limit: Number(counter[2])} : null,
    dialogs,
    upload_hints: uploadHints,
  };
})()
"""


def main() -> int:
    tabs = [t for t in cdp.list_targets(PORT) if t.get("type") == "page"]
    print("=== 标签页 ===")
    for t in tabs:
        print("  ", t["id"][:8], "|", (t.get("title") or "")[:22], "|", (t.get("url") or "")[:100])

    target = None
    for t in tabs:
        if "publish.htm" in (t.get("url") or "") and "draftId=" not in (t.get("url") or ""):
            target = t
            break
    if target is None:
        target = next((t for t in tabs if "publish.htm" in (t.get("url") or "")), None)
    if target is None:
        print("没有发布页可读")
        return 1

    print()
    print("读：", (target.get("url") or "")[:110])
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        try:
            session.send("Page.bringToFront", timeout=8)
        except cdp.CdpError:
            pass
        time.sleep(1.0)
        print(json.dumps(session.evaluate(STATE, timeout=20), ensure_ascii=False, indent=2))
        try:
            (PROJECT_ROOT / "artifacts" / "main-image-stuck.png").write_bytes(session.screenshot())
            print("截图：artifacts/main-image-stuck.png")
        except Exception as error:  # noqa: BLE001
            print("截图失败：", error)
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
