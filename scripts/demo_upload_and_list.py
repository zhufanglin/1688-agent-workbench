"""端到端演示：上传真实照片 → 建资料任务 → 人工确认单 → 写入 1688 草稿。

这条链路就是页面上「上传商品照片，建一个资料任务」按钮走的那条：
    POST /api/files（multipart）      → 真实照片入库
    POST /api/listing-offline/tasks/from-uploads
                                     → 服务端组装 media[]（path/sha256/主图）并建任务
    POST /api/listing-browser/requests → 生成人工确认单
    POST /api/confirmations/{id}/approve
    POST /api/listing-browser/runs     → 真实浏览器写入

前置：工作台在 127.0.0.1:8131，且 LISTING_BROWSER_CDP_PORT 指向已登录并已打开目标草稿的 Chrome。

用法：
    backend/.venv/Scripts/python.exe scripts/demo_upload_and_list.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import urllib.parse

import httpx

BASE = "http://127.0.0.1:8131"
PROJECT = Path(__file__).resolve().parents[1]
PHOTO_DIR = PROJECT.parent
OUT = PROJECT / "artifacts" / "1688-single-item-test-20260913"

DRAFT_ID = "6aa66093e4b0b49e2e8873c4"


def http(method: str, path: str, body: dict | None = None, timeout: float = 90) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        f"{BASE}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(raw)
        except json.JSONDecodeError:
            return error.code, {"raw": raw}


def rule(title: str) -> None:
    print(f"\n{'=' * 6} {title} {'=' * 6}")


def square_photos(paths: list[Path], limit: int = 3) -> list[Path]:
    """1688 主图必须 1:1。非正方形的先本地裁切，避免上传后被前端校验拦下。"""
    from PIL import Image

    staged = Path.home() / ".workbuddy" / "tmp-upload"
    staged.mkdir(parents=True, exist_ok=True)
    results = []
    for index, source in enumerate(paths[:limit], start=1):
        with Image.open(source) as image:
            width, height = image.size
            if width == height:
                results.append(source)
                continue
            side = min(width, height)
            left, top = (width - side) // 2, (height - side) // 2
            square = image.crop((left, top, left + side, top + side))
            if square.width < 800:
                square = square.resize((800, 800), Image.LANCZOS)
            target = staged / f"upload-main-{index}.jpg"
            square.convert("RGB").save(target, "JPEG", quality=92)
            print(f"  裁成 1:1：{source.name} -> {target.name}")
            results.append(target)
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stock", type=int, default=45)
    parser.add_argument("--price", default="29.90")
    parser.add_argument("--title", default="上传照片建资料任务 演示商品")
    parser.add_argument("--photos", nargs="*", default=None)
    parser.add_argument("--save-draft", action="store_true")
    args = parser.parse_args()

    rule("0. 执行器状态")
    _, status = http("GET", "/api/listing-browser/status")
    print(f"driver={status.get('driver')} · 端口={status.get('cdp_port')} · {status.get('browser_message')}")
    if not status.get("browser_available"):
        print("浏览器不可用，停止。")
        return 1

    rule("1. 上传真实照片")
    candidates = [Path(p) for p in (args.photos or [])] or sorted(PHOTO_DIR.glob("微信图片_*.jpg"))
    if not candidates:
        print("没有可用照片。用 --photos 指定。")
        return 1
    photos = square_photos(candidates)
    file_ids = []
    with httpx.Client(base_url=BASE, timeout=60) as client:
        for photo in photos:
            with photo.open("rb") as stream:
                response = client.post(
                    "/api/files",
                    files={"file": (photo.name, stream, "image/jpeg")},
                )
            if response.status_code != 201:
                print(f"  上传失败 {photo.name}: HTTP {response.status_code} {response.text[:200]}")
                return 1
            payload = response.json()
            file_ids.append(payload["id"])
            print(f"  HTTP 201 · {photo.name} · {payload['size_bytes']} bytes · sha256 {payload['sha256'][:12]}…")
    print(f"  共 {len(file_ids)} 张已入库（本机后端已校验格式/签名/大小）")

    rule("2. 用上传的照片建资料任务")
    product = {
        "schema_version": "listing.local.v1",
        "platform": "1688",
        "test_data": True,
        "product_id": "TEST-FIGURE-001",
        "store_name": "待绑定：用户当前登录的1688店铺（名称和ID未核实）",
        "category": "候选：玩具/公仔玩偶（平台叶子类目及资质未核实）",
        "title": args.title,
        "description": "由本机上传的照片建立的测试资料；价格、库存不代表真实供货条件。",
        "attributes": {"款式": "单款"},
        "minimum_order": 1,
        "logistics": {
            "shipping_template": "按件计费模板（未核实收费地区）",
            "dispatch_from": "待核实实际发货地",
            "lead_time": "48小时发货",
        },
        "skus": [{
            "id": "FIGURE-ONE", "specs": {"款式": "单款"},
            "price": args.price, "stock": args.stock,
        }],
    }
    platform_binding = {
        "draft_id": DRAFT_ID,
        "category_id": "122962005",
        "category_name": "玩具公仔、玩偶、娃娃玩偶",
        "field_map": {
            "color_spec": "青绿色", "height_spec": "25cm",
            "length_cm": 20, "width_cm": 15, "height_cm": 25, "weight_g": 300,
        },
    }
    code, task = http("POST", "/api/listing-offline/tasks/from-uploads", {
        "file_ids": file_ids, "main_index": 1,
        "product": product, "platform_binding": platform_binding,
    })
    print(f"HTTP {code} · task_id={task.get('task_id')}")
    if code not in (200, 201):
        print(json.dumps(task, ensure_ascii=False)[:500])
        return 1
    print(f"  校验      : {task['validation']['status']} · {task['status']}")
    print(f"  服务端组装 : media = " + ", ".join(
        f"{m['id']}({m['role']}) → {m['path']}" for m in task["product"]["media"]))
    print(f"  草稿绑定   : {task['platform_binding']['draft_id']} · {task['platform_binding']['category_name']}")
    print(f"  携带发布授权: {task['platform_binding']['carries_publish_authority']}")
    print(f"  离线预览   : {task['preview_url']}")
    if task["validation"]["status"] != "VALID":
        print("  资料未通过校验：", task["validation"]["issues"])
        return 1
    task_id = task["task_id"]

    rule("3. 执行器预演（只给 task_id）")
    code, plan = http("POST", "/api/listing-browser/plan",
                      {"request_id": f"up-plan-{uuid.uuid4().hex[:6]}", "task_id": task_id})
    print(f"HTTP {code} · 草稿 {plan['draft_id']} · 类目 {plan['category_name']}")
    print("  标题    :", plan["title"])
    print("  将写字段:", json.dumps(plan["mapping"], ensure_ascii=False))
    print("  主图    :", "已校验" if plan["material_verified"] else "未通过哈希校验")
    print("  阻塞项  :", plan["blocked_reasons"] or "无")
    if plan["blocked_reasons"]:
        return 1

    request_id = f"up-run-{uuid.uuid4().hex[:6]}"
    body = {
        "request_id": request_id, "task_id": task_id,
        "mapping": {"stock": args.stock} if args.stock is not None else {},
        "save_draft": args.save_draft,
        "acknowledge_no_publish": args.save_draft,
    }

    rule("4. 申请 → 未审批执行被拒 → 审批")
    code, card = http("POST", "/api/listing-browser/requests", body)
    print(f"申请执行 HTTP {code} · 单号={card.get('confirmation_id')} · 指纹={card.get('request_fingerprint')}")
    confirmation_id = card["confirmation_id"]
    code, blocked = http("POST", "/api/listing-browser/runs",
                         {**body, "confirmation_id": confirmation_id})
    print(f"未审批执行 HTTP {code} · code={(blocked.get('error') or {}).get('code')}")
    code, decision = http("POST", f"/api/confirmations/{confirmation_id}/approve",
                          {"version": card["confirmation_version"], "idempotency_key": uuid.uuid4().hex})
    print(f"审批 HTTP {code} · 状态={decision.get('status')}")

    rule("5. 带单执行（真实浏览器写入）")
    code, created = http("POST", "/api/listing-browser/runs",
                         {**body, "confirmation_id": confirmation_id})
    print(f"HTTP {code} · run_id={created.get('run_id')}")
    run_id = created["run_id"]
    print("  轮询中…", end="", flush=True)
    receipt = created
    deadline = time.time() + 300
    while time.time() < deadline:
        _, receipt = http("GET", f"/api/listing-browser/runs/{run_id}")
        if receipt.get("status") != "RUNNING":
            break
        print(".", end="", flush=True)
        time.sleep(3)
    print()

    rule("6. 执行回执")
    print("  总状态    :", receipt.get("status"))
    print("  浏览器执行:", receipt.get("browser_executed"))
    print("  草稿已保存:", receipt.get("platform_saved"))
    print("  已发布    :", receipt.get("published"), "（常量，无发布路径）")
    print("  确认单    :", receipt.get("confirmation_id"))
    print()
    for step in receipt.get("steps", []):
        print(f"  [{step['status']:8}] {step['label']:8} | {step['detail']}")
    readback = receipt.get("readback") or {}
    print()
    print("  == 页面读回 ==  主图", readback.get("main_image_count"), "张")
    for key in ("title", "color_spec", "height_spec", "sku_inputs", "dimension_inputs"):
        print(f"    {key:18}: {readback.get(key)}")
    print()
    print("  == 发布前人工清单 ==")
    for item in receipt.get("manual_checklist", []):
        print(f"    [{item['state']:16}] {item['label']:10} | {item['detail'] or item['reason']}")

    rule("7. 证据")
    evidence_dir = OUT / "real-browser-evidence" / "browser-worker"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    for name in receipt.get("evidence") or []:
        url = f"{BASE}/api/listing-browser/runs/{run_id}/evidence/{urllib.parse.quote(name)}"
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                blob = response.read()
            (evidence_dir / name).write_bytes(blob)
            print(f"  HTTP {response.status} · {len(blob):>7} bytes · {name}")
        except urllib.error.HTTPError as error:
            print(f"  HTTP {error.code} · 下载失败 · {name}")

    (OUT / "upload-task-receipt.json").write_text(json.dumps(
        {"uploaded_file_ids": file_ids, "offline_task": task, "request": body,
         "confirmation": card, "receipt": receipt}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print("\n回执已落盘", OUT / "upload-task-receipt.json")
    return 0 if receipt.get("status") in ("PASSED", "PARTIAL") else 1


if __name__ == "__main__":
    sys.exit(main())
