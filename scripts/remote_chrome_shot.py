"""看一眼【服务器上那个 Chrome】现在是什么画面，并存成 PNG。

为什么需要它：服务器没有显示器，Chrome 跑在 Xvfb 里。要人扫码登录 1688 时，
常规做法是连 VNC 客户端 —— 但 Windows 不自带 VNC 客户端，装一个就卡住半天。
而**二维码截图完全够扫码用**，所以「把服务器屏幕截一张图下来给人看」是一条
更短的路径。

用法（先在【本机】开好 CDP 隧道）：
    ssh -N -L 19222:127.0.0.1:9222 root@<服务器>

然后：
    python scripts/remote_chrome_shot.py --port 19222 --out artifacts/server-chrome.png
    python scripts/remote_chrome_shot.py --port 19222 --url https://login.1688.com/member/signin.htm

**边界**：这里只做"打开页面 + 截图"。登录、滑块**绝不代做** ——
截图给人看，人自己扫/自己滑，那条线不动。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

# 服务器上的 Chrome 一开始是 about:blank，`/json/list` 里可能没有可用页。
# 所以优先复用已有的 page，没有就自己开一个。
#
# 光有"页面上有 canvas"不够 —— 二维码会**过期**，过期后页面上还是那张 canvas，
# 但扫不出东西，人只会以为"我手机有问题"。所以这里同时读三样：
#   ① 二维码元素的实际尺寸（真二维码是 100px 以上的方块）
#   ② 页面上有没有"失效 / 已过期 / 点击刷新"这类字
#   ③ 有没有**可见的**滑块（那意味着必须人来拖，截图这条路走不通）
#
# ③ 的"可见"两个字是关键：淘系登录页会把风控滑块容器（`.nc-container` 之类）
# **预先加载在 DOM 里但隐藏着**。只查"存在性"会 100% 误报 ——
# 每次都说"有滑块"，人很快就学会无视这条提示了。
# **判据要和现象一致：看得见才算数。**
PICK = """
(() => {
  const body = document.body ? document.body.innerText : '';
  const shown = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 4 && r.height > 4 && el.offsetParent !== null;
  };
  const qr = document.querySelector('canvas, img[src*="qrcode"], img[src*="qr"]');
  let qrBox = null;
  if (qr) {
    const r = qr.getBoundingClientRect();
    qrBox = {tag: qr.tagName, w: Math.round(r.width), h: Math.round(r.height)};
  }
  const sliderNode = [...document.querySelectorAll(
    '[id^=nc_], .nc-container, .nc_scale, .nc_wrapper')].find(shown);
  return JSON.stringify({
    url: location.href.slice(0, 120),
    title: document.title,
    qrBox,
    qrLooksReal: !!(qrBox && qrBox.w >= 100 && qrBox.h >= 100),
    expired: /失效|已过期|过期|重新获取|点击刷新|刷新二维码/.test(body),
    sliderVisible: shown(sliderNode),
    sliderInDomButHidden: !!document.querySelector('[id^=nc_], .nc-container')
                          && !shown(sliderNode),
    hint: body.replace(/\\s+/g, ' ').slice(0, 200),
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="截取服务器上 Chrome 的画面")
    parser.add_argument("--port", type=int, default=19222, help="本机 CDP 隧道端口")
    parser.add_argument("--url", default=None, help="先导航到这个地址再截")
    parser.add_argument("--out", default="artifacts/server-chrome.png")
    parser.add_argument("--wait", type=float, default=8.0, help="导航后等多久（秒）")
    args = parser.parse_args()

    version = cdp.browser_version(args.port)
    print(f"浏览器：{version.get('Browser')}")

    pages = [i for i in cdp.list_targets(args.port) if i.get("type") == "page"]
    if pages:
        target = pages[0]
        print(f"复用已有页：{target.get('url', '')[:80]}")
    else:
        print("没有可用的页，自己开一个")
        target = cdp.open_tab(args.port, "about:blank")

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=30.0)
    session.auto_accept_dialogs()
    try:
        if args.url:
            session.send("Page.navigate", {"url": args.url}, timeout=30)
            time.sleep(args.wait)
            for _ in range(30):
                try:
                    if session.evaluate("document.readyState === 'complete'"):
                        break
                except cdp.CdpError:
                    pass
                time.sleep(1)
            time.sleep(3)

        print("页面：", session.evaluate(PICK))
        shot = session.send("Page.captureScreenshot", {"format": "png"})
        out = ROOT / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        import base64
        out.write_bytes(base64.b64decode(shot["data"]))
        print(f"截图已存：{out}  ({out.stat().st_size // 1024} KB)")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
