"""验证"上传后能真的看到图片"。

判据不是"页面上有 <img> 标签"，而是**这张图真的加载出来了** ——
`naturalWidth > 0`。标签存在但地址是坏的，界面会显示一个破图图标，
光数标签是数不出来的（这正是要防的那种"看起来做了"）。

做法：用 CDP 往文件输入框里塞 3 张真实图片（`DOM.setFileInputFiles`），
等上传完成后逐张核对尺寸，并确认第一张被标成主图。最后留一张截图。

会上传 3 张图到本机后端（可在界面上移除）；不提交资料、不碰店铺。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_ui_photo_previews.py
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

APP = "http://127.0.0.1:8131/#/listing"
HAS_PAGE = '!!document.querySelector(\'[data-od-id="listing-task-drafts"]\')'
FILE_INPUT = "document.querySelector('#listing-upload input[type=file]')"

PREVIEWS = r"""
(() => {
  const panel = document.getElementById('listing-upload');
  if (!panel) return {error: 'no panel'};
  const cards = [...panel.querySelectorAll('li')]
    .filter(li => li.querySelector('img, svg') && li.querySelector('input[type=radio]'));
  return {
    cards: cards.length,
    images: cards.map(li => {
      const img = li.querySelector('img');
      return {
        hasImg: !!img,
        src: img ? img.getAttribute('src').slice(0, 44) : null,
        // 关键判据：真的解码出来了才有宽度
        naturalWidth: img ? img.naturalWidth : 0,
        naturalHeight: img ? img.naturalHeight : 0,
        name: (li.querySelector('span')?.textContent || '').slice(0, 30),
        text: (li.innerText || '').replace(/\s+/g, ' ').slice(0, 60),
        isMain: /主图/.test(li.innerText || '') && !!li.querySelector('input[type=radio]:checked'),
      };
    }),
    uploading: [...panel.querySelectorAll('li')]
      .filter(li => /上传中/.test(li.innerText || '')).length,
  };
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", nargs="*", help="要上传的图片；不给就用素材目录里的前 3 张")
    args = parser.parse_args()

    folder = Path("C:/Users/30290/Desktop/电商部署/20260723包装类图片及基本订制参数/"
                  "彩盒类图片/3C数码彩盒主图/1")
    images = [Path(item) for item in (args.images or [])] or sorted(folder.glob("*.jpg"))[:3]
    missing = [str(item) for item in images if not item.is_file()]
    if missing:
        print("这些图找不到：", missing)
        return 2
    print("准备上传：", [item.name for item in images])

    target = cdp.open_tab(9222, APP)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 45
        while time.time() < deadline:
            try:
                if session.evaluate(HAS_PAGE):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1.0)
        else:
            print("45 秒内上架准备页没渲染出来")
            return 3

        for _ in range(20):
            done = session.evaluate(
                "(() => { const b = document.getElementById('listing-upload-toggle');"
                " if (!b || b.getAttribute('aria-expanded') === 'true') return true;"
                " b.click(); return false; })()")
            if done:
                break
            time.sleep(0.5)
        time.sleep(1.0)
        session.send("Page.bringToFront", timeout=8)

        session.send("DOM.enable")
        handle = cdp.element_handle(session, FILE_INPUT)
        session.set_file_input(handle, [str(item) for item in images])

        # 等上传完成：没有"上传中"了，且卡片数等于图片数
        deadline = time.time() + 120
        state: dict = {}
        while time.time() < deadline:
            state = session.evaluate(PREVIEWS) or {}
            if state.get("cards") == len(images) and not state.get("uploading"):
                break
            time.sleep(2.0)

        state = session.evaluate(PREVIEWS) or {}
        print()
        print(f"卡片数：{state.get('cards')}（上传中 {state.get('uploading')}）")
        for index, item in enumerate(state.get("images") or [], start=1):
            flag = "★主图" if item.get("isMain") else "     "
            ok = "图片已显示" if item.get("naturalWidth") else "**没显示**"
            print(f"  {flag} {ok} {item.get('naturalWidth')}×{item.get('naturalHeight')}"
                  f"  src={item.get('src')}")

        shown = [item for item in state.get("images") or [] if item.get("naturalWidth")]
        print()
        print(f"结论：{len(shown)}/{state.get('cards')} 张真的渲染出来了")

        # 截个图留证（把照片区滚进视口）
        session.evaluate("(() => { const h = [...document.querySelectorAll('h3')]"
                         ".find(el => (el.textContent || '').includes('商品照片'));"
                         " if (h) { h.scrollIntoView({block: 'start'}); return true; } return false; })()")
        time.sleep(1.2)
        shot = session.send("Page.captureScreenshot",
                            {"format": "png", "captureBeyondViewport": False})
        out_png = PROJECT_ROOT / "artifacts" / "photo-previews.png"
        out_png.write_bytes(base64.b64decode(shot["data"]))
        print(f"截图：{out_png}")

        out = PROJECT_ROOT / "artifacts" / "photo-previews.json"
        out.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"原始读数：{out}")
        return 0
    finally:
        session.close()
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:9222/json/close/{target['id']}", timeout=8):
                pass
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
