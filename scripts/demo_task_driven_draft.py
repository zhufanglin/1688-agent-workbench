"""端到端演示：资料任务 → 人工确认单 → 真实浏览器写入 1688 草稿。

全流程走真实 HTTP 接口（就是页面按钮调的那些），因此看到的成功/失败与前端一致。

前置：
  * 工作台已在 127.0.0.1:8131 启动，且 LISTING_BROWSER_CDP_PORT 指向一个已登录、
    已打开目标草稿的 Chrome；
  * 只写草稿，不发布。

用法：
    backend/.venv/Scripts/python.exe scripts/demo_task_driven_draft.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE = "http://127.0.0.1:8131"
OUT = Path(__file__).resolve().parents[1] / "artifacts" / "1688-single-item-test-20260913"


def http(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        f"{BASE}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(raw)
        except json.JSONDecodeError:
            return error.code, {"raw": raw}


def rule(title: str) -> None:
    print(f"\n{'=' * 6} {title} {'=' * 6}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", default=None, help="覆盖标题；缺省用任务资料的标题")
    parser.add_argument("--stock", type=int, default=None, help="覆盖可售数量")
    parser.add_argument("--save-draft", action="store_true", help="执行后保存草稿")
    parser.add_argument(
        "--replace-main-image", action="store_true",
        help="草稿已有首张主图时先删除再上传（默认不覆盖）",
    )
    args = parser.parse_args()

    rule("0. 执行器状态")
    code, status = http("GET", "/api/listing-browser/status")
    print(f"driver={status.get('driver')} · 端口={status.get('cdp_port')} · {status.get('browser_message')}")
    if not status.get("browser_available"):
        print("浏览器不可用，停止。")
        return 1

    rule("1. 资料任务：用已验证测试包物化成真实离线任务")
    code, task = http("POST", "/api/listing-offline/tasks/from-verified-package")
    print(f"HTTP {code} · task_id={task['task_id']}")
    print(f"  校验      : {task['validation']['status']} · {task['status']}")
    print(f"  题目      : {task['product']['title']}")
    binding = task["platform_binding"]
    print(f"  平台绑定  : {binding['draft_id']} · {binding['category_name']}")
    print(f"  已确认字段: {'、'.join(binding['field_map_keys'])}")
    print(f"  携带发布授权: {binding['carries_publish_authority']}（必须为 False）")
    if task["validation"]["status"] != "VALID":
        print("  资料未通过校验：", task["validation"]["issues"])
        return 1
    task_id = task["task_id"]

    rule("2. 执行器用 task_id 预演（不打开浏览器，也不给草稿号）")
    code, plan = http("POST", "/api/listing-browser/plan",
                      {"request_id": f"demo-plan-{uuid.uuid4().hex[:6]}", "task_id": task_id,
                       "main_image_mode": "replace" if args.replace_main_image else "keep"})
    print(f"HTTP {code}")
    print("  草稿      :", plan["draft_id"], "（来自任务资料，非手工填写）")
    print("  类目      :", plan["category_name"])
    print("  标题      :", plan["title"])
    print("  将写字段  :", json.dumps(plan["mapping"], ensure_ascii=False))
    print("  来自资料  :", plan["mapping_from_material"])
    print("  主图      :", "已校验" if plan["material_verified"] else "未通过哈希校验")
    print("  主图模式  :", "replace（会先删草稿首图）" if plan.get("replaces_main_image") else "keep（不覆盖草稿已有首图）")
    print("  阻塞项    :", plan["blocked_reasons"] or "无")
    if plan["blocked_reasons"]:
        return 1

    request_id = f"demo-run-{uuid.uuid4().hex[:6]}"
    body = {
        "request_id": request_id,
        "task_id": task_id,
        "title": args.title,
        "mapping": ({"stock": args.stock} if args.stock is not None else {}),
        "save_draft": args.save_draft,
        "main_image_mode": "replace" if args.replace_main_image else "keep",
        "acknowledge_no_publish": args.save_draft,
    }

    rule("3. 申请执行 → 生成人工确认单")
    code, card = http("POST", "/api/listing-browser/requests", body)
    print(f"HTTP {code} · 单号={card.get('confirmation_id')}")
    print(f"  风险等级  : HIGH · 动作={card.get('plan') and 'write_platform_draft'}")
    print(f"  过期时间  : {card.get('expires_at')}")
    print(f"  内容指纹  : {card.get('request_fingerprint')}")
    confirmation_id = card["confirmation_id"]

    rule("4. 未审批就执行 → 必须被拒")
    code, blocked = http("POST", "/api/listing-browser/runs",
                         {**body, "confirmation_id": confirmation_id})
    print(f"HTTP {code} · code={(blocked.get('error') or {}).get('code')}")
    if code != 409:
        print("预期 409，红线未生效！")
        return 1

    rule("5. 审批这张单")
    code, decision = http(
        "POST", f"/api/confirmations/{confirmation_id}/approve",
        {"version": card["confirmation_version"], "idempotency_key": uuid.uuid4().hex})
    print(f"HTTP {code} · 状态={decision.get('status')}")
    if code != 200 or decision.get("status") != "approved":
        return 1

    rule("6. 带单执行（真实浏览器写入）")
    code, created = http("POST", "/api/listing-browser/runs",
                         {**body, "confirmation_id": confirmation_id})
    print(f"HTTP {code} · run_id={created.get('run_id')} · {created.get('status')}")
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

    rule("7. 执行回执")
    print("  总状态      :", receipt.get("status"))
    print("  浏览器执行  :", receipt.get("browser_executed"))
    print("  草稿已保存  :", receipt.get("platform_saved"))
    print("  已发布      :", receipt.get("published"), "（常量，无发布路径）")
    print("  可发布      :", receipt.get("publish_ready"))
    print("  确认单号    :", receipt.get("confirmation_id"))
    print("  资料任务    :", receipt.get("task_id"))
    print()
    for step in receipt.get("steps", []):
        print(f"  [{step['status']:8}] {step['label']:8} | {step['detail']}")
    readback = receipt.get("readback") or {}
    print()
    print("  == 页面读回 ==")
    for key in ("title", "color_spec", "height_spec", "sku_inputs", "dimension_inputs", "main_image_count"):
        print(f"    {key:18}: {readback.get(key)}")
    print("  页面类目       :", json.dumps(receipt.get("page_category"), ensure_ascii=False))
    print()
    print("  == 发布前人工清单 ==")
    for item in receipt.get("manual_checklist", []):
        print(f"    [{item['state']:16}] {item['label']:10} | {item['detail'] or item['reason']}")

    rule("8. 任务投影是否反映这次执行")
    code, refreshed = http("GET", f"/api/listing-offline/tasks/{task_id}")
    print(f"  browser_executed={refreshed['browser_executed']}"
          f" · platform_saved={refreshed['platform_saved']}"
          f" · run_count={refreshed['browser']['run_count']}")
    print("  latest:", (refreshed["browser"]["latest"] or {}).get("status"))

    rule("9. 证据下载（走 HTTP）")
    evidence_dir = OUT / "real-browser-evidence" / "browser-worker"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    for name in receipt.get("evidence") or []:
        url = f"{BASE}/api/listing-browser/runs/{run_id}/evidence/{urllib.parse.quote(name)}"
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                payload = response.read()
            (evidence_dir / name).write_bytes(payload)
            print(f"  HTTP {response.status} · {len(payload):>7} bytes · {name}")
        except urllib.error.HTTPError as error:
            print(f"  HTTP {error.code} · 下载失败 · {name}")

    receipt_path = OUT / "task-driven-draft-receipt.json"
    receipt_path.write_text(
        json.dumps(
            {"offline_task": task, "request": body, "confirmation": card, "receipt": receipt},
            ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print("\n回执已落盘", receipt_path)
    return 0 if receipt.get("status") in ("PASSED", "PARTIAL") else 1


if __name__ == "__main__":
    sys.exit(main())
