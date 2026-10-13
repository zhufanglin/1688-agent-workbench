"""真机验证：主图一组多张（走生产代码 CdpBrowserDriver.upload_main_images）。

这个草稿已经有 3 张主图，而 keep 模式的语义是"已经有任何一张主图就一个字都不动"，
所以这次故意走 **replace**：先删掉现有的 3 张，再上传新的一组 3 张。
这样能一次验到两件新代码：
  * `remove_all_main_images()` 连续删多张
  * `upload_main_images()` 一次推多张、按顺序填进空槽

**不保存草稿、不发布** —— 页面上的改动只存在于内存里，关掉标签页就回到原样。
副作用：这 3 张新图会进阿里图片空间（相册里可删）。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser.drivers import CdpBrowserDriver  # noqa: E402
from app.services.listing_browser.paths import fixture_snapshot  # noqa: E402

PORT = 9222
SET_DIR = (r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"
           r"\彩盒类图片\3C数码彩盒主图\1")


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    images = sorted(Path(SET_DIR).glob('*.jpg'))[:3]
    if not images:
        print(f'目录里没有图片：{SET_DIR}')
        return 2
    print(f'将上传 {len(images)} 张：{[p.name for p in images]}')

    draft_id = fixture_snapshot().get('draft_id')
    driver = CdpBrowserDriver(PORT, draft_id)
    available, message = driver.available()
    print(f'驱动：{message}')
    if not available:
        return 1

    try:
        driver.attach(draft_id)
        driver.reload()

        before_urls = driver.main_image_urls()
        before_count = driver.filled_main_slots()
        print()
        print('=== 基线 ===')
        print(f'  主图槽已填：{before_count} 张')
        for index, url in enumerate(before_urls):
            print(f'    {index + 1}. ...{url[-46:]}')

        # 空槽就填（演练默认的 keep 路径）；已有图才走 replace。
        mode = 'keep' if before_count == 0 else 'replace'
        reason = ('主图槽是空的，走默认的 keep —— 正好演练默认路径'
                  if mode == 'keep'
                  else f'已有 {before_count} 张主图，keep 会跳过，改用 replace 才能验证上传')
        print()
        print(f'=== 上传（模式 {mode}）===')
        print(f'  理由：{reason}')

        started = time.time()
        result = driver.upload_main_images(images, replace=(mode == 'replace'))
        print(f'  用时 {time.time() - started:.1f}s')
        print(f"  状态：{result.get('status')}")
        print(f"  说明：{result.get('detail')}")
        print(f"  删掉：{len(result.get('removed_urls') or [])} 张")
        print(f"  上传：{result.get('uploaded')} 张")

        after_urls = driver.main_image_urls()
        after_count = driver.filled_main_slots()
        print()
        print('=== 结果核对 ===')
        print(f'  主图槽已填：{before_count} → {after_count}')
        for index, url in enumerate(after_urls):
            mark = ' ← 新的' if url not in before_urls else ' （还是旧图）'
            print(f'    {index + 1}. ...{url[-46:]}{mark}')

        if after_count:
            print()
            print('=== 顺带验一下删除（删掉第一张，看读数是否真的减少）===')
            removed = driver.remove_main_image()
            final_count = driver.filled_main_slots()
            print(f'  删掉一张：{str(removed)[-40:]}')
            print(f'  主图数：{after_count} → {final_count}')
            if final_count != after_count - 1:
                print('  → 删除没有按预期生效')
                return 1

        try:
            (PROJECT_ROOT / 'artifacts' / 'main-images-real-run.png').write_bytes(
                driver._page().screenshot())   # noqa: SLF001 - 诊断用
            print('  截图：artifacts/main-images-real-run.png')
        except Exception as error:  # noqa: BLE001
            print(f'  截图失败：{error}')

        fresh = [url for url in after_urls if url not in before_urls]
        print()
        print('=== 判定 ===')
        print(f'  新图进槽：{len(fresh)} 张（预期 {len(images)} 张）')
        print(f'  旧图清空：{"是" if not set(after_urls) & set(before_urls) else "否"}')
        print('  未保存草稿、未发布 —— 改动只在页面内存里，关掉标签页即还原')
        return 0 if len(fresh) >= len(images) else 1
    finally:
        driver.close()


if __name__ == '__main__':
    raise SystemExit(main())
