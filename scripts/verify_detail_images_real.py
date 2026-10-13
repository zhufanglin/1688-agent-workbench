"""真机验证：详情页图片上传接进执行器之后，走一遍真实链路。

验证的是**生产代码**（`CdpBrowserDriver.upload_detail_images`），不是另写一套：
  1. attach + reload（执行器每次写之前都会重载，这一步必须真的能过）
  2. 读详情区基线（TinyMCE 内容里的图数 + 装修编辑器渲染的图数）
  3. 调用驱动上传整批详情图
  4. 再读一次，看页面事实有没有真的变化

模式选择：
  * 详情区当前没有图 → 用默认的 keep（正好演练默认路径）
  * 详情区已经有图 → 用 append（keep 会跳过，那样什么都验证不到）
脚本会打出它选了哪个、为什么。

**不点保存草稿、不点发布。** 详情内容只存在于页面内存里，关掉重开就没了。
副作用：图片进阿里图片空间（相册里可删）。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser.drivers import CdpBrowserDriver  # noqa: E402
from app.services.listing_browser.paths import fixture_snapshot  # noqa: E402

PORT = 9222
DEFAULT_FOLDER = (r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"
                  r"\彩盒类图片\彩盒详情页（使用时需更换产品信息处对应主图）\images")


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(DEFAULT_FOLDER)
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    images = sorted(p for p in folder.iterdir() if p.suffix.lower() in ('.jpg', '.png'))[:limit]
    if not images:
        print(f'目录里没有图片：{folder}')
        return 2

    draft_id = fixture_snapshot().get('draft_id')
    print(f'草稿：{draft_id}')
    print(f'待传 {len(images)} 张：{[p.name for p in images]}')
    print()

    driver = CdpBrowserDriver(PORT, draft_id)
    available, message = driver.available()
    print(f'驱动可用性：{available} —— {message}')
    if not available:
        return 1

    try:
        driver.attach(draft_id)
        print(f'已连接草稿页（执行器自己开的页={driver.opened_tab}）')

        started = time.time()
        driver.reload()
        print(f'重载完成，用时 {time.time() - started:.1f}s')

        started = time.time()
        before = driver.wait_for_detail_settled()
        print(f'等详情内容加载完，用时 {time.time() - started:.1f}s')
        print()
        print('=== 基线 ===')
        print(f"  详情区屏数={before['image_count']}"
              f"（预览 {before.get('preview_screen_count')} /"
              f" TinyMCE 快照 {before.get('editor_image_count')}）")
        print(f"  TinyMCE 实例数={before.get('editor_count')}"
              f"  id={before.get('editor_id')}"
              f"  内容长度={before.get('editor_html_length')}"
              f"  找到详情容器={before.get('detail_host_found')}")

        mode = 'keep' if before['image_count'] == 0 else 'append'
        why = ('详情区当前没有图，走默认的 keep —— 正好演练默认路径'
               if mode == 'keep'
               else f"详情区已有 {before['image_count']} 张图，keep 会跳过，改用 append 才能验证插入")
        print()
        print(f'=== 上传（模式 {mode}）===')
        print(f'  理由：{why}')

        started = time.time()
        result = driver.upload_detail_images(images, mode=mode)
        print(f'  用时 {time.time() - started:.1f}s')
        print()
        print(f"  状态：{result.get('status')}")
        print(f"  说明：{result.get('detail')}")
        print(f"  请求 {len(images)} 张，实际插入 {result.get('uploaded')} 张，"
              f"分 {result.get('chunks')} 批")

        after = driver.wait_for_detail_settled()
        print()
        print('=== 结果核对 ===')
        print(f"  详情区屏数：{before['image_count']} → {after['image_count']}")
        print(f"  预览屏数：{before.get('preview_screen_count')} →"
              f" {after.get('preview_screen_count')}")
        print(f"  TinyMCE 快照：{before.get('editor_image_count')} →"
              f" {after.get('editor_image_count')}"
              f"（它不刷新是正常的，只能当旁证）")

        try:
            (PROJECT_ROOT / 'artifacts' / 'detail-images-real-run.png').write_bytes(
                driver._page().screenshot())
            print('  截图：artifacts/detail-images-real-run.png')
        except Exception as error:  # noqa: BLE001 - 截图只是旁证
            print(f'  截图失败：{error}')

        print()
        verdict = result.get('status') == 'passed' and after['image_count'] > before['image_count']
        print('=== 判定 ===')
        print('  通过：详情内容确实被改了，而且图数是页面实读的' if verdict
              else '  未通过：需要看上面的数字定位')
        print('  未保存草稿、未发布 —— 详情内容只存在于页面内存里')
        return 0 if verdict else 1
    finally:
        driver.close()


if __name__ == '__main__':
    raise SystemExit(main())
