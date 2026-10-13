"""把工作台界面的**真实渲染**截下来（走 CDP，不靠 curl 猜）。

为什么需要这个：`curl` 只能证明 HTML 取得回来，证明不了浏览器能把页面跑起来
（SPA 白屏、JS 报错、接口 401 都长得一样）。演示前要确认"用户打开会看到什么"，
只能用真浏览器渲染一遍。

    python scripts/shot_workbench_ui.py --cdp-port 19222 --base http://127.0.0.1:8080 \
        --token-file /opt/1688-agent/backend/.env --out artifacts/demo

在**服务器上**跑（用本机 Chrome 的调试口），也可以从本机经隧道指向服务器的 CDP。
口令从 `.env` 读，**不打印**。
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

DUMP = r"""
(() => {
  const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ');
  const heads = [...document.querySelectorAll('h1,h2,h3,[class*=step],header span')]
    .map(el => (el.innerText || '').trim()).filter(t => t && t.length < 40).slice(0, 14);
  const inputs = [...document.querySelectorAll('input,textarea,select,button')]
    .map(el => ({tag: el.tagName, type: el.type || '', text: (el.innerText || el.placeholder || '').trim().slice(0, 22)}))
    .filter(x => x.text).slice(0, 26);
  return JSON.stringify({
    url: location.href, title: document.title,
    bodyLen: txt.length, head: txt.slice(0, 400), heads, inputs,
    errors: window.__probeErrors || [],
  });
})()
"""

PROBE_ERRORS = """
window.__probeErrors = [];
window.addEventListener('error', e => window.__probeErrors.push(String(e.message).slice(0,150)));
window.addEventListener('unhandledrejection', e => window.__probeErrors.push('reject: ' + String(e.reason).slice(0,150)));
'ok'
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="截工作台界面（真浏览器渲染）")
    parser.add_argument("--cdp-port", type=int, default=19222)
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default="")
    parser.add_argument("--out", default="artifacts/demo")
    parser.add_argument("--wait", type=float, default=9.0)
    parser.add_argument("--routes", default="/#/dashboard",
                        help="登录后要逐个截的路由，逗号分隔")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    target = cdp.open_tab(args.cdp_port, args.base + "/")
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)

    def shot(name: str) -> Path:
        data = session.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False},
                            timeout=25)["data"]
        path = out / f"{name}.png"
        path.write_bytes(base64.b64decode(data))
        print(f"  截图 {path.name}  {path.stat().st_size} 字节")
        return path

    def dump(label: str) -> dict:
        raw = session.evaluate(DUMP)
        data = json.loads(raw) if isinstance(raw, str) else raw
        print(f"\n--- {label} ---")
        print(f"  url={data['url'][:100]}")
        print(f"  title={data['title']!r}  正文长度={data['bodyLen']}")
        if data.get("heads"):
            print(f"  标题/步骤：{data['heads']}")
        if data.get("inputs"):
            texts = [f"[{i['tag']}] {i['text']!r}" for i in data["inputs"]]
            print(f"  可交互元素（{len(texts)}）：{texts[:14]}")
        print(f"  正文开头：{data['head'][:260]}")
        if data.get("errors"):
            print(f"  ⚠ 页面 JS 报错：{data['errors']}")
        return data

    try:
        time.sleep(args.wait)
        session.evaluate(PROBE_ERRORS)
        dump("登录前")
        shot("01-登录页")

        # 照登录页自己的做法登（它成功后是 location.replace('/#/dashboard')）
        login = session.evaluate(
            "(async () => { const r = await fetch('/api/session', {method: 'POST',"
            " headers: {'Content-Type': 'application/json'},"
            f" body: JSON.stringify({{username: {json.dumps(args.username)},"
            f" password: {json.dumps(args.password)}}})}});"
            " return r.status + ' ' + (await r.text()).slice(0, 140); })()",
            await_promise=True)
        print(f"\n  登录请求 → {login}")

        for index, route in enumerate([r.strip() for r in args.routes.split(",") if r.strip()], 1):
            session.evaluate(f"location.replace({json.dumps(args.base + route)})")
            time.sleep(args.wait)
            session.evaluate(PROBE_ERRORS)
            data = dump(f"登录后 · {route}")
            shot(f"{index:02d}-{route.strip('/#') or 'root'}")
            steps = [h for h in (data.get("heads") or []) if re.search(r"0[123]\s*/", h)]
            if steps:
                print(f"  页面上出现的步骤：{steps}")
    finally:
        session.close()
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{args.cdp_port}/json/close/{target['id']}", timeout=8).read()
            print("\n已关掉自己开的标签页")
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
