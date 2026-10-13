"""独立核实"相册已满"：打开图片管家自己的页面，读它显示的容量。

弹层里那句「抱歉，您的相册已满」是**平台的原文**，已经很有力；但那是上传路径上的
一句话。这里换一条完全独立的路 —— 直接看图片管家页面上的容量读数，
避免把"某条分支的提示"当成"整件事的结论"。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp                            # noqa: E402

CANDIDATES = [
    "https://picman.1688.com/album/picman/manage.htm",
    "https://picman.1688.com/album/picman/index.htm",
    "https://picman.1688.com/",
]

READ = r"""
(() => {
  const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ');
  const hits = [];
  document.querySelectorAll('*').forEach(el => {
    if (el.children.length) return;
    const t = (el.textContent || '').trim();
    if (t && t.length <= 40 && /已用|已满|容量|上限|剩余|空间|张数|MB|GB|扩容/.test(t)) hits.push(t);
  });
  return JSON.stringify({
    url: location.href.slice(0, 110),
    title: document.title,
    bodyLen: txt.length,
    quotaHits: [...new Set(hits)].slice(0, 20),
    head: txt.slice(0, 400),
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    args = parser.parse_args()

    for url in CANDIDATES:
        target = cdp.open_tab(args.port, url)
        session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)
        try:
            time.sleep(12)
            data = json.loads(session.evaluate(READ))
            print(f"\n  --- {url}")
            print(f"      落地 {data['url']}")
            print(f"      标题 {data['title']!r}  正文长度 {data['bodyLen']}")
            print(f"      容量相关文本: {data['quotaHits']}")
            print(f"      正文开头: {data['head'][:240]}")
            if data["quotaHits"] or "图片管家" in data["head"]:
                print("      ↑ 有内容，停在这里")
                break
        except cdp.CdpError as error:
            print(f"\n  --- {url}\n      读取失败: {str(error)[:90]}")
        finally:
            session.close()
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{args.port}/json/close/{target['id']}", timeout=8).read()
            except Exception:                                        # noqa: BLE001
                pass
    print("\n  已关掉自己开的标签页")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
