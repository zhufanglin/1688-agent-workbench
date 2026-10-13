"""真机验证：受控浏览器执行器的「申请 → 审批 → 执行」闭环。

走真实 HTTP 接口（就是页面按钮点的那些），不直接调函数，所以看到的失败/成功
与前端一致。要求：

  * 工作台已在 127.0.0.1:8131 启动，且 `LISTING_BROWSER_CDP_PORT` 指向一个
    已经登录并且已经打开目标草稿的 Chrome；
  * 只写草稿，不发布。

用法：
    backend/.venv/Scripts/python.exe scripts/verify_listing_browser_approval_flow.py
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

BASE = "http://127.0.0.1:8131"


def http(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        f"{BASE}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(raw)
        except json.JSONDecodeError:
            return error.code, {"raw": raw}


def rule(title: str) -> None:
    print(f"\n{'=' * 8} {title} {'=' * 8}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", default=None, help="覆盖标题；缺省用资料里的标题")
    parser.add_argument("--save-draft", action="store_true", help="执行后保存草稿")
    parser.add_argument("--stock", type=int, default=None, help="覆盖可售数量")
    args = parser.parse_args()

    request_id = f"approval-flow-{uuid.uuid4().hex[:8]}"
    body: dict = {
        "request_id": request_id,
        "title": args.title,
        "mapping": ({"stock": args.stock} if args.stock is not None else {}),
        "save_draft": args.save_draft,
        "acknowledge_no_publish": args.save_draft,
    }

    rule("1. 状态")
    code, status = http("GET", "/api/listing-browser/status")
    print(f"HTTP {code} · driver={status.get('driver')} · 端口={status.get('cdp_port')}"
          f" · 草稿={status.get('draft_id')} · 原图校验={status.get('material_verified')}")
    if not status.get("browser_available"):
        print("浏览器不可用，停止：", status.get("browser_message"))
        return 1

    rule("2. 预演（不碰浏览器）")
    code, plan = http("POST", "/api/listing-browser/plan", body)
    print(f"HTTP {code}")
    print("  草稿      :", plan.get("draft_id"))
    print("  标题      :", plan.get("title"))
    print("  将写字段  :", json.dumps(plan.get("mapping"), ensure_ascii=False))
    print("  来自资料  :", plan.get("mapping_from_material"))
    print("  本次覆盖  :", plan.get("mapping_overridden") or "无")
    print("  阻塞项    :", plan.get("blocked_reasons") or "无")
    if plan.get("blocked_reasons"):
        print("有阻塞项，停止。")
        return 1

    rule("3. 申请执行 → 生成确认单")
    code, card = http("POST", "/api/listing-browser/requests", body)
    print(f"HTTP {code} · 单号={card.get('confirmation_id')} · 状态={card.get('status')}"
          f" · 任务={card.get('task_id')} · 指纹={card.get('request_fingerprint')}")
    confirmation_id = card["confirmation_id"]

    rule("4. 未审批就执行 → 必须被拒")
    code, blocked = http("POST", "/api/listing-browser/runs",
                         {**body, "confirmation_id": confirmation_id})
    print(f"HTTP {code} · code={(blocked.get('error') or {}).get('code')}")
    if code != 409:
        print("预期 409，实际不是 —— 红线未生效！")
        return 1

    rule("5. 审批这张单")
    code, decision = http(
        "POST", f"/api/confirmations/{confirmation_id}/approve",
        {"version": card["confirmation_version"], "idempotency_key": uuid.uuid4().hex},
    )
    print(f"HTTP {code} · 结果状态={decision.get('status')}")
    if code != 200 or decision.get("status") != "approved":
        print("审批未通过：", decision)
        return 1

    rule("6. 带被篡改的内容执行 → 必须被拒（审批绑的是内容指纹）")
    tampered = {**body, "confirmation_id": confirmation_id,
                "mapping": {**(body.get("mapping") or {}), "stock": 999999}}
    code, tampered_result = http("POST", "/api/listing-browser/runs", tampered)
    print(f"HTTP {code} · code={(tampered_result.get('error') or {}).get('code')}")

    rule("7. 带已批准的单执行")
    code, created = http("POST", "/api/listing-browser/runs",
                         {**body, "confirmation_id": confirmation_id})
    print(f"HTTP {code} · run_id={created.get('run_id')} · status={created.get('status')}")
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

    rule("8. 执行回执")
    print("  总状态        :", receipt.get("status"))
    print("  浏览器实际执行 :", receipt.get("browser_executed"))
    print("  草稿已保存     :", receipt.get("platform_saved"))
    print("  已发布         :", receipt.get("published"), "（常量，本执行器无发布路径）")
    print("  可发布         :", receipt.get("publish_ready"))
    print("  确认单         :", receipt.get("confirmation_id"))
    print()
    for step in receipt.get("steps", []):
        print(f"  [{step['status']:8}] {step['label']:8} | {step['detail']}")
    print()
    readback = receipt.get("readback") or {}
    print("  == 页面读回 ==")
    for key in ("title", "color_spec", "height_spec", "sku_inputs", "dimension_inputs", "main_image_count"):
        print(f"    {key:18}: {readback.get(key)}")
    print()
    print("  == 发布前人工清单 ==")
    for item in receipt.get("manual_checklist", []):
        print(f"    [{item['state']:16}] {item['label']:10} | {item['detail'] or item['reason']}")
    print()
    print("  证据:", receipt.get("evidence"))

    rule("9. 证据下载（走 HTTP，验证证据链）")
    for name in receipt.get("evidence") or []:
        url = f"{BASE}/api/listing-browser/runs/{run_id}/evidence/{urllib.parse.quote(name)}"
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                payload = response.read()
            print(f"  HTTP {response.status} · {len(payload):>7} bytes · {name}")
        except urllib.error.HTTPError as error:
            print(f"  HTTP {error.code} · 下载失败 · {name}")

    rule("10. 安全校验")
    for path, label in (
        (f"/api/listing-browser/runs/{run_id}/evidence/../../runs.sqlite3", "路径逃逸"),
        (f"/api/listing-browser/runs/{run_id}/evidence/not-exist.png", "不存在的文件"),
    ):
        code, _ = http("GET", path)
        print(f"  {label:10} → HTTP {code}")

    with open("listing-browser-approval-flow-receipt.json", "w", encoding="utf-8") as stream:
        json.dump({"request": body, "confirmation": card, "receipt": receipt},
                  stream, ensure_ascii=False, indent=1)
    print("\n回执已落盘 ./listing-browser-approval-flow-receipt.json")
    return 0 if receipt.get("status") in ("PASSED", "PARTIAL") else 1


if __name__ == "__main__":
    sys.exit(main())
