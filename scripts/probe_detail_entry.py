"""只读探查第二段：详情区那个入口块里到底是什么。

第一段已查明的事实：
  * 这一页整页（含滚动到 100%）**搜不到一个含"插图片"的元素** —— 驱动的
    `DETAIL_INSERT_BUTTON`（精确匹配 button 文本 '插图片'）在这张表单上必然落空；
  * 详情信息模块里有 `picture-wbp-desc`（513×108 的占位块）、
    `description-editor`（960×587）、以及 0×0 的 `smartDesignEditor`。

本段只读：取这些容器的结构与可见控件，不点、不改。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.listing_browser import cdp  # noqa: E402

CDP_PORT = 9222


def show(title: str, value) -> None:
    print(f"-- {title}")
    print(value)


def main() -> None:
    targets = [
        t for t in cdp.list_targets(CDP_PORT)
        if t.get("type") == "page" and "publish.htm" in t.get("url", "")
    ]
    if not targets:
        raise SystemExit("没有打开的发布页")
    session = cdp.CdpSession(targets[0]["webSocketDebuggerUrl"], timeout=30)

    session.evaluate(
        "document.querySelector('.module-cbu-description')"
        ".scrollIntoView({block:'center'}); true")
    time.sleep(1.5)

    show("详情模块可见性", session.evaluate("""
(() => {
  const m = document.querySelector('.module-cbu-description');
  if (!m) return 'no module';
  const r = m.getBoundingClientRect();
  return {w: Math.round(r.width), h: Math.round(r.height), top: Math.round(r.top)};
})()
"""))

    show("picture-wbp-desc 的内容", session.evaluate("""
(() => {
  const el = document.querySelector('.picture-wbp-desc');
  if (!el) return 'no el';
  return {html: el.outerHTML.slice(0, 500),
          text: (el.innerText || '').replace(/\\s+/g, ' ').slice(0, 120)};
})()
"""))

    show("description-editor 里的可见控件（button / [role] / 可点 div）", session.evaluate("""
(() => {
  const root = document.querySelector('.description-editor')
            || document.querySelector('.module-cbu-description');
  if (!root) return 'no root';
  return [...root.querySelectorAll('button, [role=button], a, .next-btn, [class*=btn]')]
    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
    .slice(0, 20)
    .map(e => (e.tagName + '|' + (e.innerText || '').trim().slice(0, 16) + '|'
               + String(e.className).slice(0, 50)));
})()
"""))

    show("详情模块里所有可见按钮的文本", session.evaluate("""
(() => {
  const root = document.querySelector('.module-cbu-description');
  if (!root) return 'no root';
  return [...root.querySelectorAll('button')]
    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
    .map(e => (e.innerText || '').trim().slice(0, 20) + ' <<< ' + String(e.className).slice(0, 44));
})()
"""))

    show("页面里所有含「图片」二字的可见按钮", session.evaluate("""
(() => [...document.querySelectorAll('button, a, [role=button]')]
  .filter(e => (e.innerText || '').includes('图片'))
  .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
  .slice(0, 15)
  .map(e => (e.tagName + '|' + (e.innerText || '').trim().slice(0, 18) + '|'
             + String(e.className).slice(0, 44)))()
"""))

    session.close()


if __name__ == "__main__":
    main()
