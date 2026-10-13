"""只读盘点（第六段）：真正打开「我的相册」，读里面的图片与日期。

上一段的收获（卡片真实结构）：
  <div class="img-v-box image-list-link" data-album-id="227174367"><a><img></a></div>
  <input type="hidden" name="albumName" value="蓝牙耳机组合图">   ← 全名在这，不在显示文本里
点名字所在的 `<span>` 没用，**要点 `.image-list-link`**；这是"点错节点"那一段的正解。

本轮只做两件事：确认相册 → 读它里面的图片清单（名字/日期/张数）。
**只读**：不勾选、不删除、不上传。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp                            # noqa: E402

TARGET = "\u6211\u7684\u76f8\u518c"          # 我的相册

OPEN = """
(() => {
  const li = [...document.querySelectorAll('li')].find(el => {
    const input = el.querySelector('input[name=albumName]');
    return input && input.value === %s;
  });
  if (!li) return 'not-found';
  const link = li.querySelector('.image-list-link');
  if (!link) return 'no-link';
  const id = link.getAttribute('data-album-id');
  link.click();
  return 'clicked albumId=' + id;
})()
""" % json.dumps(TARGET)

READ = r"""
(() => {
  const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ');
  const items = [...document.querySelectorAll('.img-v-box, [class*=img-item], li')];
  const tiles = items.map(el => {
    const img = el.querySelector('img');
    const t = (el.getAttribute('title') || '');
    const inputs = [...el.querySelectorAll('input[type=hidden]')]
      .map(i => i.name + '=' + (i.value || '').slice(0, 40));
    return {title: t.slice(0, 60),
            img: img ? (img.src || '').slice(0, 100) : '',
            inputs: inputs.slice(0, 6)};
  }).filter(x => x.img || x.title);
  const dates = txt.match(/\d{4}-\d{2}-\d{2}/g) || [];
  const hist = {};
  dates.forEach(d => { hist[d] = (hist[d] || 0) + 1; });
  return JSON.stringify({
    url: location.href.slice(0, 130),
    title: document.title,
    bodyLen: txt.length,
    hist,
    tileCount: tiles.length,
    tiles: tiles.slice(0, 6),
    checkboxes: document.querySelectorAll('input[type=checkbox]').length,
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
            result = session.evaluate(OPEN)
            print(f"  第 {page_no} 页：{result}")
            if isinstance(result, str) and result.startswith("clicked"):
                opened = True
                break
            session.evaluate(
                "(() => { const n = [...document.querySelectorAll('a,button,span,li')]"
                ".find(e => (e.innerText||'').trim() === '下一页'); if (n) n.click(); })()")
            time.sleep(9)

        if not opened:
            print("  ❌ 未找到/无法打开该相册")
            return 1

        time.sleep(16)
        data = json.loads(session.evaluate(READ))
        print()
        print(f"  落地 {data['url']}")
        print(f"  标题 {data['title']!r}  正文 {data['bodyLen']}  图块 {data['tileCount']}  "
              f"复选框 {data['checkboxes']}")
        print()
        print("  日期分布：")
        for date, n in sorted(data["hist"].items(), reverse=True)[:25]:
            print(f"    {date}  ×{n}")
        print()
        print("  图块样例（title / img / hidden inputs）：")
        for tile in data["tiles"]:
            print(f"    title={tile['title']!r}")
            print(f"      img={tile['img']}")
            print(f"      inputs={tile['inputs']}")
        print()
        print(f"  正文开头: {data['head'][:280]}")
    finally:
        session.close()
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.port}/json/close/{target['id']}", timeout=8).read()
        except Exception:                                            # noqa: BLE001
            pass
    print("\n  已关掉自己开的标签页（只读，未做任何删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
