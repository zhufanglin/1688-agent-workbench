"""诊断（第三轮）：弹层里那个 file input 到底是不是应用在用的那一个。

前两轮的结论：
  ① 弹层已就绪（相册接口 success、87 个相册渲染出来），但推入文件后计数恒为 0；
  ② 手动补发 input + change 也无效；
  ③ 无 JS 异常、无失败请求。

于是剩下两种可能，本脚本一次分清：
  A. 这个 input 不是应用监听的元素（另有真身 / 在嵌套 iframe 里）
     → 看 jQuery 事件表、看嵌套 iframe、看有几个 input
  B. 应用监听的确实是它，但需要"用户点击"这条路（走原生文件选择框）
     → 用 `Page.setInterceptFileChooserDialog` 拦下文件选择框，
        让浏览器自己告诉我们它认的是哪个节点，再往那个节点塞文件。
        （这也是 Puppeteer `waitForFileChooser` 的做法，最接近真人操作。）

仍然只测量 + 最后做一次"正规通道"的推入，不下结论前不动生产代码。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "backend")

from app.services.folder_intake import build_plan                      # noqa: E402
from app.services.listing_browser import cdp, drivers                  # noqa: E402

FACTS = r"""
(() => {
  const inputs = [...document.querySelectorAll('input[type=file]')];
  const jq = (window.jQuery || window.$ || null);
  const describe = (el, i) => {
    let events = null;
    try {
      if (jq && jq._data) {
        const ev = jq._data(el, 'events');
        events = ev ? Object.keys(ev) : [];
      }
    } catch (e) { events = 'err'; }
    return {
      i, cls: (el.className || '').slice(0, 40), id: el.id || '',
      multiple: !!el.multiple, displayed: !!el.offsetParent,
      parentCls: el.parentElement ? (el.parentElement.className || '').toString().slice(0, 40) : '',
      events,
    };
  };
  // 页面上所有"看着像上传入口"的元素
  const entry = [...document.querySelectorAll('a,button,span,div,label')]
    .filter(el => {
      const t = (el.innerText || '').trim();
      return el.children.length === 0 && t && t.length <= 12
        && /本地上传|上传|选择文件|添加文件|点击上传/.test(t);
    })
    .slice(0, 10)
    .map(el => ({tag: el.tagName, text: (el.innerText || '').trim(),
                 cls: (el.className || '').toString().slice(0, 46)}));
  return JSON.stringify({
    url: location.href.slice(0, 90),
    hasJq: !!jq,
    inputCount: inputs.length,
    inputs: inputs.map(describe),
    iframes: [...document.querySelectorAll('iframe')].map(f => ({
      src: (f.src || '(no src)').slice(0, 90),
      cls: (f.className || '').toString().slice(0, 30),
    })),
    entry,
    bodyHead: (document.body ? document.body.innerText : '').replace(/\s+/g, ' ').slice(0, 200),
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--prefix", default="13-")
    parser.add_argument("--observe", type=float, default=40.0)
    args = parser.parse_args()

    root = next(p for p in Path("/opt").iterdir() if p.name.startswith("20260723"))
    spec = json.loads(
        Path("/opt/1688-agent/scripts/batch-specs/20260916.json").read_text(encoding="utf-8"))
    item = next(i for i in spec["items"] if i["name"].startswith(args.prefix))
    plan = build_plan(root)
    cand = next(c for c in plan.candidates if c.key == item["candidate"])
    group = cand.main_sets[int(item["main_set_index"])]
    paths = [root / im.relative_path for im in group.images][:4]

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        print("  ❌ 没有 publish.htm 页")
        return 1

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    chooser: list[dict] = []

    def sink(msg: dict) -> None:
        if msg.get("method") == "Page.fileChooserOpened":
            chooser.append(msg["params"])

    session.on_event(sink)
    try:
        session.send("Runtime.enable", timeout=10)
        session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                "windowsVirtualKeyCode": 27,
                                                "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)

        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        time.sleep(8)
        frame_id = session.wait_for_frame("picman.1688.com", timeout=25)
        ctx = session.isolated_context(frame_id, name="entryprobe")
        time.sleep(3)

        facts = json.loads(session.evaluate(FACTS, context_id=ctx))
        print("  ===== A. 应用到底在听谁 =====")
        print(f"  帧地址        = {facts['url']}")
        print(f"  有 jQuery     = {facts['hasJq']}")
        print(f"  file input 数 = {facts['inputCount']}")
        for item_ in facts["inputs"]:
            print(f"    #{item_['i']} cls={item_['cls']!r} id={item_['id']!r} "
                  f"multiple={item_['multiple']} 可见={item_['displayed']}")
            print(f"        jq 事件 = {item_['events']}")
            print(f"        父元素   = {item_['parentCls']!r}")
        print(f"  嵌套 iframe   = {facts['iframes']}")
        print(f"  疑似上传入口  = {facts['entry']}")
        print(f"  正文          = {facts['bodyHead'][:150]}")

        print()
        print("  ===== B. 走浏览器自己的文件选择通道 =====")
        session.send("Page.setInterceptFileChooserDialog", {"enabled": True}, timeout=10)
        clicked = session.evaluate(
            "(() => { const i = document.querySelector('.uploader input[type=file]')"
            " || document.querySelector('input[type=file]');"
            " if (!i) return 'no-input'; i.click(); return 'clicked'; })()", context_id=ctx)
        print(f"  已点击 input：{clicked}")
        for _ in range(20):
            if chooser:
                break
            time.sleep(0.5)
        if not chooser:
            print("  ❌ 文件选择框没有打开（说明这个 input 不是入口）")
        else:
            payload = chooser[-1]
            print(f"  ✅ 浏览器打开了文件选择框，它认的节点：backendNodeId={payload.get('backendNodeId')} "
                  f"mode={payload.get('mode')} frame={str(payload.get('frameId'))[:14]}")
            session.send("DOM.enable")
            # 用浏览器自己给出的 backendNodeId 塞文件 —— 这是"它认的那个节点"，
            # 不是我们猜的选择器。`cdp.set_file_input` 只接受 objectId，所以这里直接发原语。
            session.send("DOM.setFileInputFiles",
                         {"files": [str(p) for p in paths],
                          "backendNodeId": payload["backendNodeId"]}, timeout=20)
            print("  已向该节点推入 4 张，观察计数…")
            deadline = time.time() + args.observe
            while time.time() < deadline:
                time.sleep(4)
                state = session.evaluate(drivers.PICMAN_PROGRESS, context_id=ctx) or {}
                print(f"     剩 {int(deadline - time.time()):>3}s selected={state.get('selected')} "
                      f"uploading={state.get('uploading')} queued={state.get('queued')} "
                      f"failed={state.get('failed')}")
                if state.get("selected") or state.get("uploading"):
                    print("     ✅ 上传启动了 —— 走浏览器通道可行")
                    break
    finally:
        try:
            session.send("Page.setInterceptFileChooserDialog", {"enabled": False}, timeout=6)
        except Exception:                                            # noqa: BLE001
            pass
        try:
            session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                    "windowsVirtualKeyCode": 27,
                                                    "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:                                            # noqa: BLE001
            pass
        session.on_event(None)
        session.close()
        print("  已收起弹层（未关标签页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
