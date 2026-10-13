"""摸清 1688 类目选择页能提供什么：常用类目是什么、能不能搜。

为什么需要它：上传页让用户**手打**平台类目路径（如 `包装 > 纸类包装容器 > 纸盒`），
打错了就会写进错误的类目 —— 而类目决定平台渲染哪套表单、必填项有哪些，
写错了是返工。所以要做成**下拉选**，前提是先知道"选项从哪来"。

只读：打开选择页、读列表、试着搜一个词、把结果读出来。不选类目、不提交。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_category_source.py [关键词]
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
from app.services.listing_browser.drivers import NEW_PRODUCT_URL, NEW_PAGE_READY  # noqa: E402

# 页面上所有"看起来像类目入口"的东西：常用类目、搜索框、左侧类目树。
PAGE_SHAPE = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, '');
  const common = [...document.querySelectorAll('a.recommand-cat')]
    .map(el => ({ text: (el.textContent || '').trim(), id: el.getAttribute('data-cat-id')
                  || el.getAttribute('catid') || el.getAttribute('data-id') || null,
                  href: (el.getAttribute('href') || '').slice(0, 60) }));
  const inputs = [...document.querySelectorAll('input')]
    .filter(el => el.getBoundingClientRect().width > 60)
    .map(el => ({ placeholder: el.placeholder || '', cls: String(el.className).slice(0, 40),
                  x: Math.round(el.getBoundingClientRect().x + 4),
                  y: Math.round(el.getBoundingClientRect().y + el.getBoundingClientRect().height / 2) }));
  const trees = [...document.querySelectorAll('[class*=cate], [class*=Cate], [class*=category]')]
    .slice(0, 12)
    .map(el => ({ tag: el.tagName, cls: String(el.className).slice(0, 60),
                  text: norm(el.innerText).slice(0, 60),
                  links: el.querySelectorAll('a').length }));
  return { common, inputs, trees };
})()
"""

SEARCH_RESULTS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, '');
  const out = [];
  for (const el of document.querySelectorAll(
      '.cat-search-result a, .search-result a, [class*=result] a, [class*=result] li')) {
    const r = el.getBoundingClientRect();
    if (!r.width && !r.height) continue;
    const text = (el.textContent || '').trim();
    if (text) out.push(text.slice(0, 60));
  }
  const panel = [...document.querySelectorAll('[class*=result], ul')]
    .filter(el => el.getBoundingClientRect().height > 40)
    .map(el => norm(el.innerText).slice(0, 200)).slice(0, 5);
  return { links: [...new Set(out)].slice(0, 25), panels: panel };
})()
"""

CURRENT_STATE = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, '');
  const text = norm(document.body.innerText);
  const picked = text.match(/已选类目[:：]?([^修改]{0,40})/);
  return { 已选类目: picked ? picked[1] : null, hasConfirm: !!document.querySelector('button') };
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("keyword", nargs="?", default="纸盒")
    args = parser.parse_args()

    target = cdp.open_tab(9222, NEW_PRODUCT_URL)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    report: dict = {}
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

        shape = session.evaluate(PAGE_SHAPE) or {}
        report["shape"] = shape
        print("=== 常用类目（这就是目前唯一能点的类目来源）===")
        for item in shape.get("common") or []:
            print("  ", item)
        print()
        print("=== 页面上的输入框 ===")
        for item in shape.get("inputs") or []:
            print("  ", item)
        print()
        print("=== 像类目树的容器 ===")
        for item in shape.get("trees") or []:
            print("  ", item)

        # 试着用第一个输入框搜这个词
        boxes = shape.get("inputs") or []
        if boxes:
            box = boxes[0]
            print()
            print(f"=== 在「{box.get('placeholder')}」里搜「{args.keyword}」===")
            session.click(box["x"], box["y"])
            time.sleep(0.6)
            session.type_text(args.keyword)
            time.sleep(0.4)
            for kind in ("rawKeyDown", "keyUp"):
                session.send("Input.dispatchKeyEvent", {
                    "type": kind, "key": "Enter", "code": "Enter",
                    "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
            time.sleep(3.0)
            results = session.evaluate(SEARCH_RESULTS) or {}
            report["search"] = results
            print("  结果链接：", results.get("links"))
            print("  结果面板：", results.get("panels"))
            print("  当前状态：", session.evaluate(CURRENT_STATE))

        out = PROJECT_ROOT / "artifacts" / "category-source-probe.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print()
        print(f"（没有选类目、没有提交）原始读数已写入 {out}")
        return 0
    finally:
        session.close()
        try:
            import urllib.request
            with urllib.request.urlopen(
                    f"http://127.0.0.1:9222/json/close/{target['id']}", timeout=8):
                pass
        except Exception:  # noqa: BLE001 - 关不掉不影响结论
            pass


if __name__ == "__main__":
    raise SystemExit(main())
