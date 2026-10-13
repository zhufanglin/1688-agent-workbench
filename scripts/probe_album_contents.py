"""只读盘点（第四段）：翻页找到「我的相册」并进去读内容。

前一段的教训：它在列表第 3 页（列表按日期倒序，2019 年的排最后），
所以"在第 1 页找不到"不等于"不存在" —— 是**我的查找方式错了**，不是事实变了。

判据：里面若有一批 2026-09-15/16 的图，就证明默认上传落在这个相册，
「相册已满」= 到了单相册 500 张上限，机制闭合。

**全程只读**：只点「下一页」和相册本身，不勾选、不删除、不上传。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp                            # noqa: E402

TARGET_NAME = "\u6211\u7684\u76f8\u518c"          # 我的相册

FIND_ON_PAGE = """
(() => {
  const name = %s;
  const links = [...document.querySelectorAll('a')].map(a => ({
    text: (a.innerText || '').trim().slice(0, 40),
    href: (a.getAttribute('href') || '').slice(0, 140),
  }));
  const hit = [...document.querySelectorAll('a,span,div,li,p')].find(el => {
    const t = (el.innerText || '').trim();
    return t === name;
  });
  return JSON.stringify({found: !!hit, tag: hit ? hit.tagName : null,
                         links: links.slice(0, 12)});
})()
""" % json.dumps(TARGET_NAME)

CLICK = """
(() => {
  const name = %s;
  const el = [...document.querySelectorAll('a,span,div,li,p')].find(
    x => (x.innerText || '').trim() === name);
  if (!el) return 'gone';
  const clickable = el.closest('a') || el;
  clickable.click();
  return 'clicked:' + clickable.tagName;
})()
""" % json.dumps(TARGET_NAME)

NEXT = """
(() => {
  const next = [...document.querySelectorAll('a,button,span,li')].find(el => {
    const t = (el.innerText || '').trim();
    return t === '下一页'; });
  if (!next) return 'no-next';
  next.click();
  return 'clicked';
})()
"""

READ = r"""
(() => {
  const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ');
  const dates = txt.match(/\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}(?::\d{2})?)?/g) || [];
  const hist = {};
  dates.forEach(d => { const k = d.slice(0, 10); hist[k] = (hist[k] || 0) + 1; });
  const tiles = document.querySelectorAll(
    '.photo-item, .pic-item, [class*=photoItem], [class*=imgItem], li[data-id]').length;
  const boxes = document.querySelectorAll('input[type=checkbox]').length;
  const texts = [...document.querySelectorAll('*')]
    .filter(el => el.children.length === 0 && (el.textContent || '').trim())
    .map(el => (el.textContent || '').trim())
    .filter(t => t.length <= 26)
    .slice(0, 45);
  return JSON.stringify({
    url: location.href.slice(0, 130),
    title: document.title,
    bodyLen: txt.length,
    hist,
    tiles, boxes,
    imgs: [...document.querySelectorAll('img')].length,
    texts,
    head: txt.slice(0, 400),
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--pages", type=int, default=3)
    args = parser.parse_args()

    target = cdp.open_tab(args.port, "https://picman.1688.com/")
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    try:
        time.sleep(14)
        opened = False
        for page_no in range(1, args.pages + 1):
            probe = json.loads(session.evaluate(FIND_ON_PAGE))
            print(f"  第 {page_no} 页：找到「{TARGET_NAME}」= {probe['found']}")
            if probe["found"]:
                print(f"      → {session.evaluate(CLICK)}")
                opened = True
                break
            if page_no == 1:
                print("      该页链接样例:")
                for link in probe["links"][:8]:
                    print(f"        {link['text']!r:26} {link['href'][:96]}")
            print(f"      → {session.evaluate(NEXT)}")
            time.sleep(9)

        if not opened:
            print("  ❌ 三页都没找到该相册名（可能显示名被截断）")
            return 1

        time.sleep(15)
        data = json.loads(session.evaluate(READ))
        print()
        print(f"  落地 {data['url']}")
        print(f"  标题 {data['title']!r}  正文 {data['bodyLen']}  图片元素 {data['imgs']}  "
              f"图块 {data['tiles']}  复选框 {data['boxes']}")
        print()
        print("  日期分布（最多 20 条）：")
        for date, n in sorted(data["hist"].items(), reverse=True)[:20]:
            print(f"    {date}  ×{n}")
        print()
        print("  页面上短文本（前 45）：")
        print(f"    {data['texts']}")
        print()
        print(f"  正文开头: {data['head'][:300]}")
    finally:
        session.close()
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.port}/json/close/{target['id']}", timeout=8).read()
        except Exception:                                            # noqa: BLE001
            pass
    print("\n  已关掉自己开的标签页（全程只读，未做任何删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
