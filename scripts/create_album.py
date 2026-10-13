"""建专属相册（第四版，最后一次尝试）：先把 live 弹窗找准，再在它里面操作。

v3 失败在"按 innerText 精确匹配 + 无子元素"去找按钮 —— 那个条件只对隐藏模板成立，
live 弹窗的按钮结构不同。本版改成：**先锁定 live 弹窗，再在它的子树里按可见性找按钮**
（不要求无子元素），并且每步读回。

跑不通就不再纠缠这条路 —— 改用"指定一个已有相册"，把决定权交回用户。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp                            # noqa: E402

ALBUM_NAME = "\u81ea\u52a8\u5316\u4e0a\u67b6"
NEED = "\u76f8\u518c\u540d\u79f0"       # 相册名称

LIVE_DIALOG = """
(() => {
  const need = %s;
  const cands = [...document.querySelectorAll('div,section')].filter(d => {
    const r = d.getBoundingClientRect();
    const cs = getComputedStyle(d);
    return r.width > 150 && r.height > 80 && cs.display !== 'none'
        && cs.visibility !== 'hidden' && (d.innerText || '').includes(need)
        && (d.innerText || '').length < 400;
  });
  // 取最内层那个（最内层 = 真正的弹窗，外层可能是遮罩）
  const inner = cands.sort((a, b) => (a.innerText || '').length - (b.innerText || '').length)[0];
  if (!inner) return JSON.stringify({found: false, candCount: cands.length});
  const box = el => { const r = el.getBoundingClientRect();
    return {x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
            w: Math.round(r.width), h: Math.round(r.height)}; };
  const input = inner.querySelector('input[type=text]');
  // 按钮**不在 `.detail` 子树里**（实测：那个子树只有「不公开」），
  // 所以按可见性在全文档找，并取最小的那个（避免命中包含它的外层容器）。
  const buttons = [...document.querySelectorAll('button,a,span')].filter(el => {
    const t = (el.innerText || '').trim();
    const r = el.getBoundingClientRect();
    return (t === '确定' || t === '取消' || t === '不公开')
        && r.width > 0 && r.height > 0 && r.width < 200;
  }).map(el => ({tag: el.tagName, text: (el.innerText || '').trim(),
                 cls: (el.className || '').toString().slice(0, 40),
                 area: Math.round(el.getBoundingClientRect().width
                                  * el.getBoundingClientRect().height),
                 box: box(el)}))
    .sort((a, b) => a.area - b.area);
  return JSON.stringify({
    found: true, candCount: cands.length,
    cls: (inner.className || '').toString().slice(0, 60),
    text: (inner.innerText || '').replace(/\\s+/g, ' ').slice(0, 120),
    input: input ? {...box(input), value: input.value} : null,
    buttons,
  });
})()
""" % json.dumps(NEED)

ALBUMS = """
(() => {
  const name = %s;
  const total = (document.body.innerText.match(/共有\\s*(\\d+)\\s*个相册/) || [])[1];
  const created = [...document.querySelectorAll('input[name=albumName]')].some(i => i.value === name);
  return JSON.stringify({albumTotal: total, createdOnPage: created});
})()
""" % json.dumps(ALBUM_NAME)


def real_click(session: cdp.CdpSession, box: dict) -> None:
    for kind in ("mousePressed", "mouseReleased"):
        session.send("Input.dispatchMouseEvent",
                     {"type": kind, "x": box["x"], "y": box["y"],
                      "button": "left", "clickCount": 1}, timeout=8)
        time.sleep(0.25)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args()

    target = cdp.open_tab(args.port, "https://picman.1688.com/")
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    try:
        time.sleep(17)
        print(f"  起始: {session.evaluate(ALBUMS)}")

        dlg = json.loads(session.evaluate(LIVE_DIALOG))
        print(f"  是否有已打开的弹窗: {dlg.get('found')}  (候选 {dlg.get('candCount')})")
        if not dlg.get("found"):
            # 用真鼠标点「新建相册」
            hit = session.evaluate("""
            (() => {
              const el = [...document.querySelectorAll('a,button,span')].find(x => {
                const t = (x.innerText || '').trim(); const r = x.getBoundingClientRect();
                return t === '新建相册' && r.width > 0 && r.height > 0; });
              if (!el) return null;
              const r = el.getBoundingClientRect();
              return JSON.stringify({x: r.left + r.width / 2, y: r.top + r.height / 2});
            })()
            """)
            print(f"  「新建相册」位置: {hit}")
            if hit:
                real_click(session, json.loads(hit))
            time.sleep(6)
            dlg = json.loads(session.evaluate(LIVE_DIALOG))

        print(f"  live 弹窗: {json.dumps(dlg, ensure_ascii=False)[:420]}")
        if not dlg.get("found") or not dlg.get("input"):
            print("  ❌ 仍拿不到 live 弹窗（这条路今晚就停在这里）")
            return 1

        print(f"  点输入框: {dlg['input']}")
        real_click(session, dlg["input"])
        time.sleep(0.8)
        session.send("Input.insertText", {"text": ALBUM_NAME}, timeout=8)
        time.sleep(1.2)
        again = json.loads(session.evaluate(LIVE_DIALOG))
        print(f"  打字后输入框值: {again['input']['value']!r}")

        private = next((b for b in again["buttons"] if b["text"] == "不公开"), None)
        if private:
            print(f"  点「不公开」: {private['box']}")
            real_click(session, private["box"])
            time.sleep(1)

        if not args.confirm:
            print("\n  （未加 --confirm，未提交）")
            return 0

        submit = next((b for b in again["buttons"] if b["text"] == "确定"), None)
        if not submit:
            print(f"  ❌ 没找到「确定」按钮，现有: {[b['text'] for b in again['buttons']]}")
            return 1
        print(f"  点「确定」: {submit['box']}")
        real_click(session, submit["box"])
        for _ in range(5):
            time.sleep(5)
            state = session.evaluate(ALBUMS)
            print(f"    {state}")
            if json.loads(state)["createdOnPage"]:
                print("    ✅ 相册已出现")
                break
    finally:
        session.close()
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.port}/json/close/{target['id']}", timeout=8).read()
        except Exception:                                            # noqa: BLE001
            pass
    print("\n  已关掉自己开的标签页")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
