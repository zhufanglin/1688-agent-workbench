"""真机验证：用生产驱动新建一个草稿，并拿回平台分配的草稿编号。

**会在店铺里真的多出一条草稿** —— 这是这一步的目的。不发布；不需要的草稿
可以在草稿箱里删掉。人工正在用的标签页一律不碰（驱动只会自己开页）。

用法：
    python scripts/verify_create_draft_real.py
    python scripts/verify_create_draft_real.py --dry-run   # 只到"表单打开"为止，不填不存
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser.drivers import CdpBrowserDriver  # noqa: E402

CATEGORY = "包装 > 纸类包装容器 > 纸盒"
PRODUCT_TYPE = "加工定制"
TITLE = "3C数码盒定制 彩盒印刷 支持logo 源头工厂"
MAIN_IMAGE = (
    PROJECT_ROOT.parent
    / "20260723包装类图片及基本订制参数"
    / "彩盒类图片" / "3C数码彩盒主图" / "1" / "2021.11.22-3c数码盒定制01.jpg"
)

PORT = 9222


def main() -> int:
    parser = argparse.ArgumentParser(description="真机验证新建草稿")
    parser.add_argument("--dry-run", action="store_true",
                        help="只验证到「打开新建商品表单」为止，不填字段、不保存")
    parser.add_argument("--title", default=TITLE)
    parser.add_argument("--image", default=str(MAIN_IMAGE))
    args = parser.parse_args()

    driver = CdpBrowserDriver(PORT, "create")
    available, message = driver.available()
    print(f"浏览器：{message}")
    if not available:
        return 2

    try:
        print(f"打开「新建商品」页，商品类型 {PRODUCT_TYPE}，类目 {CATEGORY}")
        started = time.time()
        facts = driver.open_new_product(PRODUCT_TYPE, CATEGORY)
        print(f"  用时 {time.time() - started:.1f}s")
        print(f"  地址：{str(facts.get('url'))[:120]}")
        print(f"  页面类目：{facts.get('category_name')}")
        print(f"  草稿号：{facts.get('draft_id')}（此刻应为 None）")
        print(f"  保存按钮：{facts.get('has_save_draft')}　发布按钮：{facts.get('has_publish_button')}")
        print()

        if args.dry_run:
            print("dry-run：到此为止，没有填任何字段。")
            return 0

        print(f"填标题：{args.title}")
        print(f"  读回：{driver.write_title(args.title)}")

        image = Path(args.image)
        print(f"上传主图：{image.name}（{round(image.stat().st_size / 1024)} KB）")
        result = driver.upload_main_images([image], replace=False)
        print(f"  状态：{result.get('status')}　上传 {result.get('uploaded')} 张")
        print(f"  说明：{result.get('detail')}")
        print(f"  槽位已填：{driver.filled_main_slots()} 张")
        print()

        print("保存草稿…")
        saved = driver.save_draft()
        print(f"  状态：{saved.get('status')}")
        print(f"  说明：{saved.get('detail')}")
        print(f"  页面报错：{saved.get('page_has_error_field')}")

        draft_id = driver.current_draft_id()
        print(f"  新草稿编号：{draft_id}")
        print()
        time.sleep(2)
        after = driver.facts()
        print(f"  保存后地址：{str(after.get('url'))[:130]}")
        print(f"  保存后类目：{after.get('category_name')}")

        try:
            shot = driver.screenshot(
                PROJECT_ROOT / "artifacts" / "create-draft-result.png")
            print(f"  截图：{'artifacts/create-draft-result.png' if shot else '（失败）'}")
        except Exception as error:  # noqa: BLE001
            print(f"  截图失败：{error}")

        print()
        print("=== 判定 ===")
        print(f"  表单打开：是（类目 {facts.get('category_name')}）")
        print(f"  草稿编号：{draft_id or '没拿到'}")
        print("  未发布。这条草稿可以在 1688 草稿箱里删除。")
        return 0 if draft_id else 1
    finally:
        driver.close()


if __name__ == "__main__":
    raise SystemExit(main())
