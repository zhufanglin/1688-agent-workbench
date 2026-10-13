"""验证「删画面文案 + 从需求自动识别」在浏览器里真的成立。

只看 HTTP 200 不算验（2026-09-16 白屏就是这么漏掉的）。这里三件事都要看：
  1. 原版界面渲染出来（iframe 的 #root 有内容、**零报错**）；
  2. 「画面文案」那一块**确实不见了**（按钮与弹窗都没了）；
  3. 需求里写「下面写“限时特惠”」时，下方**只读回显**认出这句会逐字呈现；
     而需求里不写文字时，回显说"不添加叠加文案"。

在本地实例上跑（`backend/run_workbench.py` 里硬编码了本地登录口令，不打印）。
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


def credentials() -> tuple[str, str]:
    src = (ROOT / 'backend' / 'run_workbench.py').read_text(encoding='utf-8')
    return (re.search(r'login_username="([^"]+)"', src).group(1),
            re.search(r'login_password="([^"]+)"', src).group(1))


def read_echo(session, brief: str) -> dict:
    """把需求写进输入框，再读下方那行回显。"""
    session.evaluate("""
(() => {
  const d = document.querySelector('iframe').contentDocument;
  const el = d.querySelector('#brief');
  const proto = d.defaultView.HTMLTextAreaElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, %s);
  el.dispatchEvent(new d.defaultView.Event('input', {bubbles: true}));
  return el.value;
})()
""" % repr(brief))
    time.sleep(2.0)                 # 回显是 400ms 防抖 + 一次接口往返
    return session.evaluate("""
(() => {
  const d = document.querySelector('iframe').contentDocument;
  const p = d.querySelector('.copy-echo');
  return JSON.stringify({
    exists: !!p,
    exact: !!(p && p.classList.contains('exact')),
    text: p ? (p.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 200) : '',
  });
})()
""")


def main() -> None:
    username, password = credentials()
    with httpx.Client(base_url=APP, timeout=60) as client:
        login = client.post('/api/session', json={'username': username, 'password': password})
        print('登录:', login.status_code)
        if login.status_code != 200:
            print('登录失败，停止。')
            return
        cookie = next(iter(login.cookies.jar))

    tabs = [t for t in cdp.list_targets(9222)
            if t.get('type') == 'page' and '127.0.0.1:8131' in t.get('url', '')]
    tab = tabs[0] if tabs else cdp.open_tab(9222, f'{APP}/login.html')
    session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=90)
    session.send('Page.enable')
    session.send('Page.addScriptToEvaluateOnNewDocument', {'source': (
        "window.__errs=[];"
        "window.addEventListener('error',e=>window.__errs.push("
        "String(e.message)+' @'+(e.filename||'').split('/').pop()+':'+(e.lineno||0)),true);")})
    session.send('Network.enable')
    session.send('Network.setCookie', {'name': cookie.name, 'value': cookie.value,
                                       'domain': '127.0.0.1', 'path': '/', 'httpOnly': True})
    session.evaluate("location.href='/#/creative-studio'; true")
    time.sleep(3)
    session.evaluate('location.reload(); true')
    time.sleep(9)

    print('外层地址:', session.evaluate('location.href'))
    print('iframe 报错:', session.evaluate(
        "JSON.stringify(document.querySelector('iframe').contentWindow.__errs||'拿不到')"))
    print('bundle:', session.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  return d?[...d.scripts].map(x=>x.src.split('/').pop()).join(','):'无';})()"""))
    print('root 子节点:', session.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  const r=d&&d.getElementById('root');
  return r?String(r.childElementCount):'没有root';})()"""))

    print('\n--- 画面文案是否已删干净 ---')
    print(session.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  const text=(d.body.innerText||'');
  return JSON.stringify({
    还有画面文案四个字: text.includes('画面文案'),
    还有拟定文案按钮: text.includes('让 Agent 帮我拟定文案'),
    还有不添加文案按钮: text.includes('不添加文案') && !d.querySelector('.copy-echo'),
    回显位置存在: !!d.querySelector('.copy-echo'),
  });})()"""))

    print('\n--- 回显随需求变化 ---')
    for brief in ('促销海报，下面写“限时特惠”，要显眼',
                  '给我这个商品做张主图，白底，拍得干净点'):
        print(f'  需求：{brief}')
        print('   ', read_echo(session, brief))

    print('\n收尾时 iframe 报错:', session.evaluate(
        "JSON.stringify(document.querySelector('iframe').contentWindow.__errs||[])"))
    session.close()


if __name__ == '__main__':
    main()
