"""查清"CSS 明明在产物里、浏览器却不生效"这件事。

判据：把浏览器**真正拿到的那份 CSS 文本**取回来搜 360px，
再看页面上到底有几个样式表、有没有内联 <style>。
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

import httpx                                    # noqa: E402
from app.services.listing_browser import cdp    # noqa: E402

APP = 'http://127.0.0.1:8131'
FRAME = 'iframe[data-od-id="creative-studio-frame"]'

JS = r"""
(async () => {
  const f = document.querySelector('%FRAME%');
  const d = f.contentDocument;
  const sheets = [...d.querySelectorAll('link[rel=stylesheet]')].map(x => x.href);
  const inlined = d.querySelectorAll('style').length;
  const css = sheets.length ? await (await fetch(sheets[0])).text() : '';
  const g = d.querySelector('.studio-grid');
  return JSON.stringify({
    sheets: sheets,
    inline_style_tags: inlined,
    css_length: css.length,
    has_360px: css.indexOf('360px'),
    has_studio_wall: css.indexOf('.studio-wall'),
    has_base_296: css.indexOf('296px minmax(380px'),
    grid_class: g ? g.className : 'n/a',
    grid_columns: g ? getComputedStyle(g).gridTemplateColumns : 'n/a',
    viewport: f.contentWindow.innerWidth,
  }, null, 1);
})()
""".replace('%FRAME%', FRAME)


def main() -> None:
    src = (ROOT / 'backend' / 'run_workbench.py').read_text(encoding='utf-8')
    with httpx.Client(base_url=APP, timeout=60) as client:
        login = client.post('/api/session', json={
            'username': re.search(r'login_username="([^"]+)"', src).group(1),
            'password': re.search(r'login_password="([^"]+)"', src).group(1)})
        cookie = next(iter(login.cookies.jar))

    tab = cdp.open_tab(9222, f'{APP}/login.html')
    s = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=90)
    s.send('Network.enable')
    s.send('Network.setCookie', {'name': cookie.name, 'value': cookie.value,
                                 'domain': '127.0.0.1', 'path': '/', 'httpOnly': True})
    s.evaluate("location.href='/#/creative-studio'; true")
    time.sleep(10)
    print(s.evaluate(JS, await_promise=True))
    s.close()


if __name__ == '__main__':
    main()
