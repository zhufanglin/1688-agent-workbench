"""第三阶段：点开详情页的「插图片」，看它走哪条上传通道（只读侦察）。

前两阶段已经弄清：详情页是 TinyMCE，实例可读可写，图片是阿里图床 URL
（`cbu01.alicdn.com/img/ibank/...`）。现在缺的最后一环是——
**新图片怎么进图床拿到 URL**。详情区有个可见的「插图片」按钮，点它就能看到。

这个脚本只点这一个按钮：不点保存、不点发布、不提交任何东西。
看完弹层结构后尝试关掉它，把页面还原。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222
READY_PROBE = "document.readyState === 'complete' && !!document.querySelector('#saveDraftButton')"

INSERT_BUTTON = ("[...document.querySelectorAll('button')]"
                 ".find(x => (x.textContent || '').trim() === '插图片')")

DESCRIBE_EDITOR = r"""
(() => {
  const host = document.querySelector('.description-editor');
  if (!host) return { error: 'no .description-editor' };
  const tabs = [...host.querySelectorAll('.next-tabs-tab, [role=tab]')]
    .map(t => (t.textContent || '').trim().slice(0, 20));
  const panes = [...host.querySelectorAll('.next-tabs-tabpane')].map(p => ({
    cls: String(p.className).slice(0, 60),
    visible: p.offsetParent !== null,
    w: Math.round(p.getBoundingClientRect().width),
  }));
  const buttons = [...host.querySelectorAll('button, a.mceButton')].map(b => {
    const r = b.getBoundingClientRect();
    return {
      text: (b.textContent || b.getAttribute('title') || '').trim().slice(0, 24),
      cls: String(b.className || '').slice(0, 50),
      w: Math.round(r.width), h: Math.round(r.height),
      visible: r.width > 0 && r.height > 0,
    };
  }).filter(b => b.text);
  return { tabs, panes, buttons: buttons.slice(0, 24) };
})()
"""


def frame_rows(session) -> list[dict]:
    out: list[dict] = []

    def walk(node, depth=0):
        f = node['frame']
        out.append({'depth': depth, 'id': f['id'], 'url': f.get('url', '')})
        for child in node.get('childFrames') or []:
            walk(child, depth + 1)

    walk(session.frames()['frameTree'])
    return out


def visible_overlays(session) -> list[dict]:
    return session.evaluate(r"""
(() => {
  const out = [];
  const sels = ['div.ui-dialog', '.ant-modal', '[class*=dialog]', '[class*=Dialog]',
                '[class*=overlay]', '[class*=Overlay]', '[class*=popup]'];
  for (const el of document.querySelectorAll(sels.join(','))) {
    const r = el.getBoundingClientRect();
    if (r.width < 80 || r.height < 80) continue;
    const text = (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120);
    out.push({
      tag: el.tagName.toLowerCase(),
      cls: String(el.className || '').slice(0, 70),
      w: Math.round(r.width), h: Math.round(r.height),
      text: text,
      fileInputs: el.querySelectorAll('input[type=file]').length,
      iframes: [...el.querySelectorAll('iframe')].map(f => (f.src || '').slice(0, 110)),
    });
    if (out.length >= 12) break;
  }
  return out;
})()
""") or []


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print(f'已连接 {target["id"][:8]}')
    print()

    print('=== 详情编辑器区块 ===')
    print(json.dumps(session.evaluate(DESCRIBE_EDITOR), ensure_ascii=False, indent=2))
    print()

    # 后台标签页收不到（或会阻塞）Input 事件，点之前必须把它提到前台
    session.send('Page.bringToFront', timeout=10)
    time.sleep(1.0)

    before_frames = {row['id'] for row in frame_rows(session)}
    before_overlays = {(item['cls'], item['text'][:40]) for item in visible_overlays(session)}
    print(f'点击前：{len(before_frames)} 帧，{len(before_overlays)} 个可见弹层')

    box = cdp.element_center(session, INSERT_BUTTON)
    print(f'「插图片」按钮位置：({box["x"]:.0f}, {box["y"]:.0f}) text={box["text"]!r}')
    way = '真实鼠标'
    try:
        session.click(box['x'], box['y'])
    except cdp.CdpError as error:
        print(f'真实点击失败（{error}）→ 回退 JS click')
        session.evaluate(
            f"(() => {{ const b = {INSERT_BUTTON}; if (!b) return 'no'; b.click(); return 'ok'; }})()")
        way = 'JS click'
    time.sleep(4)
    print(f'点击方式：{way}')

    print()
    print('=== 点击后新增的帧 ===')
    for row in frame_rows(session):
        marker = 'NEW ' if row['id'] not in before_frames else '    '
        print(f'  {marker}[{row["depth"]}] {row["id"][:8]}  {row["url"][:120] or "(blank)"}')

    print()
    print('=== 点击后可见弹层 ===')
    for item in visible_overlays(session):
        fresh = '' if (item['cls'], item['text'][:40]) in before_overlays else ' (新出现)'
        print(f'  {item["w"]}x{item["h"]} <{item["tag"]}> {item["cls"]!r}{fresh}')
        if item['text']:
            print(f'      文本：{item["text"]}')
        if item['iframes']:
            for src in item['iframes']:
                print(f'      iframe：{src}')
        if item['fileInputs']:
            print(f'      file input：{item["fileInputs"]} 个')

    print()
    print('=== 点击后的浏览器标签页 ===')
    for tab in cdp.list_targets(PORT):
        if tab.get('type') != 'page':
            continue
        print(f'  - {tab.get("title", "")[:36]:38} | {tab.get("url", "")[:105]}')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
