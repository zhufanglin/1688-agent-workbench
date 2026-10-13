"""验证详情页的图片上传通道（单张，最小风险）。

侦察已经确认详情页「插图片」弹的是主图同款 picman（sceneType=hexwork），
三个关键元素都在。但"元素在"不等于"能传上去"—— 这个脚本把一张真实图推进去，
看它能不能出现在弹层里。

刻意停在"上传成功"这一步：
  - 不点「插入图片」→ 详情内容不变
  - 不点「保存草稿」→ 商品草稿不变
  - 结束后关掉弹层
唯一副作用是这张图会进你的阿里图片空间（相册里可删）。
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
PICMAN = 'picman.1688.com'
READY_PROBE = "document.readyState === 'complete' && !!document.querySelector('#saveDraftButton')"
INSERT_BUTTON = ("[...document.querySelectorAll('button')]"
                 ".find(x => (x.textContent || '').trim() === '插图片')")
CLOSE_BUTTON = ("[...document.querySelectorAll('a,button,span,i')]"
                ".filter(e => (e.textContent || '').trim() === '关闭'"
                " && e.offsetParent !== null)[0]")

DEFAULT_IMAGE = (r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"
                 r"\彩盒类图片\高端礼盒主图\高端礼盒详情页\2021.11_01.jpg")

FRAME_STATE = r"""
(() => {
  const imgs = [...document.querySelectorAll('img')]
    .filter(i => i.offsetParent && /alicdn|cbu01/.test(i.src || ''));
  const tips = [...document.querySelectorAll('*')]
    .filter(e => e.offsetParent && e.children.length === 0
                 && /成功|失败|上传中|不能超过|格式|支持/.test(e.textContent || ''))
    .map(e => (e.textContent || '').trim().slice(0, 50));
  return {
    uploaderReady: !!document.querySelector('.uploader'),
    imageCount: imgs.length,
    latest: imgs.slice(-2).map(i => (i.src || '').slice(0, 100)),
    tips: [...new Set(tips)].slice(0, 6),
  };
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    image = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(DEFAULT_IMAGE)
    if not image.exists():
        print(f'图片不存在：{image}')
        return 2

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print(f'已连接 {target["id"][:8]}')
    print(f'待传图片：{image.name}  ({round(image.stat().st_size / 1024)} KB)')

    session.send('Page.bringToFront', timeout=10)
    time.sleep(1.0)

    # 1) 打开插图片弹层
    box = cdp.element_center(session, INSERT_BUTTON)
    session.click(box['x'], box['y'])
    time.sleep(4)

    frame = session.wait_for_frame(PICMAN, timeout=15)
    if not frame:
        print('弹层没开起来，中止')
        session.close()
        return 1
    print(f'picman 帧：{frame[:8]}')

    # 2) 等帧内上传器就绪（实测约 2 秒，只查一次会误报）
    context = None
    deadline = time.time() + 25
    before = {}
    while time.time() < deadline:
        context = session.isolated_context(frame, 'detail-upload-verify')
        before = session.evaluate(FRAME_STATE, context_id=context, timeout=15) or {}
        if before.get('uploaderReady'):
            break
        time.sleep(1.0)
    print(f'上传前：{json.dumps(before, ensure_ascii=False)}')
    if not before.get('uploaderReady'):
        print('上传器迟迟没就绪，中止并关闭弹层')
        try:
            close = cdp.element_center(session, CLOSE_BUTTON)
            session.click(close['x'], close['y'])
        except cdp.CdpError:
            pass
        session.close()
        return 1

    # 3) 推文件
    handle = cdp.element_handle(
        session, "document.querySelector('.uploader input[type=file]')", context_id=context)
    session.set_file_input(handle, [str(image)])
    print('文件已推入，等待上传…')

    # 4) 轮询看结果：判据是页面事实（相册图数变化），不是提示文案
    baseline = before.get('imageCount', 0)
    result = {}
    for step in range(12):
        time.sleep(2)
        result = session.evaluate(FRAME_STATE, context_id=context, timeout=15) or {}
        count = result.get('imageCount', 0)
        print(f'  [{(step + 1) * 2}s] 图片数={count} 提示={result.get("tips")}')
        if count > baseline:
            print('→ 相册图片数增加，上传生效')
            break

    print()
    print('=== 结果 ===')
    if result.get('imageCount', 0) > baseline:
        print(f'上传成功：{baseline} → {result["imageCount"]} 张')
        print(f'最新图片 URL：{result.get("latest")}')
    else:
        print('未观察到图片数变化 —— 需要人工在窗口里看一眼弹层状态')

    # 5) 还原：关弹层，不点「插入图片」，不点保存
    print()
    try:
        close = cdp.element_center(session, CLOSE_BUTTON)
        session.click(close['x'], close['y'])
        time.sleep(1.5)
        still = session.wait_for_frame(PICMAN, timeout=4)
        print('弹层已关闭（未插入、未保存）' if not still else '弹层可能还在，请手工确认')
    except cdp.CdpError as error:
        print(f'自动关闭失败（{error}），请手工点掉')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
