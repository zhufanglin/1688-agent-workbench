"""看清「类目搜索结果」的 DOM 结构：几列、每项是什么标签、选中项怎么标。

上一版探针只把结果读成一坨文字，拼不出「一级 > 二级 > 三级」这样的路径。
这里把每一列、每一项原样读出来，好判断能不能可靠地组成完整路径。

只读，不选类目、不提交。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_category_result_dom.py 纸盒
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import NEW_PAGE_READY, NEW_PRODUCT_URL  # noqa: E402

SEARCH_BOX = "document.querySelector('input[placeholder*=\"类目搜索\"]')"

# 搜索结果区大概在 category-container 里。把它的直接子节点结构列出来。
STRUCTURE = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, '');
  const root = document.querySelector('.category-container')
    || document.querySelector('.category-publish-container');
  if (!root) return {error: 'no category-container'};
  const walk = (el, depth) => {
    if (depth > 3 || !el) return [];
    const out = [];
    for (const child of el.children) {
      const cls = String(child.className || '');
      const r = child.getBoundingClientRect();
      const item = {
        depth, tag: child.tagName, cls: cls.slice(0, 70),
        visible: r.width > 0 && r.height > 0,
        children: child.children.length,
        text: norm(child.innerText).slice(0, 50),
      };
      out.push(item);
      if (child.children.length && cls && !/item|link|tag/.test(cls)) {
        out.push(...walk(child, depth + 1));
      }
      if (out.length > 60) break;
    }
    return out;
  };
  return {tree: walk(root, 0)};
})()
"""

# 搜索之后，结果列里的「项」长什么样（可点的叶子节点）。
ITEMS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, '');
  const out = [];
  const seen = new Set();
  for (const el of document.querySelectorAll('a, li, span, div')) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const text = norm(el.innerText);
    if (!text || text.length > 20) continue;
    if (el.children.length > 0) continue;
    const cls = String(el.className || '');
    if (!/item|link|cat|tag|name/i.test(cls)) continue;
    const key = text + '|' + cls;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ tag: el.tagName, cls: cls.slice(0, 60), text,
               selected: /active|selected|current|on\b/i.test(cls),
               parent: String(el.parentElement?.className || '').slice(0, 60) });
    if (out.length > 45) break;
  }
  return out;
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("keyword", nargs="?", default="纸盒")
    args = parser.parse_args()

    target = cdp.open_tab(9222, NEW_PRODUCT_URL)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                if session.evaluate(NEW_PAGE_READY):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1.0)
        else:
            print("选择页没渲染出来")
            return 2
        session.send("Page.bringToFront", timeout=8)
        time.sleep(1.0)

        box = cdp.element_center(session, SEARCH_BOX)
        session.click(box["x"], box["y"])
        time.sleep(0.8)
        session.type_text(args.keyword)
        time.sleep(0.4)
        for kind in ("rawKeyDown", "keyUp"):
            session.send("Input.dispatchKeyEvent", {
                "type": kind, "key": "Enter", "code": "Enter",
                "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
        time.sleep(3.5)

        report = {
            "structure": session.evaluate(STRUCTURE),
            "items": session.evaluate(ITEMS),
        }
        print("=== 结果区的节点结构（前 40 条）===")
        for node in (report["structure"].get("tree") or [])[:40]:
            flag = "" if node["visible"] else "（不可见）"
            print(f"  {'  ' * node['depth']}<{node['tag']}> .{node['cls'][:48]} "
                  f"子{node['children']} {flag} {node['text']}")
        print()
        print("=== 像「可点类目项」的节点 ===")
        for item in (report["items"] or [])[:40]:
            mark = "★选中" if item.get("selected") else "  "
            print(f"  {mark} <{item['tag']}> .{item['cls'][:40]}  父.{item['parent'][:28]}  {item['text']}")

        out = PROJECT_ROOT / "artifacts" / "category-result-dom.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print()
        print(f"原始读数已写入 {out}")
        return 0
    finally:
        session.close()
        try:
            import urllib.request
            with urllib.request.urlopen(
                    f"http://127.0.0.1:9222/json/close/{target['id']}", timeout=8):
                pass
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
