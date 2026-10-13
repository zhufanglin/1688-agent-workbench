"""只读探查：1688 发布表单上「详情区」的入口到底长什么样。

背景：详情图那一步报 `详情区的「插图片」在 30 秒内没有出现：未找到页面元素`，
而且整页搜不到一个含"插图片"字样的元素。要判断是懒加载（没滚到就挂载）
还是入口换了形态，就得把这一页看明白。**本脚本只读：只滚动、只取文本与 class，
不点任何按钮、不改任何输入。**
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.listing_browser import cdp  # noqa: E402

CDP_PORT = 9222


def leaves(script: str) -> str:
    return script


def main() -> None:
    targets = [
        t for t in cdp.list_targets(CDP_PORT)
        if t.get("type") == "page" and "publish.htm" in t.get("url", "")
    ]
    print(f"发布页标签数：{len(targets)}")
    if not targets:
        raise SystemExit("没有打开的发布页，先让执行器开一个再探")

    for target in targets:
        session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=30)
        print("=" * 70)
        print("url:", target["url"][:110])
        print("页高:", session.evaluate("document.body.scrollHeight"),
              "视口:", session.evaluate("window.innerHeight"))

        print("-- 含「详情」的叶子元素（看入口叫什么）")
        print(session.evaluate("""
(() => [...document.querySelectorAll('*')]
  .filter(e => {
     const text = (e.textContent || '').trim();
     return text && text.length < 24 && /详情/.test(text) && e.children.length === 0;
  })
  .slice(0, 14)
  .map(e => e.tagName + ' | ' + (e.textContent || '').trim().slice(0, 20)
            + ' | ' + String(e.className || '').slice(0, 46)))()
"""))

        print("-- 滚动到各位置，看「插图片」会不会出现")
        for ratio in (0.25, 0.5, 0.75, 0.95, 1.0):
            session.evaluate(
                f"window.scrollTo(0, document.body.scrollHeight * {ratio}); true")
            time.sleep(1.2)
            found = session.evaluate("""
(() => {
  const hit = [...document.querySelectorAll('*')]
    .filter(e => (e.textContent || '').includes('插图片'));
  const exact = [...document.querySelectorAll('button')]
    .filter(e => (e.textContent || '').trim() === '插图片');
  return {any_contains: hit.length,
          any_tags: hit.slice(0, 3).map(e => e.tagName + '.' + String(e.className).slice(0, 30)),
          exact_buttons: exact.length};
})()
""")
            print(f"   {int(ratio * 100):>3}%: {found}")

        print("-- 可能承载详情编辑器的容器")
        print(session.evaluate("""
(() => {
  const names = ['hexwork', 'detail', 'desc', 'editor', 'picman'];
  const out = [];
  for (const el of document.querySelectorAll('[class],[id]')) {
    const key = (String(el.className || '') + ' ' + String(el.id || '')).toLowerCase();
    if (names.some(n => key.includes(n))) {
      const r = el.getBoundingClientRect();
      out.push(String(el.className || el.id).slice(0, 56) + ' | ' + Math.round(r.width) + 'x' + Math.round(r.height));
      if (out.length >= 12) break;
    }
  }
  return out;
})()
"""))

        print("-- iframe 情况")
        print(session.evaluate(
            "[...document.querySelectorAll('iframe')].map(f => f.src.slice(0, 80))"))
        session.close()


if __name__ == "__main__":
    main()
