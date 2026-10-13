"""试一件事：能不能借已登录的控制台会话，直接打控制台的内部网关。

如果行，就能用**云助手（RunCommand）**在服务器上跑一条命令 —— 那么把部署公钥写进
`~/.ssh/authorized_keys` 这一步就完全不需要人去控制台点任何按钮。

**本脚本只读**：只调 `DescribeCloudAssistantStatus`（查云助手装没装、在不在线）。

两个已经踩过的坑（都写在这里，免得下次重踩）：

1. `https://ecs.console.aliyun.com/api/<Action>` **不是网关** —— 它返回 356KB 的 SPA
   外壳 HTML。真正的网关是 `https://ecsnew.console.aliyun.com/data/api.json`
   （表单体：`product/action/params/collina/region`），这些是从 CDP 的 `Network` 域
   抓出来的，不是猜的。**别靠猜接口名。**
2. 网关要一个 `token`，而且它**每次请求都变**（`secToken` 则是整会话常量）。
   第一版把钩子装在页面加载完之后，什么都没抓到；把 `Page.reload` 当成"再触发一次"
   更是错的 —— reload 会重建 JS 上下文，钩子当场消失。正确做法是把钩子用
   `Page.addScriptToEvaluateOnNewDocument` 注入，它会在**每个新文档的脚本之前**跑。

用法：
    python scripts/probe_aliyun_gateway.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

URL = ("https://ecs.console.aliyun.com/server/i-7xvgduhoh1tminoks0zt/detail"
       "?regionId=cn-guangzhou")

INSTANCE = "i-7xvgduhoh1tminoks0zt"
REGION = "cn-guangzhou"

# 同时钩 fetch 与 XHR。上一版只钩 fetch，且只在 `typeof body === 'string'` 时记录 ——
# 控制台前端很可能用 URLSearchParams/FormData，那样会**静默漏掉**，
# 看起来像"页面没调接口"，其实是我们没看见。
HOOK = r"""
(() => {
  if (window.__REQS__) return 'already';
  window.__REQS__ = [];
  const rec = (body) => {
    try {
      let s = '';
      if (typeof body === 'string') s = body;
      else if (body && typeof body.toString === 'function') s = body.toString();
      if (s.indexOf('action=') < 0) return;
      const q = new URLSearchParams(s);
      window.__REQS__.push({
        action: q.get('action'), secToken: q.get('secToken'), token: q.get('token'),
        umid: q.get('umid'), product: q.get('product'), region: q.get('region'),
        params: (q.get('params') || '').slice(0, 240),
      });
    } catch (e) {}
  };
  const of = window.fetch;
  window.fetch = function (...args) {
    try { rec((args[1] || {}).body); } catch (e) {}
    return of.apply(this, args);
  };
  const oo = XMLHttpRequest.prototype.open;
  const os = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, u, ...r) { return oo.call(this, m, u, ...r); };
  XMLHttpRequest.prototype.send = function (b) {
    try { rec(b); } catch (e) {}
    return os.call(this, b);
  };
  return 'installed';
})()
"""


def close_only(port: int, target_id: str) -> None:
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/json/close/{target_id}", timeout=8):
            pass
    except Exception:  # noqa: BLE001
        pass
    time.sleep(1.0)


CALL = """
(async () => {
  const {sec, tok, withTokens} = %s;
  const action = 'DescribeCloudAssistantStatus';
  const form = new URLSearchParams();
  form.set('product', 'ecs');
  form.set('action', action);
  form.set('params', JSON.stringify({
    RegionId: %s, InstanceIds: JSON.stringify([%s]), MaxResults: 10,
  }));
  form.set('collina', '');
  form.set('region', %s);
  if (withTokens) { form.set('secToken', sec); form.set('token', tok); }
  try {
    const r = await fetch('https://ecsnew.console.aliyun.com/data/api.json?action='
                          + action, {
      method: 'POST', credentials: 'include',
      headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: form.toString(),
    });
    return JSON.stringify({status: r.status, head: (await r.text()).slice(0, 700)});
  } catch (e) { return JSON.stringify({error: String(e)}); }
})()
"""


def main() -> int:
    port = 9222
    before = {i["id"] for i in cdp.list_targets(port) if i.get("type") == "page"}
    print(f"打开前有 {len(before)} 个标签页")

    target = cdp.open_tab(port, URL)
    mine = target["id"]
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=25.0)
    session.auto_accept_dialogs()

    try:
        for _ in range(40):
            if session.evaluate("document.readyState === 'complete'"):
                break
            time.sleep(1)
        # 关键：钩子在**新文档的脚本之前**跑，这样 reload 之后依然在。
        session.send("Page.addScriptToEvaluateOnNewDocument", {"source": HOOK})
        print("已注册提前注入。reload 一次，让页面重新把所有接口调一遍…")
        session.send("Page.reload", {"ignoreCache": False})
        time.sleep(5)
        for _ in range(40):
            try:
                if session.evaluate("document.readyState === 'complete'"):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1)

        reqs: list[dict] = []
        for _ in range(20):
            time.sleep(2)
            raw = session.evaluate("JSON.stringify(window.__REQS__ || [])") or "[]"
            reqs = json.loads(raw)
            if len(reqs) >= 8:
                break
        print(f"\n抄到 {len(reqs)} 条真实调用：")
        for item in reqs[:25]:
            print(f'  {item["action"]:<40} token={str(item["token"])[:26]:<28} '
                  f'params={item["params"][:60]}')

        # 取最近一条带 token 的，立刻用来试一次只读调用。
        fresh = next((i for i in reversed(reqs) if i.get("token")), None)
        print("\n拿来试的令牌：", {k: fresh.get(k) for k in ("action", "secToken", "token")}
              if fresh else None)

        for label, use in (("不带令牌", False), ("带刚抄到的令牌", True)):
            expr = CALL % (
                json.dumps({"sec": (fresh or {}).get("secToken", ""),
                            "tok": (fresh or {}).get("token", ""),
                            "withTokens": use}),
                json.dumps(REGION), json.dumps(INSTANCE), json.dumps(REGION),
            )
            print(f"\n== {label} ==")
            print(session.evaluate(expr, await_promise=True))
    finally:
        session.close()
        close_only(port, mine)

    after = {i["id"] for i in cdp.list_targets(port) if i.get("type") == "page"}
    print(f"\n关闭后剩 {len(after)} 个标签页；我这次泄漏的页：{len(after - before)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
