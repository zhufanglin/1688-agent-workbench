"""决定性问题：主图区到底能放几张？

步骤（都在**未保存**的新建表单上，关掉标签页即丢弃）：
  1. 打开弹层，读它的上限 M
  2. 推 M 张进去、插入
  3. 再打开一次弹层，看还剩不剩位置
  4. 结果决定"一套 5 张"要不要分批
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

COUNTER = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const m = text.match(/要插入的图片\\s*[（(]\\s*(\\d+)\\s*\\/\\s*(\\d+)\\s*[）)]/);
  return m ? {selected: Number(m[1]), limit: Number(m[2])} : null;
})()
"""


def wait_until(session, expression, timeout=20.0, context=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if session.evaluate(expression, context_id=context):
                return True
        except cdp.CdpError:
            pass
        time.sleep(0.5)
    return False


def open_picker(session):
    if not wait_until(session, "!!document.querySelector('.ui-dialog')", timeout=2):
        try:
            box = cdp.element_center(session, ADD_IMAGE_SPAN)
        except cdp.CdpError as error:
            print("   没有「添加图片」可点了：", error)
            return None
        session.click(box["x"], box["y"])
        if not wait_until(session, "!!document.querySelector('.ui-dialog')"):
            print("   弹层没出来")
            return None
    frame_id = session.wait_for_frame("picman.1688.com", timeout=30)
    context = session.isolated_context(frame_id, name="probe")
    deadline = time.time() + 30
    while time.time() < deadline:
        if session.evaluate("!!document.querySelector('li.tab-upload')", context_id=context):
            break
        time.sleep(0.5)
    session.evaluate("document.querySelector('li.tab-upload').click()", context_id=context)
    time.sleep(3)
    return context


def push_and_insert(session, context, files):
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
        print("   没找到文件输入")
        return False
    session.send("DOM.enable")
    session.set_file_input(handle, [str(p) for p in files])

    deadline = time.time() + 30 + 20 * len(files)
    progress: dict = {}
    while time.time() < deadline:
        progress = session.evaluate(PICMAN_PROGRESS, context_id=context) or {}
        if int(progress.get("selected") or 0) >= len(files):
            break
        time.sleep(1.5)
    print(f"   推到 {progress.get('selected')}/{progress.get('limit')}，"
          f"失败提示 {progress.get('failed')}")
    session.evaluate("(() => { const b = document.querySelector('a.button.submit');"
                     " if (b) b.click(); })()", context_id=context)
    return wait_until(session, "!document.querySelector('.ui-dialog')", timeout=30)


def close_picker(session, context):
    try:
        session.evaluate("(() => { const c = document.querySelector('a.close');"
                         " if (c) c.click(); })()", context_id=context)
        time.sleep(1)
        session.evaluate("(() => { const b = [...document.querySelectorAll('a,button,span')]"
                         ".filter(e => ['取消','关闭'].includes((e.textContent||'').trim()))"
                         ".filter(e => e.getBoundingClientRect().width > 0)[0];"
                         " if (b) b.click(); })()")
        time.sleep(1.5)
    except cdp.CdpError:
        pass


def main() -> int:
    files = sorted(SET_DIR.glob("*.jpg"))
    print(f"这套主图共 {len(files)} 张")

    tabs = [t for t in cdp.list_targets(PORT) if t.get("type") == "page"]
    target = next((t for t in tabs if "publish.htm" in (t.get("url") or "")
                   and "draftId=" not in (t.get("url") or "")), None)
    if target is None:
        print("没找到未保存的新建表单页")
        return 1
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        session.send("Page.bringToFront", timeout=8)
        time.sleep(1.0)

        print("\n[第一轮] 打开弹层，读上限")
        context = open_picker(session)
        if context is None:
            return 1
        counter = session.evaluate(COUNTER, context_id=context)
        print("   计数：", counter)
        limit = int((counter or {}).get("limit") or len(files))
        batch = files[:limit]
        print(f"   平台只接受 {limit} 张，先推 {[p.name[-6:] for p in batch]}")
        if not push_and_insert(session, context, batch):
            print("   插入没完成")
            close_picker(session, context)
            return 1
        time.sleep(2)
        filled = session.evaluate(
            "[...document.querySelectorAll('.module-picture-cover-wrapper')]"
            ".slice(0,5).filter(s => s.querySelector('img')).length")
        print(f"   插入后主图槽已填：{filled}")

        print("\n[第二轮] 再打开一次，看还有没有位置")
        context = open_picker(session)
        if context is None:
            print("   → 已经没有「添加图片」可点了：主图位满了")
        else:
            counter = session.evaluate(COUNTER, context_id=context)
            print("   计数：", counter)
            remaining = files[limit:]
            if counter and int(counter.get("limit") or 0) > 0 and remaining:
                print(f"   → 还有位置，试着推第 {limit + 1} 张：{remaining[0].name}")
                if push_and_insert(session, context, remaining[:1]):
                    time.sleep(2)
                    filled = session.evaluate(
                        "[...document.querySelectorAll('.module-picture-cover-wrapper')]"
                        ".slice(0,5).filter(s => s.querySelector('img')).length")
                    print(f"   再插一张后主图槽已填：{filled}")
            else:
                print("   → 没有位置了，第 5 张放不进去")
                close_picker(session, context)

        print("\n结论数据：")
        print("   最终主图数：", session.evaluate(
            "[...document.querySelectorAll('.module-picture-cover-wrapper')]"
            ".slice(0,5).filter(s => s.querySelector('img')).length"))
        print("\n（未保存；关掉这个标签页即丢弃）")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
