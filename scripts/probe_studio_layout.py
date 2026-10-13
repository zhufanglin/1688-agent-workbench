"""量创作台自己的布局（本地实例），用于和参考页做对照。

只读：登录 → 打开页面 → 报出三栏各自的宽度、类名与内容摘要。
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

import httpx  # noqa: E402
from app.services.listing_browser import cdp  # noqa: E402

src = (ROOT / 'backend' / 'run_workbench.py').read_text(encoding='utf-8')
USER = re.search(r'login_username="([^"]+)"', src).group(1)
SECRET = re.search(r'login_password="([^"]+)"', src).group(1)

COLUMNS = r"""
(() => {
  const d = document.querySelector('iframe').contentDocument;
  const g = d.querySelector('.studio-grid');
  if (!g) return '没有 .studio-grid';
  return [...g.children].map((c, i) => {
    const r = c.getBoundingClientRect();
    return `第${i + 1}栏 [${Math.round(r.width)}x${Math.round(r.height)}] class=${c.className}`
      + ` → ${(c.innerText || '').replace(/\s+/g, ' ').slice(0, 120)}`;
  }).join('\n');
})()
"""

REGIONS = r"""
(() => {
  const d = document.querySelector('iframe').contentDocument;
  const seen = new Set();
  d.querySelectorAll('[class]').forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width > 240 && r.height > 120) {
      seen.add(el.className.split(' ')[0] + ' [' + Math.round(r.width) + 'x' + Math.round(r.height) + ']');
    }
  });
  return [...seen].slice(0, 20).join('\n');
})()
"""


def main() -> None:
    with httpx.Client(base_url='http://127.0.0.1:8131', timeout=60) as client:
        response = client.post('/api/session', json={'username': USER, 'password': SECRET})
        print('登录:', response.status_code)
        cookie = next(iter(response.cookies.jar))

    tabs = [t for t in cdp.list_targets(9222)
            if t.get('type') == 'page' and '127.0.0.1:8131' in t.get('url', '')]
    tab = tabs[0] if tabs else cdp.open_tab(9222, 'http://127.0.0.1:8131/login.html')
    session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=60)
    session.send('Network.enable')
    session.send('Network.setCookie', {'name': cookie.name, 'value': cookie.value,
                                       'domain': '127.0.0.1', 'path': '/', 'httpOnly': True})
    session.evaluate("location.href='/#/creative-studio'; true")
    time.sleep(3)
    session.evaluate('location.reload(); true')
    time.sleep(9)

    print('创作台三栏:')
    print(session.evaluate(COLUMNS))
    print()
    print('页面上占位较大的区域:')
    print(session.evaluate(REGIONS))
    session.close()


if __name__ == '__main__':
    main()
