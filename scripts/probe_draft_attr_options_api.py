"""直接调 `draft-attribute-options` 看真实返回（绕开探测脚本 60 秒的上限）。

顺带量一下耗时：这一路要接管草稿页 + 逐个点开下拉，慢是正常的，
但"每一项到底读到了什么"必须看清楚 —— 读到 0 项时要能判断是
"平台没给选项"还是"我们没读出来"。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.listing_browser import cdp  # noqa: E402

CDP_PORT = 9222
DRAFT_ID = "6aa91aade4b07904ac8c34b0"
APP = "http://127.0.0.1:8131"


def main() -> None:
    target = [
        t for t in cdp.list_targets(CDP_PORT)
        if t.get("type") == "page" and "/#/listing" in t.get("url", "")
    ][0]
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=240)
    expression = """
(async () => {
  const t0 = Date.now();
  const url = '%s/api/listing-browser/draft-attribute-options?draft_id=%s';
  const r = await fetch(url, {credentials: 'same-origin'});
  const d = await r.json();
  const out = {};
  for (const key of Object.keys(d.attributes || {})) {
    const v = d.attributes[key] || {};
    out[key] = {count: (v.options || []).length,
                options: (v.options || []).slice(0, 6),
                note: (v.note || '').slice(0, 40)};
  }
  return JSON.stringify({ms: Date.now() - t0, http: r.status,
                         attributes: out, budget_note: d.note || ''}, null, 1);
})()
""" % (APP, DRAFT_ID)
    print(session.evaluate(expression, await_promise=True, timeout=240))
    session.close()


if __name__ == "__main__":
    main()
