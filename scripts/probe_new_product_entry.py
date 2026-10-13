"""多候选探测：找出「新建商品」的正确入口地址。

逐个在我们的新标签页里打开候选地址、读页面状态，然后立刻关掉这个标签页。
只读：不填字段、不点保存/发布。人工正在用的标签页一律不碰。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

CANDIDATES = [
    "https://offer-new.1688.com/popular/select.htm",
    "https://offer-new.1688.com/popular/select.htm?operator=new",
    "https://offer-new.1688.com/popular/publish.htm?operator=new&catId=124362001",
]

STATE = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const titleInput = [...document.querySelectorAll('input,textarea')]
    .find(el => (el.placeholder || '').includes('产品名称'));
  const namer = document.querySelector('.module-cat-namer');
  const draft = location.href.match(/draftId=([0-9a-zA-Z]+)/);
  // 类目选择页的特征：一串可点的类目名 / "常用类目" 之类的字样
  const catLinks = [...document.querySelectorAll('a,li,span')]
    .filter(el => {
      const t = (el.textContent || '').trim();
      if (!t || t.length > 10) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && r.height < 44;
    })
    .map(el => (el.textContent || '').trim());
  return {
    url: location.href.slice(0, 170),
    title: document.title.slice(0, 50),
    has_title_input: !!titleInput,
    save_button: !!document.getElementById('saveDraftButton'),
    category_text: namer ? namer.innerText.replace(/\\s+/g, ' ').slice(0, 50) : null,
    draft_id: draft ? draft[1] : null,
    looks_like_error: /系统错误|出错啦|SYS_ERROR/.test(text),
    common_cats: /常用类目/.test(text),
    sample_links: catLinks.slice(0, 14),
    body: text.slice(0, 260),
  };
})()
"""


def probe(port: int, url: str) -> dict:
    target = cdp.open_tab(port, url)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 45
        state: dict = {}
        while time.time() < deadline:
            try:
                state = session.evaluate(STATE) or {}
            except cdp.CdpError:
                time.sleep(2)
                continue
            if state.get("has_title_input") or state.get("common_cats") \
                    or state.get("looks_like_error"):
                break
            time.sleep(2)
        # 类目页常常是异步渲染的，再给一次机会
        if not state.get("common_cats") and not state.get("has_title_input"):
            try:
                state = session.evaluate(STATE) or state
            except cdp.CdpError:
                pass
        return state
    finally:
        session.close()
        try:
            browser = cdp.CdpSession(
                json.loads(__import__("urllib.request", fromlist=["request"])
                           .urlopen(f"http://127.0.0.1:{port}/json/version",
                                    timeout=8).read())["webSocketDebuggerUrl"],
                timeout=10)
            browser.send("Target.closeTarget", {"targetId": target["id"]}, timeout=10)
            browser.close()
        except Exception as error:  # noqa: BLE001
            print(f"    （关页失败：{error}）")


def main() -> int:
    port = 9222
    for url in CANDIDATES:
        print("=" * 70)
        print("候选：", url)
        try:
            state = probe(port, url)
        except Exception as error:  # noqa: BLE001
            print("  失败：", type(error).__name__, str(error)[:150])
            continue
        print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
