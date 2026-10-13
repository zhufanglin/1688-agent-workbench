"""线上最终复验：创作台页面到底渲染出来了没有。

就是抓出白屏的那支探针的收敛版：装错误收集、登录、进页面，
然后读 iframe 自己的错误数组、用的哪个 bundle、#root 有没有子节点、界面上有什么字。
"""

from __future__ import annotations

import json
import pathlib
import sys
import time

sys.path.insert(0, '/opt/1688-agent/backend')

from app.services.listing_browser import cdp  # noqa: E402

env = {}
for _line in pathlib.Path('/opt/1688-agent/backend/.env').read_text(encoding='utf-8').splitlines():
    _line = _line.strip()
    if _line and not _line.startswith('#') and '=' in _line:
        _k, _, _v = _line.partition('=')
        env[_k.strip()] = _v.strip().strip('"').strip("'")

COLLECTOR = (
    "window.__errs=[];"
    "window.addEventListener('error',e=>window.__errs.push(String(e.message)),true);"
)

LOGIN_JS = (
    'fetch("/api/session",{method:"POST",headers:{"content-type":"application/json"},'
    'body:JSON.stringify({username:%s,password:%s})}).then(r=>r.status)'
    % (json.dumps(env.get('LOGIN_USERNAME')), json.dumps(env.get('LOGIN_PASSWORD')))
)

READ_BUNDLE = (
    '(()=>{const d=document.querySelector("iframe").contentDocument;'
    'return d?[...d.scripts].map(x=>x.src.split("/").pop()).join():  "无";})()'
)
READ_ROOT = (
    '(()=>{const d=document.querySelector("iframe").contentDocument;'
    'const r=d&&d.getElementById("root");return r?String(r.childElementCount):"没有root";})()'
)
READ_TEXT = (
    '(()=>{const d=document.querySelector("iframe").contentDocument;'
    'return d?(d.body.innerText||"").replace(/\\s+/g," ").slice(0,180):"无";})()'
)


def main() -> None:
    tab = cdp.open_tab(9222, 'http://127.0.0.1:8080/login.html')
    session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=60)
    session.send('Page.enable')
    session.send('Page.addScriptToEvaluateOnNewDocument', {'source': COLLECTOR})
    time.sleep(3)
    session.evaluate(LOGIN_JS, await_promise=True)
    session.evaluate('location.href="/#/creative-studio"; true')
    time.sleep(10)

    print('外层地址:', session.evaluate('location.href'))
    print('iframe 报错:', session.evaluate(
        'JSON.stringify(document.querySelector("iframe").contentWindow.__errs||[])'))
    print('iframe bundle:', session.evaluate(READ_BUNDLE))
    print('root 子节点:', session.evaluate(READ_ROOT))
    print('界面文字:', session.evaluate(READ_TEXT))
    session.close()


if __name__ == '__main__':
    main()
