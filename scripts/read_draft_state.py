"""回读一个已存在的草稿：标题、主图数、类目、页面报错。

只读，不写、不保存、不发布。用来核对"新建草稿"这一步到底落库了什么。

用法：
    python scripts/read_draft_state.py <draft_id>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser.drivers import CdpBrowserDriver  # noqa: E402

PORT = 9222


def main() -> int:
    parser = argparse.ArgumentParser(description="回读草稿状态")
    parser.add_argument("draft_id")
    args = parser.parse_args()

    driver = CdpBrowserDriver(PORT, args.draft_id)
    try:
        driver.attach(args.draft_id)
        print("已接上草稿页。")
        facts = driver.facts()
        print("事实：", json.dumps({
            "url": str(facts.get("url"))[:110],
            "draft_id": facts.get("draft_id"),
            "category_id": facts.get("category_id"),
            "category_name": facts.get("category_name"),
            "ready": facts.get("ready"),
        }, ensure_ascii=False, indent=2))

        print()
        print("标题读回：", repr(driver.read_title()))
        print("主图槽已填：", driver.filled_main_slots())
        for index, url in enumerate(driver.main_image_urls()[:5]):
            print(f"  {index + 1}. ...{url[-46:]}")

        fields = driver.read_fields()
        print()
        print("页面读出的字段：", json.dumps({
            "title": fields.get("title"),
            "main_image_count": fields.get("main_image_count"),
            "dimension_inputs": fields.get("dimension_inputs"),
            "sku_inputs": fields.get("sku_inputs"),
            "errors": (fields.get("errors") or [])[:6],
        }, ensure_ascii=False, indent=2))

        print()
        detail = driver.detail_image_state()
        print("详情区：", json.dumps({
            "image_count": detail.get("image_count"),
            "editor_html_length": detail.get("editor_html_length"),
        }, ensure_ascii=False))

        try:
            shot = driver.screenshot(PROJECT_ROOT / "artifacts" /
                                     f"draft-{args.draft_id[:8]}-readback.png")
            print("截图：", "ok" if shot else "失败")
        except Exception as error:  # noqa: BLE001
            print("截图失败：", error)
    finally:
        driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
