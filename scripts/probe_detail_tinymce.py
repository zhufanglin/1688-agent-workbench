"""第二阶段侦察：TinyMCE 实例的可操作性（只读）。

第一阶段已经确认详情页是 TinyMCE（`window.tinymce.editors` 有 1 个实例），
但编辑区 iframe 尺寸是 0x0 —— 要么没展开，要么容器被隐藏。

要判断能不能程序化写入，需要知道：
  1. 实例是否 initialized、能不能 getContent/setContent
  2. 容器被谁藏着（祖先链哪一层是隐藏的）
  3. 编辑器配了哪些插件、有没有配 images_upload_url（能直接决定图片怎么进）
  4. 页面上是否已有详情内容（能读到就说明这条路是通的）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222
READY_PROBE = "document.readyState === 'complete' && !!document.querySelector('#saveDraftButton')"

PROBE = r"""
(() => {
  const out = {};
  const eds = (window.tinymce && window.tinymce.editors) || [];
  out.editorCount = eds.length;
  out.editors = eds.map(ed => {
    const info = { id: ed.id };
    try {
      info.initialized = !!ed.initialized;
      info.mode = ed.mode ? ed.mode.get() : null;
      info.textLength = ed.getContent({ format: 'text' }).length;
      info.htmlLength = ed.getContent().length;
      info.htmlHead = ed.getContent().slice(0, 300);
    } catch (e) {
      info.error = String((e && e.message) || e).slice(0, 150);
    }
    try {
      const container = ed.getContainer && ed.getContainer();
      if (container) {
        const r = container.getBoundingClientRect();
        info.container = {
          w: Math.round(r.width), h: Math.round(r.height), top: Math.round(r.top),
          display: getComputedStyle(container).display,
          offsetParentNull: container.offsetParent === null,
        };
      }
    } catch (e) { info.containerError = String(e).slice(0, 100); }
    try {
      if (ed.settings) {
        info.settings = {
          images_upload_url: ed.settings.images_upload_url || null,
          images_upload_handler: typeof ed.settings.images_upload_handler,
          relative_urls: ed.settings.relative_urls,
          plugins: String(ed.settings.plugins || '').slice(0, 260),
          toolbar: String(ed.settings.toolbar || '').slice(0, 260),
        };
      }
    } catch (e) { info.settingsError = String(e).slice(0, 100); }
    return info;
  });

  const ifr = document.getElementById('tinyMCE-0_ifr');
  if (ifr) {
    const chain = [];
    let node = ifr;
    for (let i = 0; i < 9 && node; i++) {
      const r = node.getBoundingClientRect();
      chain.push({
        tag: node.tagName.toLowerCase(),
        id: node.id || '',
        cls: String(node.className || '').slice(0, 64),
        w: Math.round(r.width), h: Math.round(r.height),
        offsetParentNull: node.offsetParent === null,
        display: getComputedStyle(node).display,
      });
      node = node.parentElement;
    }
    out.iframeAncestors = chain;
  }

  // 页面里所有工具栏按钮的 title/文本，找"图片"入口
  const buttons = [];
  for (const el of document.querySelectorAll('[aria-label],[title],button,a')) {
    const text = (el.getAttribute('aria-label') || '') + '|' +
                 (el.getAttribute('title') || '') + '|' +
                 (el.textContent || '').trim();
    if (/图片|上传|插入/.test(text) && text.length < 80) {
      const r = el.getBoundingClientRect();
      buttons.push({
        tag: el.tagName.toLowerCase(),
        cls: String(el.className || '').slice(0, 60),
        text: text.slice(0, 60),
        w: Math.round(r.width), h: Math.round(r.height),
      });
      if (buttons.length >= 20) break;
    }
  }
  out.uploadishButtons = buttons;
  return out;
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print(f'已连接 {target["id"][:8]}')
    result = session.evaluate(PROBE)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
