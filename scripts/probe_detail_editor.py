"""侦察 1688 发布页的详情页编辑器（只读，不改页面）。

详情页是我们唯一还没打通的写入点：主图走的是 picman 弹层（已实现），
详情页走的是富文本编辑器，之前判断"不在范围内"直接跳过了。要把 14 屏长图
写进去，先得搞清楚它到底是什么、能不能注入图片。

这个脚本只观察：帧树、编辑器类型、上传入口、有没有可用的 file input。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222
PAGE_MATCH = 'publish.htm'
# 平台把 22.00 规范化成 22，类目编号也可能不在 URL 里，所以探针只看表单是否渲染完
READY_PROBE = "document.readyState === 'complete' && !!document.querySelector('#saveDraftButton')"


def walk_frames(node: dict, depth: int = 0) -> list[dict]:
    frame = node['frame']
    rows = [{'depth': depth, 'id': frame['id'],
             'url': frame.get('url', ''), 'name': frame.get('name', '')}]
    for child in node.get('childFrames') or []:
        rows.extend(walk_frames(child, depth + 1))
    return rows


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    target, session = cdp.pick_healthy_page(PORT, PAGE_MATCH, READY_PROBE)
    print(f'已连接 {target["id"][:8]}  {target.get("title", "")[:40]}')
    print(f'URL: {session.evaluate("location.href")}')
    print()

    print('=== 帧树 ===')
    rows = walk_frames(session.frames()['frameTree'])
    for row in rows:
        pad = '  ' * row['depth']
        label = row['url'] or '(about:blank)'
        print(f'{pad}[{row["depth"]}] {row["id"][:8]}  {label[:120]}')
    print(f'共 {len(rows)} 个帧')
    print()

    print('=== 详情相关元素（主文档）===')
    detail = session.evaluate("""
(() => {
  const hits = [];
  const re = /详情|描述|图文/;
  for (const el of document.querySelectorAll('[class],[id],textarea,iframe')) {
    const text = (el.id || '') + ' ' + (el.className || '');
    if (!re.test(text) && !re.test(el.textContent || '')) continue;
    if (re.test(el.textContent || '') && el.children.length > 3) continue;
    const rect = el.getBoundingClientRect();
    hits.push({
      tag: el.tagName.toLowerCase(),
      id: el.id || '',
      cls: String(el.className || '').slice(0, 70),
      w: Math.round(rect.width), h: Math.round(rect.height),
    });
    if (hits.length >= 25) break;
  }
  return hits;
})()
""")
    for item in detail or []:
        print(f'  <{item["tag"]}> id={item["id"][:40]!r} '
              f'class={item["cls"]!r} {item["w"]}x{item["h"]}')
    print()

    print('=== 主文档里的编辑器痕迹 ===')
    editors = session.evaluate("""
(() => {
  const out = {};
  out.tinymce = typeof window.tinymce !== 'undefined'
    ? (window.tinymce.editors || []).length : null;
  out.ue = typeof window.UE !== 'undefined' ? Object.keys(window.UE.instants || {}).length : null;
  out.iframes = [...document.querySelectorAll('iframe')].map(f => ({
    id: f.id || '', cls: String(f.className || '').slice(0, 50),
    src: (f.src || '').slice(0, 120),
    w: Math.round(f.getBoundingClientRect().width),
    h: Math.round(f.getBoundingClientRect().height),
  }));
  out.fileInputs = [...document.querySelectorAll('input[type=file]')].map(i => ({
    name: i.name || '', cls: String(i.className || '').slice(0, 50),
    accept: i.accept || '', multiple: i.multiple,
  }));
  return out;
})()
""")
    print(json.dumps(editors, ensure_ascii=False, indent=2))

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
