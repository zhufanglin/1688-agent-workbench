"""在本机浏览器里真加载一个 URL，抓出控制台错误 + 渲染结果。

用途：一个网页"白屏"时，光靠 `curl` 是查不出来的 —— curl 只能证明**文件取得回来**，
证明不了**浏览器能把它跑起来**（模块 MIME、CSP、WebSocket 被拦，都会白屏）。
所以这里用真实浏览器加载一次，把下面三样读回来：

  * 控制台里的 error / 异常（`Runtime.consoleAPICalled` + `Runtime.exceptionThrown`）
  * 页面上真正渲染出来的文字（`document.body.innerText`）
  * 有没有 canvas、以及我那个状态徽章上的字

**只开自己一个标签页，用完只关自己那一个。**

用法：
    python scripts/probe_page_render.py http://127.0.0.1:6080/
"""
from __future__ import annotations

import argparse
import base64
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

READ = """
(() => {
  const screen = document.getElementById('screen');
  const out = {
    title: document.title,
    readyState: document.readyState,
    text: (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ').slice(0, 400),
    statusBadge: (document.getElementById('status') || {}).textContent || null,
    canvasCount: document.querySelectorAll('canvas').length,
    screenChildren: screen ? screen.children.length : -1,
    screenHTML: screen ? screen.innerHTML.slice(0, 200) : null,
    bodyBg: getComputedStyle(document.body).backgroundColor,
  };
  // 关键：**画布像素就是 VNC 送来的远端画面**。
  // 所以"远端是白的"和"我这边画布没铺开"这两种白屏，可以靠它分开：
  //   全白且均匀 → 远端图真的是白的（服务器侧渲染问题）
  //   有颜色变化 → 远端画面正常，白屏是客户端布局问题
  // 查布局要看**整条链**：哪一层的尺寸是 0，就卡在哪一层。
  // 只看 canvas 本身会误判（"元素存在"≠"元素有尺寸"）。
  const box = (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {
      box: [Math.round(r.width), Math.round(r.height)],
      display: cs.display, height: cs.height, minHeight: cs.minHeight,
      flex: cs.flex, alignSelf: cs.alignSelf,
      clientH: el.clientHeight, offsetH: el.offsetHeight,
      inlineStyle: (el.getAttribute('style') || '').slice(0, 120),
    };
  };
  out.layoutChain = {
    viewport: [window.innerWidth, window.innerHeight],
    body: box('body'), header: box('header'), wrap: box('#wrap'),
    screen: box('#screen'),
    screenChild: box('#screen > *'),
    canvas: box('canvas'),
  };
  const c = document.querySelector('canvas');
  if (c) {
    out.canvasSize = [c.width, c.height];
    out.canvasClientBox = [Math.round(c.getBoundingClientRect().width),
                           Math.round(c.getBoundingClientRect().height)];
    try {
      const ctx = c.getContext('2d');
      const d = ctx.getImageData(0, 0, c.width, c.height).data;
      let r = 0, g = 0, b = 0, n = 0, varied = 0;
      let first = null;
      for (let i = 0; i < d.length; i += 4 * 499) {
        r += d[i]; g += d[i + 1]; b += d[i + 2]; n++;
        if (first === null) first = [d[i], d[i + 1], d[i + 2]];
        else if (d[i] !== first[0] || d[i + 1] !== first[1] || d[i + 2] !== first[2]) varied++;
      }
      out.canvasStats = {
        samples: n,
        meanRGB: [Math.round(r / n), Math.round(g / n), Math.round(b / n)],
        firstPixel: first,
        variedSamples: varied,
        looksUniform: varied === 0,
      };
    } catch (e) { out.canvasStats = '读不到像素: ' + String(e).slice(0, 120); }
  }
  return JSON.stringify(out);
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="用真浏览器加载页面并抓错误")
    parser.add_argument("url")
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--wait", type=float, default=12.0)
    parser.add_argument("--shot", default=None, help="顺便截图存到这里")
    args = parser.parse_args()

    before = {i["id"] for i in cdp.list_targets(args.port) if i.get("type") == "page"}
    target = cdp.open_tab(args.port, args.url)
    mine = target["id"]
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=30.0)
    session.auto_accept_dialogs()

    console: list[str] = []

    def sink(msg: dict) -> None:
        method = msg.get("method")
        if method == "Runtime.consoleAPICalled":
            kind = msg["params"].get("type")
            if kind in ("error", "warning"):
                parts = []
                for a in msg["params"].get("args", []):
                    parts.append(str(a.get("value") or a.get("description") or ""))
                console.append(f"[console.{kind}] {' '.join(parts)[:300]}")
        elif method == "Runtime.exceptionThrown":
            details = msg["params"].get("exceptionDetails", {})
            text = details.get("exception", {}).get("description") \
                or details.get("text") or ""
            console.append(f"[异常] {str(text)[:300]}")
        elif method == "Log.entryAdded":
            entry = msg["params"].get("entry", {})
            if entry.get("level") in ("error", "warning"):
                console.append(f"[log.{entry.get('level')}] "
                               f"{str(entry.get('text'))[:200]} {str(entry.get('url') or '')[:80]}")

    session.on_event(sink)
    try:
        session.send("Runtime.enable")
        session.send("Log.enable")
        time.sleep(args.wait)
        print("=== 页面状态 ===")
        print(" ", session.evaluate(READ))
        if args.shot:
            data = session.send("Page.captureScreenshot", {"format": "png"})["data"]
            out = ROOT / args.shot
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(base64.b64decode(data))
            print(f"  截图：{out}")
        print("=== 控制台 ===")
        if console:
            for line in console[:25]:
                print("  ", line)
        else:
            print("   （没有 error / warning）")
    finally:
        session.on_event(None)
        session.close()
        try:
            import urllib.request
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.port}/json/close/{mine}", timeout=8).read()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)

    after = {i["id"] for i in cdp.list_targets(args.port) if i.get("type") == "page"}
    print(f"关闭后剩 {len(after)} 个标签页；泄漏 {len(after - before)} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
