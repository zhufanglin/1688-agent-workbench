"""量创作台页面的**真实**布局（读对文档，别读错 iframe）。

教训（2026-09-16）：第一版探针用 `document.querySelector('iframe')`，
结果读到的文档里是**工作台自己的 bundle** —— 于是"布局没生效"这个结论
其实是错的。现在先把 iframe 的来源列出来，再按 `data-od-id` 精确取。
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


def main() -> None:
    src = (ROOT / 'backend' / 'run_workbench.py').read_text(encoding='utf-8')
    with httpx.Client(base_url=APP, timeout=60) as client:
        login = client.post('/api/session', json={
            'username': re.search(r'login_username="([^"]+)"', src).group(1),
            'password': re.search(r'login_password="([^"]+)"', src).group(1)})
        print('登录:', login.status_code)
        cookie = next(iter(login.cookies.jar))

    tab = cdp.open_tab(9222, f'{APP}/login.html')
    s = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=90)
    s.send('Page.enable')
    s.send('Page.addScriptToEvaluateOnNewDocument', {'source': (
        "window.__errs=[];window.addEventListener('error',e=>window.__errs.push("
        "String(e.message)+' @'+(e.filename||'').split('/').pop()+':'+(e.lineno||0)),true);")})
    s.send('Network.enable')
    s.send('Network.setCookie', {'name': cookie.name, 'value': cookie.value,
                                 'domain': '127.0.0.1', 'path': '/', 'httpOnly': True})
    s.evaluate("location.href='/#/creative-studio'; true")
    time.sleep(10)

    print('外层地址:', s.evaluate('location.href'))
    print('页面上有几个 iframe:', s.evaluate("document.querySelectorAll('iframe').length"))
    print('各 iframe 的 src:', s.evaluate(
        "JSON.stringify([...document.querySelectorAll('iframe')].map(f=>f.getAttribute('src')))"))
    print('创作台 iframe 的 bundle:', s.evaluate(
        "(()=>{const f=document.querySelector('" + FRAME + "');if(!f)return '没有这个 iframe';"
        "const d=f.contentDocument;return [...d.scripts].map(x=>x.src.split('/').pop()).join();})()"))
    print('创作台 iframe 的样式表:', s.evaluate(
        "(()=>{const d=document.querySelector('" + FRAME + "').contentDocument;"
        "return [...d.querySelectorAll('link[rel=stylesheet]')].map(x=>x.href).join();})()"))

    print('\n--- 布局实量 ---')
    print(s.evaluate("""(() => {
  const f = document.querySelector('""" + FRAME + """');
  const d = f.contentDocument;
  const g = d.querySelector('.studio-grid');
  if (!g) return '没有 .studio-grid';
  const cols = getComputedStyle(g).gridTemplateColumns.split(' ').map(x => Math.round(parseFloat(x)));
  const left = d.querySelector('.input-panel').getBoundingClientRect();
  const main = d.querySelector('.canvas-panel').getBoundingClientRect();
  return JSON.stringify({
    列数: cols.length, 列宽: cols,
    左栏: [Math.round(left.width), Math.round(left.height)],
    主区: [Math.round(main.width), Math.round(main.height)],
    左栏滚动: getComputedStyle(d.querySelector('.input-panel')).overflowY,
    还有右栏options: !!d.querySelector('.options-panel'),
    左栏里有什么: (d.querySelector('.input-panel').innerText || '').replace(/\\s+/g, ' ').slice(0, 120),
  }, null, 1);})()"""))

    print('\n--- 底部作品墙 ---')
    print(s.evaluate("""(() => {
  const d = document.querySelector('""" + FRAME + """').contentDocument;
  const w = d.querySelector('.studio-wall');
  if (!w) return '没有 .studio-wall';
  const r = w.getBoundingClientRect(), g = d.querySelector('.studio-grid').getBoundingClientRect();
  return JSON.stringify({宽: Math.round(r.width), 两栏总宽: Math.round(g.width),
    整宽: Math.abs(r.width - g.width) < 2, 卡片: d.querySelectorAll('.wall-card').length}, null, 1);})()"""))

    print('\n--- 主区 tab ---')
    print(s.evaluate("""(() => {
  const d = document.querySelector('""" + FRAME + """').contentDocument;
  return JSON.stringify([...d.querySelectorAll('.canvas-tabs button')].map(
    b => (b.classList.contains('active') ? '● ' : '○ ') + b.innerText.trim()));})()"""))

    print('\niframe 自己的报错:', s.evaluate(
        "JSON.stringify(document.querySelector('" + FRAME + "').contentWindow.__errs || [])"))
    print('#root 子节点:', s.evaluate(
        "(()=>{const d=document.querySelector('" + FRAME + "').contentDocument;"
        "const r=d.getElementById('root');return r?r.childElementCount:'没有';})()"))
    s.close()


if __name__ == '__main__':
    main()
