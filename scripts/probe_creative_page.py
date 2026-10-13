"""真机验证：并进工作台后的「电商创作台」页面。

本地实例的登录口令是**硬编码在 `backend/run_workbench.py` 里**的（不是 .env），
这里直接从那份源码里取，**不打印**。拿到会话后把 cookie 装进 Chrome，
再去页面上真的点一遍 —— 只靠测试客户端不算数。
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

APP = 'http://127.0.0.1:8131'


def local_credentials() -> tuple[str, str]:
    source = (ROOT / 'backend' / 'run_workbench.py').read_text(encoding='utf-8')
    user = re.search(r'login_username="([^"]+)"', source)
    secret = re.search(r'login_password="([^"]+)"', source)
    if not user or not secret:
        raise SystemExit('本地启动脚本里没有找到登录凭据')
    return user.group(1), secret.group(1)


def login() -> tuple[str, str]:
    user, secret = local_credentials()
    with httpx.Client(base_url=APP, timeout=60) as client:
        response = client.post('/api/session', json={'username': user, 'password': secret})
        print('登录:', response.status_code)
        if response.status_code != 200:
            raise SystemExit('登录失败：' + response.text[:120])
        for cookie in response.cookies.jar:
            return cookie.name, cookie.value
    raise SystemExit('登录成功但没拿到 cookie')


PAGE_STATE = r"""
(() => {
  const page = document.querySelector('.studio-page');
  if (!page) return JSON.stringify({rendered: false, body: document.body.innerText.slice(0, 120)});
  const counts = [...page.querySelectorAll('.studio-count')].map((e) => e.innerText.trim());
  const templateOptions = [...page.querySelectorAll('select')][0]
    ? [...[...page.querySelectorAll('select')][0].options].filter((o) => o.value && o.value !== 'auto')
    : [];
  return JSON.stringify({
    rendered: true,
    h1: page.querySelector('h1') ? page.querySelector('h1').innerText : '',
    counts,
    template_option_count: templateOptions.length,
    first_templates: templateOptions.slice(0, 3).map((o) => o.text),
    still_says_8142: document.body.innerHTML.includes('8142'),
  });
})()
"""

FILL_AND_RUN = r"""
(() => {
  const page = document.querySelector('.studio-page');
  const box = page.querySelector('textarea');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
  setter.call(box, '以超现实云朵为主题做一张社媒海报，保留商品外观');
  box.dispatchEvent(new Event('input', {bubbles: true}));
  const btn = [...page.querySelectorAll('button')].find((b) => /生成提示词/.test(b.innerText));
  if (!btn || btn.disabled) return 'BUTTON_DISABLED';
  btn.click();
  return 'CLICKED';
})()
"""

READ_RESULT = r"""
(() => {
  const page = document.querySelector('.studio-page');
  const chips = [...page.querySelectorAll('.studio-selection code')].map((e) => e.innerText);
  const prompt = page.querySelector('.studio-prompt');
  const provenance = page.querySelector('.studio-provenance');
  const err = page.querySelector('.studio-error');
  return JSON.stringify({
    selection: chips,
    prompt_length: prompt ? prompt.innerText.length : 0,
    prompt_head: prompt ? prompt.innerText.slice(0, 90) : '',
    provenance: provenance ? provenance.innerText.replace(/\s+/g, ' ').slice(0, 130) : '',
    error: err ? err.innerText : '',
  });
})()
"""


def main() -> None:
    name, value = login()
    targets = [t for t in cdp.list_targets(9222)
               if t.get('type') == 'page' and '127.0.0.1:8131' in t.get('url', '')]
    if targets:
        target = targets[0]
    else:
        target = cdp.open_tab(9222, APP + '/#/creative-studio')
    session = cdp.CdpSession(target['webSocketDebuggerUrl'], timeout=60)
    session.send('Network.enable')
    session.send('Network.setCookie', {
        'name': name, 'value': value, 'domain': '127.0.0.1', 'path': '/', 'httpOnly': True,
    })
    session.evaluate("location.href = '/#/creative-studio'; true")
    time.sleep(6)
    print('页面状态:', session.evaluate(PAGE_STATE))

    print('填需求并点生成:', session.evaluate(FILL_AND_RUN))
    for _ in range(6):
        time.sleep(2)
        result = session.evaluate(READ_RESULT)
        if '"prompt_length":0' not in result.replace(' ', ''):
            print('结果:', result)
            break
    else:
        print('结果（超时，可能仍在请求）:', session.evaluate(READ_RESULT))
    session.close()


if __name__ == '__main__':
    main()
