"""同一条草稿，用 `popular` 与 `industry` 两个路径打开，看渲染出的表单是否不同。

为什么非得测这个：驱动里 `DRAFT_URL` 是**写死 `popular/publish.htm`** 的。
但草稿的表单是按它自己的类目决定的 —— 工业品类目（纸包装）的草稿，
用消费品的路径打开，渲染出来的可能是**另一套表单**。

这不是排版问题：表单不一样，校验提示就不一样（实测在 popular 路径下看到
`"是否进口" 不能为空`，可那张 industry 表单单看页面根本没有"是否进口"这一项），
写入器也会对着错误的字段结构去写，而**地址栏上完全看不出来**。

这个探针只读：把两个路径下同一份判据读出来并排比较，读完把开出来的页关掉。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_draft_form_path.py <draft_id>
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
from app.services.listing_browser.drivers import (  # noqa: E402
    FORM_READY_PROBE,
    PAGE_FACTS,
    READ_FIELDS,
    price_rows_state,
)

URL = "https://offer-new.1688.com/{path}/publish.htm?draftId={draft_id}"

# 这张表单上"有没有价格阶梯表"—— 工业品那张有，消费品那张是「单价 + 可售数量」。
HAS_LADDER = r"""
(() => !!([...document.querySelectorAll('table')].find(tb =>
  [...tb.querySelectorAll('th')].some(th => (th.innerText || '').trim() === '单价'))))()
"""

# 页面上有哪些被平台标为必填的项（红色星号 / 校验文案）。
REQUIRED_HINTS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, '');
  const out = {errors: [], starred: []};
  for (const el of document.querySelectorAll(
      '.next-form-item-help, .ant-form-item-explain, .error-tip, .next-message-content')) {
    if (!el.getBoundingClientRect().height) continue;
    const text = (el.innerText || '').trim();
    if (text) out.errors.push(text);
  }
  for (const el of document.querySelectorAll('label')) {
    const text = norm(el.innerText);
    if (text.includes('*')) out.starred.push(text.slice(0, 24));
  }
  return {errors: [...new Set(out.errors)], starred: [...new Set(out.starred)].slice(0, 25)};
})()
"""


def read_one(port: int, path: str, draft_id: str) -> dict:
    url = URL.format(path=path, draft_id=draft_id)
    try:
        target = cdp.open_tab(port, url)
    except cdp.CdpError as error:
        return {"path": path, "error": f"打不开：{error}"}
    debugger = target.get("webSocketDebuggerUrl")
    if not debugger:
        return {"path": path, "error": "新开的页没有调试地址"}
    session = cdp.CdpSession(debugger, timeout=20.0)
    try:
        session.auto_accept_dialogs()
    except cdp.CdpError:
        pass
    try:
        deadline = time.time() + 75
        ready = False
        while time.time() < deadline:
            try:
                if session.evaluate(FORM_READY_PROBE):
                    ready = True
                    break
            except cdp.CdpError:
                pass
            time.sleep(1.0)
        if not ready:
            return {"path": path, "error": "75 秒内没渲染出表单"}
        facts = session.evaluate(PAGE_FACTS) or {}
        # 地址与类目在 `PAGE_FACTS`；标题/主图/件重尺在 `READ_FIELDS` —— 两个探针各管一段。
        # 混用一个只会读到一串 None，那不是"草稿是空的"，是探针找错了地方
        # （实测就差点因此误判成"字段没写进去"）。
        fields = session.evaluate(READ_FIELDS) or {}
        return {
            "path": path,
            "url": str(facts.get("url"))[:110],
            "draft_id": facts.get("draft_id"),
            "category_name": facts.get("category_name"),
            "has_price_ladder": bool(session.evaluate(HAS_LADDER)),
            "price_rows": session.evaluate(price_rows_state()),
            "title": fields.get("title"),
            "main_image_count": fields.get("main_image_count"),
            "dimension_inputs": fields.get("dimension_inputs"),
            "sku_inputs": fields.get("sku_inputs"),
            "hints": session.evaluate(REQUIRED_HINTS),
        }
    finally:
        session.close()
        try:
            with __import__("urllib.request", fromlist=["urlopen"]).urlopen(
                    f"http://127.0.0.1:{port}/json/close/{target['id']}", timeout=8) as _:
                pass
        except Exception:  # noqa: BLE001 - 关不掉不影响读数，下一步会再清一次
            pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("draft_id", nargs="?", default="6aa897fee4b0ff726df08f88")
    parser.add_argument("--port", type=int, default=9222)
    args = parser.parse_args()

    results = []
    for path in ("popular", "industry"):
        print(f"=== 用 {path}/publish.htm 打开 {args.draft_id} ===")
        data = read_one(args.port, path, args.draft_id)
        results.append(data)
        print(json.dumps(data, ensure_ascii=False, indent=2)[:1600])
        print()

    print("=== 并排比较 ===")
    keys = ("category_name", "has_price_ladder", "price_rows", "dimension_inputs",
            "sku_inputs", "title")
    for key in keys:
        left = results[0].get(key) if results else None
        right = results[1].get(key) if len(results) > 1 else None
        flag = "同" if left == right else "**不同**"
        print(f"  {key:<18} {flag}")
        if left != right:
            print(f"      popular : {left}")
            print(f"      industry: {right}")
    for item in results:
        print()
        print(f"  {item.get('path')} 的校验提示：")
        for line in (item.get("hints") or {}).get("errors") or []:
            print("    -", line)
        starred = (item.get("hints") or {}).get("starred") or []
        print(f"    带 * 的标签（{len(starred)} 个）：{starred}")

    out = PROJECT_ROOT / "artifacts" / "draft-form-path-probe.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(f"原始读数已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
