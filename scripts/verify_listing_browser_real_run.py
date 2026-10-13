"""Run the controlled browser worker against the real draft once, and print the receipt.

This is the integration proof for the workbench module: it uses the same service,
driver and ledger the HTTP API uses, only with the local Chrome debugging port
enabled. It never clicks anything that publishes.

Usage (from backend/):
    ./.venv/Scripts/python.exe ../scripts/verify_listing_browser_real_run.py --port 9222
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
# Settings reads backend/.env and a relative storage dir, so run from backend/.
os.chdir(BACKEND)

from app.config import Settings  # noqa: E402
from app.services.listing_browser import BrowserRunInput, ListingBrowserService  # noqa: E402

DRAFT_ID = "6aa66093e4b0b49e2e8873c4"
TITLE = "青绿色双马尾人偶摆件 单款展示 自动化测试-CDP回写-20260913-18"
MAPPING = {
    "color_spec": "青绿色",
    "height_spec": "25cm",
    "price": "22.00",
    "stock": 30,
    "length_cm": 20,
    "width_cm": 15,
    "height_cm": 25,
    "weight_g": 300,
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222, help="本机 Chrome 调试端口")
    parser.add_argument("--save-draft", action="store_true", help="执行后保存草稿（不会发布）")
    parser.add_argument("--timeout", type=float, default=300.0)
    args = parser.parse_args()

    settings = Settings(listing_browser_cdp_port=args.port)
    service = ListingBrowserService(settings)

    status = service.status()
    print("== status ==")
    print(json.dumps({key: status[key] for key in (
        "driver", "browser_available", "browser_message", "draft_id",
        "category_id", "material_verified")}, ensure_ascii=False, indent=1))
    if not status["browser_available"]:
        print("浏览器不可用，已停止。")
        return 2

    payload = BrowserRunInput(
        request_id=f"real-run-{int(time.time())}",
        draft_id=DRAFT_ID,
        title=TITLE,
        mapping=MAPPING,
        save_draft=args.save_draft,
        acknowledge_no_publish=args.save_draft,
    )
    receipt, created = service.create_run("pilot", payload)
    run_id = receipt["run_id"]
    print(f"run_id: {run_id} (created={created})")

    deadline = time.time() + args.timeout
    latest = receipt
    while time.time() < deadline:
        latest = service.get_run("pilot", run_id)
        if latest["status"] != "RUNNING":
            break
        time.sleep(2)

    print("== receipt ==")
    print(json.dumps({key: latest.get(key) for key in (
        "status", "driver", "browser_executed", "platform_saved", "published",
        "draft_id", "message", "evidence", "page_errors")}, ensure_ascii=False, indent=1))
    for step in latest["steps"]:
        print(f"  [{step['status']:8}] {step['label']}: {step['detail']}")
    readback = latest.get("readback") or {}
    print("readback:", json.dumps({key: readback.get(key) for key in (
        "title", "color_spec", "height_spec", "sku_inputs",
        "dimension_inputs", "main_image_count")}, ensure_ascii=False))
    return 0 if latest["status"] in ("PASSED", "PARTIAL") else 1


if __name__ == "__main__":
    raise SystemExit(main())
