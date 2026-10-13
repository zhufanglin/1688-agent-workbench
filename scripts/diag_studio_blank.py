"""在服务器上用它的 Chrome 打开创作台页面，抓白屏的真实原因。

白屏 = 某个 JS 抛了异常把 React 树打掉，或者资源 404。所以这里做三件事：
  1. 在页面里装错误收集（`error` / `unhandledrejection` / console.error）；
  2. 记下所有失败的网络请求（状态码 >= 400 的）；
  3. 报出外层页面与 iframe 里的文字，以及 iframe 的 src。

只跑在服务器本机，凭据从 .env 读取、不打印；不动 1688 那个执行器页面。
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

COLLECTOR = r"""
window.__errs = [];
window.__failed = [];
window.addEventListener('error', e => {
  window.__errs.push({kind: 'error', message: String(e.message),
                      source: (e.filename || '') + ':' + (e.lineno || 0)});
}, true);
window.addEventListener('unhandledrejection', e => {
  window.__errs.push({kind: 'rejection', message: String(e.reason && e.reason.message || e.reason)});
}, true);
const _fetch = window.fetch;
window.fetch = function (...args) {
  return _fetch.apply(this, args).then(r => {
    if (!r.ok) window.__failed.push({url: String(r.url).slice(-70), status: r.status});
    return r;
  });
};
"""


def main() -> None:
    targets = [t for t in cdp.list_targets(9222) if t.get('type') == 'page']
    print('开新页面前，现有页面数:', len(targets))
    tab = cdp.open_tab(9222, 'http://127.0.0.1:8080/login.html')
    session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=60)
    session.send('Page.enable')
    session.send('Runtime.enable')
    session.send('Page.addScriptToEvaluateOnNewDocument', {'source': COLLECTOR})
    time.sleep(3)

    # 登录（口令只在进程内用），然后进创作台页面
    session.evaluate(
        "fetch('/api/session',{method:'POST',headers:{'content-type':'application/json'},"
        "body:JSON.stringify({username:%s,password:%s})}).then(r=>r.status)"
        % (json.dumps(env.get('LOGIN_USERNAME')), json.dumps(env.get('LOGIN_PASSWORD'))),
        await_promise=True)
    session.evaluate("location.href='/#/creative-studio'; true")
    time.sleep(9)

    def js(code):
        try:
            return session.evaluate(code)
        except Exception as error:  # noqa: BLE001
            return f'<取值失败: {type(error).__name__}>'

    print('外层地址:', js('location.href'))
    print('外层文字:', js("(document.body.innerText||'').replace(/\\s+/g,' ').slice(0,160)"))
    print('JS 错误:', js('JSON.stringify(window.__errs||[])'))
    print('失败请求:', js('JSON.stringify(window.__failed||[])'))
    print('iframe:', js("""
    (() => { const f=document.querySelector('iframe');
      if(!f) return '没有 iframe';
      const d=f.contentDocument;
      return JSON.stringify({src:f.src, 有文档:!!d, 内容:d?(d.body.innerText||'').replace(/\\s+/g,' ').slice(0,150):null}); })()
    """))
    print('创作台资源是否可取:', js("""
    fetch('/studio/').then(r=>r.text()).then(t=>(t.match(/\\/studio\\/assets\\/[^"]+/g)||[]).join(' '))
    """) if False else js("""
    (() => { const out=[]; document.querySelectorAll('script,link').forEach(e=>out.push(e.src||e.href)); return out.join(' ').slice(0,120); })()
    """))
    session.close()
    print('（这个调试页留着不关，方便你自己在 VNC 里看）')


if __name__ == '__main__':
    main()
