"""验证重排后的布局：**量真实的框，不靠"看起来对"**。

对照的参考页骨架（runninghub ai-detail，2026-09-16 实测）：
  .ai-detail-card  左 .ai-side[480] + 右 .ai-detail-right-col[900]（含 tab 与 .cover-stage）
  .ai-community    [1380 整宽] 下方作品墙

本页要满足的是同一套结构关系：
  1. 两栏：左栏装**全部参数**（素材/需求/模板/技能/模型 + 生成按钮），主区在右；
  2. 主区顶部有 tab，能切到「设计库详情」；
  3. 页面底部有一条**整宽**的「创作记录」作品墙（宽度≈整页宽，而不是某一栏）；
  4. 原版界面照常渲染、iframe 零报错、左栏能独立滚动。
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


def main() -> None:
    with httpx.Client(base_url=APP, timeout=60) as client:
        login = client.post('/api/session', json=dict(zip(('username', 'password'), credentials())))
        print('登录:', login.status_code)
        cookie = next(iter(login.cookies.jar))

    tabs = [t for t in cdp.list_targets(9222)
            if t.get('type') == 'page' and '127.0.0.1:8131' in t.get('url', '')]
    tab = tabs[0] if tabs else cdp.open_tab(9222, f'{APP}/login.html')
    s = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=90)
    s.send('Page.enable')
    s.send('Page.addScriptToEvaluateOnNewDocument', {'source': (
        "window.__errs=[];window.addEventListener('error',e=>window.__errs.push("
        "String(e.message)+' @'+(e.filename||'').split('/').pop()+':'+(e.lineno||0)),true);")})
    s.send('Network.enable')
    s.send('Network.setCookie', {'name': cookie.name, 'value': cookie.value,
                                 'domain': '127.0.0.1', 'path': '/', 'httpOnly': True})
    s.evaluate("location.href='/#/creative-studio'; true")
    time.sleep(3)
    s.evaluate('location.reload(); true')
    time.sleep(9)

    print('bundle:', s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  return d?[...d.scripts].map(x=>x.src.split('/').pop()).join(','):'无';})()"""))
    print('iframe 报错:', s.evaluate(
        "JSON.stringify(document.querySelector('iframe').contentWindow.__errs||'拿不到')"))
    print('root 子节点:', s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  const r=d&&d.getElementById('root');return r?String(r.childElementCount):'没有root';})()"""))

    print('\n--- ① 两栏与左栏内容 ---')
    print(s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  const g=d.querySelector('.studio-grid');
  if(!g) return '没有 .studio-grid';
  const cols=getComputedStyle(g).gridTemplateColumns.split(' ').map(x=>Math.round(parseFloat(x)));
  const out={列数:cols.length,列宽:cols,还有没有右栏options:!!d.querySelector('.options-panel')};
  const left=d.querySelector('.input-panel');
  if(left){
    const r=left.getBoundingClientRect();
    out.左栏尺寸=[Math.round(r.width),Math.round(r.height)];
    const text=(left.innerText||'').replace(/\\s+/g,' ');
    out.左栏含=  {素材:text.includes('商品素材'),需求:text.includes('你想做一张什么图'),
                  模板:text.includes('选择场景模板'),技能:text.includes('搭配设计技能'),
                  模型:text.includes('模型与画幅'),生成按钮:!!left.querySelector('.generate-button')};
    out.左栏可独立滚动=getComputedStyle(left).overflowY;
  }
  const c=d.querySelector('.canvas-panel');
  if(c){const r=c.getBoundingClientRect();out.主区尺寸=[Math.round(r.width),Math.round(r.height)];}
  return JSON.stringify(out,null,1);})()"""))

    print('\n--- ② 主区 tab 能否切换 ---')
    print(s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  const tabs=[...d.querySelectorAll('.canvas-tabs button')].map(b=>b.innerText.trim());
  return JSON.stringify({tab:tabs,当前选中:[...d.querySelectorAll('.canvas-tabs button')].filter(b=>b.classList.contains('active')).map(b=>b.innerText.trim())});})()"""))
    s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  [...d.querySelectorAll('.canvas-tabs button')].find(b=>/设计库详情/.test(b.innerText)).click();
  return 1;})()""")
    time.sleep(1)
    print('切到设计库详情后:', s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  const p=d.querySelector('.library-pane');
  return JSON.stringify({存在:!!p, 文字:p?(p.innerText||'').replace(/\\s+/g,' ').slice(0,150):''});})()"""))
    s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  [...d.querySelectorAll('.canvas-tabs button')].find(b=>/当前作品/.test(b.innerText)).click();
  return 1;})()""")
    time.sleep(1)

    print('\n--- ③ 底部整宽作品墙 ---')
    print(s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  const w=d.querySelector('.studio-wall');
  if(!w) return '没有 .studio-wall';
  const r=w.getBoundingClientRect();
  const g=d.querySelector('.studio-grid').getBoundingClientRect();
  const c=d.querySelector('.canvas-panel').getBoundingClientRect();
  return JSON.stringify({
    作品墙宽:Math.round(r.width), 两栏总宽:Math.round(g.width), 主区宽:Math.round(c.width),
    是否整宽:Math.abs(r.width-Math.max(g.width,c.width))<2,
    卡片数:d.querySelectorAll('.wall-card').length,
    文字:(w.innerText||'').replace(/\\s+/g,' ').slice(0,80)},null,1);})()"""))

    print('\n--- ④ 交付前的总检查 ---')
    print(s.evaluate("""(() => {
  const d=document.querySelector('iframe').contentDocument;
  const text=(d.body.innerText||'');
  return JSON.stringify({
    标题:d.title,
    还有画面文案:text.includes('画面文案'),
    还是原版界面:text.includes('商品素材')&&text.includes('从一张商品图开始'),
  });})()"""))
    print('收尾 iframe 报错:', s.evaluate(
        "JSON.stringify(document.querySelector('iframe').contentWindow.__errs||[])"))
    s.close()


if __name__ == '__main__':
    main()
