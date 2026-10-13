"""决定性实验：把相册切到目标相册后，盯着它会不会被平台自己重置回去。

## 为什么要做这个

现状（2026-09-16 11:4x 实测）：
  · 配置正确：`listing_image_album = '包装盒定制新款'`（应用自己的 Settings 读出来的）；
  · 代码正确：`_select_upload_album` 会读平台的「(已满)」标记、切过去、并读回核对；
  · 目标相册**没满**：`album_id=311958942` 读到「共 201 张图片 / 还可上传 299 张」；
  · 但平台仍然回「抱歉，您的相册已满。以下 2 张图片无法上传」。

剩下的解释只有一个方向：**"切了"和"传的时候还在那个相册上"是两件事。**

驱动里的顺序是：切相册 → 等上传器就绪（最多 15 秒）→ 读本次能收几张（最多 10 秒）→ 推文件。
也就是说**切完到推文件之间最多隔 25 秒**。相册列表是异步拉的，如果它在这段窗口里
重新渲染，`selectedIndex` 很可能被应用自己的状态（默认相册）覆盖回去 ——
而"读回核对"读的是 DOM 的值，看不出应用内部已经复位了。

## 这个脚本做什么（只读）

复刻驱动的前半段：开弹层 → 读当前选中的相册 → 切到目标 → 立刻读回
→ **再每 2 秒读一次，盯 30 秒**。

判据：
  · 若 30 秒内它变回「我的相册 (已满)」 → **假设成立**，修法是把"选相册"挪到推文件前一瞬；
  · 若一直稳稳停在目标相册 → 假设不成立，得换别的方向查。

不推文件、不保存、不关标签页。
"""
from __future__ import annotations

import argparse
import json
import sys
import time

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp, drivers  # noqa: E402

TARGET = "包装盒定制新款"
WATCH_SECONDS = 30

READ = """
(() => {
  const TARGET = %s;
  const select = [...document.querySelectorAll('select')].find(el => el.options.length > 3);
  if (!select) return JSON.stringify({found: false});
  const options = [...select.options].map((o, i) => ({i, text: (o.text || '').trim()}));
  const current = options[select.selectedIndex];
  // 弹层里除了这个 <select>，还有一块「选择相册」的文字区（chips）。
  // **它才是应用自己认的那个相册** —— 下拉的 value 可以被脚本改掉，
  // 而这块文字是应用按内部状态渲染的。两者不一致 = 我们的切换没被应用采纳。
  const label = [...document.querySelectorAll('*')].find(
    el => el.children.length === 0 && (el.textContent || '').includes('选择相册'));
  const box = label ? label.parentElement : null;
  const chips = box ? [...box.querySelectorAll('*')]
    .filter(el => el.children.length === 0 && (el.textContent || '').trim())
    .map(el => (el.textContent || '').trim())
    .slice(0, 24) : [];
  return JSON.stringify({
    found: true,
    count: options.length,
    selectedIndex: select.selectedIndex,
    selectedText: current ? current.text : null,
    targetIndex: options.findIndex(o => o.text === TARGET),
    chips: chips,
  });
})()
""" % json.dumps(TARGET)

SWITCH = """
(() => {
  const select = [...document.querySelectorAll('select')].find(el => el.options.length > 3);
  if (!select) return 'no-select';
  const i = [...select.options].findIndex(o => (o.text || '').trim() === %s);
  if (i < 0) return 'no-option';
  select.selectedIndex = i;
  select.dispatchEvent(new Event('input', {bubbles: true}));
  select.dispatchEvent(new Event('change', {bubbles: true}));
  return 'set-to-' + i;
})()
""" % json.dumps(TARGET)


def read_state(session, ctx):
    try:
        return json.loads(session.evaluate(READ, context_id=ctx) or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"found": False, "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--watch", type=int, default=WATCH_SECONDS)
    args = parser.parse_args()

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        print("  ❌ 没有 publish.htm 页")
        return 1
    print("  页面:", (target.get("url") or "")[:95])

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    try:
        session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                "windowsVirtualKeyCode": 27,
                                                "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)
        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        time.sleep(9)
        frame_id = session.wait_for_frame("picman.1688.com", timeout=25)
        if not frame_id:
            print("  ❌ 弹层帧没出现")
            return 1
        ctx = session.isolated_context(frame_id, name="albumsettle")
        time.sleep(4)

        before = read_state(session, ctx)
        print("  ① 刚开弹层   : <select> =", before.get("selectedText"),
              "| index", before.get("selectedIndex"), "| 目标位置", before.get("targetIndex"))
        print("     「选择相册」文字区:", before.get("chips"))

        raw = session.evaluate(SWITCH, context_id=ctx)
        print("  ② 执行切换   :", raw)
        time.sleep(1.0)
        after = read_state(session, ctx)
        print("     切完 <select> :", after.get("selectedText"), "| index", after.get("selectedIndex"))
        print("     「选择相册」文字区:", after.get("chips"))
        app_honored = any(TARGET in str(c) for c in (after.get("chips") or []))
        print("     → 应用自己认的相册是否跟着变了:", "是" if app_honored else "**否**")

        print(f"  ③ 盯 {args.watch} 秒，每 2 秒读一次：")
        reverted_at = None
        started = time.time()
        while time.time() - started < args.watch:
            time.sleep(2)
            now = read_state(session, ctx)
            elapsed = round(time.time() - started, 1)
            mark = ""
            if now.get("selectedText") != TARGET:
                mark = "   ← ⚠️ 被改回去了"
                if reverted_at is None:
                    reverted_at = elapsed
            print(f"     +{elapsed:>5}s  {now.get('selectedText')!r} (index {now.get('selectedIndex')}){mark}")
            if reverted_at and elapsed - reverted_at > 8:
                break

        print()
        if reverted_at is None:
            print("  ✅ 结论：30 秒内没有被重置 —— 『切完被覆盖』这个假设**不成立**。")
        else:
            print(f"  ❌ 结论：切换在 {reverted_at} 秒后被平台重置回默认相册 —— **假设成立**。")
            print("     修法：把『选相册』挪到 set_file_input 之前一瞬，并在推完后再核对一次。")
    finally:
        try:
            session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                    "windowsVirtualKeyCode": 27,
                                                    "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:  # noqa: BLE001
            pass
        session.close()
    print("\n  已收起弹层（只读：未推文件、未保存、未关标签页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
