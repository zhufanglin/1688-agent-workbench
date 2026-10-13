"""受控实验：主图弹层一次推 5 张，逐秒看队列里每一张的进展。

当前页面上 5 个主图槽都是空的，正好用来复现"只选中 4 张"。
**不点「插入图片」、不保存** —— 改动只在这张未保存的表单里，关掉标签页就没了。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import (  # noqa: E402
    ADD_IMAGE_SPAN, PICMAN_PROGRESS,
)

PORT = 9222
SET_DIR = (PROJECT_ROOT.parent / "20260723包装类图片及基本订制参数"
           / "彩盒类图片" / "3C数码彩盒主图" / "1")

# 队列里每一项的状态文字（弹层自己写的），用来定位是哪一张卡住
ITEMS = """
(() => {
  const out = [];
  for (const el of document.querySelectorAll('li,div,span,p')) {
    const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
    if (!/正在上传|准备上传|上传成功|上传失败|等待上传|失败/.test(t)) continue;
    if (t.length > 40) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0) continue;
    out.push(t.slice(0, 40));
    if (out.length >= 14) break;
  }
  return [...new Set(out)];
})()
"""


def wait_until(session, expression: str, timeout: float = 20.0,
               interval: float = 0.5) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if session.evaluate(expression):
                return True
        except cdp.CdpError:
            pass
        time.sleep(interval)
    return False


def main() -> int:
    paths = sorted(SET_DIR.glob("*.jpg"))
    print(f"要推的 {len(paths)} 个文件：")
    for path in paths:
        print(f"  {round(path.stat().st_size / 1024)} KB  {path.name}")

    tabs = [t for t in cdp.list_targets(PORT) if t.get("type") == "page"]
    target = next((t for t in tabs if "publish.htm" in (t.get("url") or "")
                   and "draftId=" not in (t.get("url") or "")), None)
    if target is None:
        print("没找到未保存的新建表单页")
        return 1
    print()
    print("在：", target["id"][:8], (target.get("url") or "")[:90])

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        session.send("Page.bringToFront", timeout=8)
        time.sleep(1.0)

        box = cdp.element_center(session, ADD_IMAGE_SPAN)
        print(f"点「添加图片」@ ({box['x']:.0f}, {box['y']:.0f})")
        session.click(box["x"], box["y"])
        if not wait_until(session, "!!document.querySelector('.ui-dialog')", timeout=20):
            print("弹层没出来")
            return 1

        frame_id = session.wait_for_frame("picman.1688.com", timeout=30)
        print("弹层帧：", frame_id)
        context = session.isolated_context(frame_id, name="probe")
        deadline = time.time() + 30
        while time.time() < deadline:
            if session.evaluate("!!document.querySelector('li.tab-upload')",
                                context_id=context):
                break
            time.sleep(0.5)
        session.evaluate("document.querySelector('li.tab-upload').click()", context_id=context)

        # 文件输入很可能只在自己可见时才接受文件，先确认它在
        handle = None
        deadline = time.time() + 15
        while handle is None and time.time() < deadline:
            try:
                handle = cdp.element_handle(
                    session,
                    "document.querySelector('.uploader input[type=file]')"
                    " || document.querySelector('input[type=file]')",
                    context_id=context)
            except cdp.CdpError:
                time.sleep(0.4)
        if handle is None:
            print("没找到文件输入")
            return 1

        multi = session.evaluate(
            "(() => { const i = document.querySelector('.uploader input[type=file]')"
            " || document.querySelector('input[type=file]');"
            " return i ? {multiple: i.multiple, accept: i.accept} : null; })()",
            context_id=context)
        print("文件输入：", multi)

        session.send("DOM.enable")
        print(f"推入 {len(paths)} 个文件…")
        session.set_file_input(handle, [str(p) for p in paths])

        for tick in range(1, 21):
            time.sleep(2)
            progress = session.evaluate(PICMAN_PROGRESS, context_id=context) or {}
            items = session.evaluate(ITEMS, context_id=context) or []
            print(f"  {tick * 2:>3}s  计数={progress.get('selected')}/{progress.get('limit')}"
                  f"  上传中={progress.get('uploading')}  排队={progress.get('queued')}"
                  f"  失败={progress.get('failed')}")
            if items:
                for item in items[:6]:
                    print(f"        · {item}")
            if int(progress.get("selected") or 0) >= len(paths):
                print("  → 全选中了")
                break

        print()
        print("（不点插入、不保存。弹层马上关掉。）")
        session.evaluate("(() => { const c = document.querySelector('a.close'); if (c) c.click(); })()",
                         context_id=context)
        time.sleep(1)
        session.evaluate("(() => { const b = [...document.querySelectorAll('a,button,span')]"
                         ".filter(e => ['取消', '关闭'].includes((e.textContent||'').trim()))"
                         ".filter(e => e.getBoundingClientRect().width > 0)[0];"
                         " if (b) b.click(); })()")
        time.sleep(1.5)
        print("弹层还在吗：", bool(session.evaluate("!!document.querySelector('.ui-dialog')")))
        print("主图槽已填：", session.evaluate(
            "document.querySelectorAll('.module-picture-cover-wrapper img').length"))
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
