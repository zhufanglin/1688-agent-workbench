"""线上复验：从**公网入口**走一遍，把三件事都验到。

1. 布局重排（两栏 + 主区 tab + 底部整宽作品墙）；
2. 画面文案控件已删、只剩只读回显；
3. 润色真的带上了参考图（**这条要走真实模型**，所以单独用一个短需求）。

凭据只在服务器进程内从 .env 读，不打印。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, '/opt/1688-agent/backend')

import httpx                                    # noqa: E402
from app.services.listing_browser import cdp     # noqa: E402

BASE = 'http://127.0.0.1:8080'
FRAME = 'iframe[data-od-id="creative-studio-frame"]'


def env() -> dict[str, str]:
    values: dict[str, str] = {}
    raw = Path('/opt/1688-agent/backend/.env').read_text(encoding='utf-8')
    for line in raw.splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            key, _, value = line.partition('=')
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def main() -> None:
    values = env()
    with httpx.Client(base_url=BASE, timeout=120) as client:
        login = client.post('/api/session', json={'username': values.get('LOGIN_USERNAME'),
                                                  'password': values.get('LOGIN_PASSWORD')})
        print('登录:', login.status_code)
        if login.status_code != 200:
            print(login.text[:200])
            return
        cookie = next(iter(login.cookies.jar))

        print('--- 接口层 ---')
        print('  POST /studio/api/copy/derive →', end=' ')
        r = client.post('/studio/api/copy/derive', json={'brief': '海报，下面写“限时特惠”'})
        print(r.status_code, r.json().get('note') if r.status_code == 200 else r.text[:120])
        print('  POST /studio/api/copy/draft（已删）→',
              client.post('/studio/api/copy/draft', json={'brief': 'x'}).status_code)
        print('  POST /studio/api/prompt/polish（带一张真图）→', end=' ')
        png = client.post('/studio/api/files',
                          files={'file': ('t.png', _png(), 'image/png')})
        fid = png.json()['id'] if png.status_code == 200 else None
        if fid:
            polished = client.post('/studio/api/prompt/polish', json={
                'brief': '给我这个商品做一张主图，白底，拍得干净点',
                'references': [{'file_id': fid, 'role': 'product'}]})
            if polished.status_code == 200:
                data = polished.json()
                print(polished.status_code, f"看过 {data['references']} 张图")
                print('   润色结果:', data['prompt'][:110])
                print('   用户没写却出现:', data['unrequested'] or '（无）')
            else:
                print(polished.status_code, polished.text[:160])

    tab = cdp.open_tab(9222, f'{BASE}/login.html')
    s = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=90)
    s.send('Page.enable')
    s.send('Page.addScriptToEvaluateOnNewDocument', {'source': (
        "window.__errs=[];window.addEventListener('error',e=>window.__errs.push("
        "String(e.message)+' @'+(e.filename||'').split('/').pop()+':'+(e.lineno||0)),true);")})
    s.send('Network.enable')
    s.send('Network.setCookie', {'name': cookie.name, 'value': cookie.value,
                                 'domain': '127.0.0.1', 'path': '/', 'httpOnly': True})
    s.evaluate("location.href='/#/creative-studio'; true")
    time.sleep(12)

    print('\n--- 浏览器层（公网入口） ---')
    print('  外层地址:', s.evaluate('location.href'))
    print('  创作台 bundle:', s.evaluate(
        "(()=>{const d=document.querySelector('" + FRAME + "').contentDocument;"
        "return [...d.scripts].map(x=>x.src.split('/').pop()).join();})()"))
    print('  iframe 报错:', s.evaluate(
        "JSON.stringify(document.querySelector('" + FRAME + "').contentWindow.__errs||[])"))
    print('  #root 子节点:', s.evaluate(
        "(()=>{const d=document.querySelector('" + FRAME + "').contentDocument;"
        "return d.getElementById('root').childElementCount;})()"))
    print('  布局:', s.evaluate("""(() => {
  const d = document.querySelector('""" + FRAME + """').contentDocument;
  const g = d.querySelector('.studio-grid'); if (!g) return '没有 .studio-grid';
  const cols = getComputedStyle(g).gridTemplateColumns.split(' ').map(x => Math.round(parseFloat(x)));
  const w = d.querySelector('.studio-wall');
  const wr = w ? w.getBoundingClientRect() : null;
  const gr = g.getBoundingClientRect();
  return JSON.stringify({列数: cols.length, 列宽: cols,
    底部作品墙: wr ? {宽: Math.round(wr.width), 整宽: Math.abs(wr.width - gr.width) < 2,
                    卡片: d.querySelectorAll('.wall-card').length} : '没有',
    主区tab: [...d.querySelectorAll('.canvas-tabs button')].map(b => b.innerText.trim()),
    还有画面文案控件: (d.body.innerText || '').includes('画面文案'),
    有只读回显: !!d.querySelector('.copy-echo')}, null, 1);})()"""))
    print('  收尾报错:', s.evaluate(
        "JSON.stringify(document.querySelector('" + FRAME + "').contentWindow.__errs||[])"))
    s.close()


def _png() -> bytes:
    """一张 32×32 的纯色 PNG（只为了走通链路，不涉及任何真实商品）。"""
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (32, 32), (210, 225, 240)).save(buf, format='PNG')
    return buf.getvalue()


if __name__ == '__main__':
    main()
