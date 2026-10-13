"""核对：纸盒类目走「现货」时，落到哪张表单、字段是不是和已验证过的那套一样。

只打开表单、只读结构；**不填、不保存、不发布**。用完关掉自己开的标签页。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import (  # noqa: E402
    CdpBrowserDriver, COLOR_FINDER, HEIGHT_FINDER, column_finder,
)

PORT = 9222
CATEGORY = "包装 > 纸类包装容器 > 纸盒"

FORM = """
(() => {
  const heads = [...document.querySelectorAll('th')]
    .map(e => (e.innerText || '').replace(/\\s+/g, '').trim())
    .filter(t => t && t.length < 24);
  const text = (document.body.innerText || '').replace(/\\s+/g, ' ');
  const required = (text.match(/[“"][^”"]{2,14}[”"]不能为空/g) || [])
    .map(t => t.replace(/[“"”]/g, '')).slice(0, 8);
  const labels = [...document.querySelectorAll('label')]
    .map(e => (e.innerText || '').replace(/\\s+/g, '').trim())
    .filter(t => t && t.length < 14).slice(0, 20);
  return {
    url: location.href.slice(0, 120),
    has_title: !!([...document.querySelectorAll('input,textarea')]
      .find(e => (e.placeholder || '').includes('产品名称'))),
    has_save: !!document.getElementById('saveDraftButton'),
    table_heads: [...new Set(heads)].slice(0, 20),
    required_hints: required,
    labels: [...new Set(labels)],
  };
})()
"""


def main() -> int:
    driver = CdpBrowserDriver(PORT, "probe")
    try:
        print(f"用生产代码走一遍：商品类型=现货，类目={CATEGORY}")
        facts = driver.open_new_product("现货", CATEGORY)
        print("  落地地址：", str(facts.get("url"))[:110])
        print("  页面类目：", facts.get("category_name"))
        session = driver.session
        time.sleep(2)

        data = session.evaluate(FORM, timeout=25) or {}
        print()
        print("=== 表单结构 ===")
        print("  标题框:", data.get("has_title"), " 保存按钮:", data.get("has_save"))
        print("  表格列头:", json.dumps(data.get("table_heads"), ensure_ascii=False))
        print("  必填提示:", json.dumps(data.get("required_hints"), ensure_ascii=False))
        print("  页面标签:", json.dumps(data.get("labels"), ensure_ascii=False))

        print()
        print("=== 我们那几个写入器能不能定位 ===")
        checks = (
            ("单价", column_finder("单价", 2)),
            ("可售数量", column_finder("可售数量", 3)),
            ("长(cm)", column_finder("长(cm)", 4)),
            ("重量(g)", column_finder("重量(g)", 4)),
            ("颜色规格", COLOR_FINDER),
            ("高度规格", HEIGHT_FINDER),
        )
        for label, finder in checks:
            found = session.evaluate(f"(() => !!({finder}))()")
            print(f"  {label:<8} → {'找到' if found else '找不到'}")
    finally:
        session = getattr(driver, "session", None)
        target_id = None
        if session is not None:
            try:
                target_id = session.evaluate(
                    "1") and None  # 占位：下面按 URL 找自己的页
            except cdp.CdpError:
                pass
        driver.close()
        time.sleep(1)
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=8) as r:
            ws = json.load(r)["webSocketDebuggerUrl"]
        browser = cdp.CdpSession(ws, timeout=10)
        for tab in cdp.list_targets(PORT):
            url = tab.get("url") or ""
            if tab.get("type") == "page" and "publish.htm" in url \
                    and "draftId=" not in url and "6aa66093" not in url:
                browser.send("Target.closeTarget", {"targetId": tab["id"]}, timeout=10)
                print("\n已关掉这次开的表单页", tab["id"][:8])
        browser.close()
    print("\n（没填任何字段、没保存、没发布）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
