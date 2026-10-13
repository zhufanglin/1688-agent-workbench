"""把 3C 数码彩盒那一套，从文件夹一路跑到 1688 草稿。

走的是**生产代码的完整链路**：文件夹解析 → 桥接成执行请求 → 人工确认单 →
审批 → 执行器（新建草稿 + 标题 + 主图 + 类目属性 + 保存）。

字段值由调用方给定（本脚本里就是下面那组常量），执行器一个都不猜。
**默认不发布**；要发布得另外显式开开关。

    python scripts/run_create_draft_3c.py            # 跑
    python scripts/run_create_draft_3c.py --dry-run  # 只出确认单，不申请不执行
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND))

FOLDER = PROJECT_ROOT.parent / "20260723包装类图片及基本订制参数"
CANDIDATE = "彩盒类图片/3C数码彩盒主图#12"

# ---------------------------------------------------------------- 这次要写进去的值
#
# 每条都标清楚"从哪来"，因为这决定了人复核时要重点看哪几项：
PLATFORM_CATEGORY = "包装 > 纸类包装容器 > 纸盒"   # 平台类目（已在真实发布页上核对过）
# 商品类型：用户 2026-09-15 决定走**现货**（买家"看中就直接下单付款"）。
# 纸盒属工业品类目，现货落的是 `industry/publish.htm`（不是消费品那张 popular）。
PRODUCT_TYPE = "现货"
MAIN_SET_INDEX = 0                                 # 6 套备选主图，取第 1 套

# 标题：只用**有出处**的话术拼。参数表给品类与起订量；「源头工厂／免费设计」是
# 他们自己主图上印的；1688 标题约 38 字就截断，所以控制在 31 字。
TITLE = "3C数码包装盒定制 彩盒印刷 源头工厂 免费设计 1000起订"

# 价格：参数表里定价一栏是空的，没有任何依据 —— 所以填**显式占位值**，
# 高到不可能被误下单。不是"猜一个像样的价"，那才是真正的危险。
# 做成两档是为了验证"阶梯能加行"这条路径；两个数都是占位，发布前必须换掉。
PRICE = "9999.00"
PRICE_TIERS = [
    {"quantity": 1000, "price": "9999.00"},   # 数量取自参数表的起订量
    {"quantity": 5000, "price": "8888.00"},   # 占位，只为验证多档
]
# 可售数量：现货那张消费品表单才有这一栏；纸盒这张是阶梯表，留着当兼容值。
STOCK = 1000
# 件重尺：**占位值**，需要按实物核对（它只影响运费估算，不影响能不能保存）。
DIMENSIONS = {"length_cm": 20, "width_cm": 15, "height_cm": 8, "weight_g": 120}
# 类目属性：只填**事实**。原产国=中国是事实；工艺/风格/克重这些参数表里全是空的，
# 而属性与搜索筛选挂钩，填一个错的值比不填更糟（买家按属性筛的时候搜不到你）。
ATTRIBUTES = {"原产国/地区": "中国"}

OWNER = "pilot"


def main() -> int:
    parser = argparse.ArgumentParser(description="3C 数码彩盒：文件夹 → 1688 草稿")
    parser.add_argument("--dry-run", action="store_true", help="只出确认单，不申请不执行")
    parser.add_argument("--cdp-port", type=int, default=9222)
    parser.add_argument("--request-id", default=None,
                        help="请求编号；默认每次生成一个唯一的（同一编号不能提交不同内容）")
    args = parser.parse_args()
    request_id = args.request_id or f"create-3c-{time.strftime('%m%d-%H%M%S')}"

    # 配置与数据库路径都是相对 backend/ 的（.env、./data/agent-pilot.db），
    # 所以先切进去 —— 这样跑的就是应用自己那份数据库，运行记录在界面上看得到。
    os.chdir(BACKEND)

    from app.config import Settings
    from app.main import create_app
    from app.services.folder_intake import build_plan
    from app.services.listing_browser.from_intake import build_draft_request
    from fastapi.testclient import TestClient

    print("=== 1. 解析文件夹 ===")
    plan = build_plan(FOLDER)
    print(f"  {len(plan.candidates)} 个候选，{len(plan.loose_groups)} 个未挂靠素材组")

    result = build_draft_request(
        plan, CANDIDATE,
        request_id=request_id,
        platform_category=PLATFORM_CATEGORY,
        create_draft=True,
        product_type=PRODUCT_TYPE,
        main_set_index=MAIN_SET_INDEX,
        title=TITLE,
        price=PRICE,
        price_tiers=PRICE_TIERS,
        stock=STOCK,
        dimensions=DIMENSIONS,
        category_attributes=ATTRIBUTES,
    )
    sheet = result["sheet"]
    payload = result["request"]

    print()
    print("=== 2. 确认单 ===")
    print(f"  候选：{sheet['candidate']['display_name']}")
    print(f"  将新建：{sheet['will_write']['product_type']} 草稿，类目 {PLATFORM_CATEGORY}")
    print(f"  标题：{TITLE}")
    print(f"  价格阶梯：{PRICE_TIERS}")
    print(f"  可售数量：{STOCK}")
    print(f"  件重尺：{DIMENSIONS}")
    print(f"  类目属性：{ATTRIBUTES}")
    print(f"  主图 {len(sheet['main_images'])} 张（第 {MAIN_SET_INDEX + 1} 套）")
    print(f"  详情图 {len(sheet['detail_images'])} 张")
    print(f"  发布：{sheet['will_write']['publish']}")
    print(f"  卡点 {len(result['blocked'])} 项：{result['blocked']}")
    print(f"  待给值 {len(result['asks'])} 项：{result['asks']}")

    (PROJECT_ROOT / "artifacts" / "create-3c-request.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.dry_run:
        print("\n--dry-run：没有申请、没有执行。")
        return 0

    if not payload:
        print("\n请求组不出来，停。")
        return 2

    settings = Settings(
        listing_browser_cdp_port=args.cdp_port,
        session_required=False,
    )
    print()
    print(f"=== 3. 申请执行（浏览器执行器：调试端口 {args.cdp_port}） ===")
    app = create_app(settings)

    # 刻意**不用** `with TestClient(app)`：那会触发应用 lifespan，而 lifespan 里的
    # 生图任务服务会去锁住 storage_dir 下的 service.lock —— 用户自己那个正在运行的
    # 工作台已经占着它了。执行器这条链路不依赖 lifespan 里的任何东西
    # （服务挂在 create_app 上，数据库和存储目录也都是同一份），所以直接调用即可。
    client = TestClient(app)
    try:
        requested = client.post("/api/listing-browser/requests", json=payload)
        print(f"  申请：{requested.status_code}")
        if requested.status_code != 201:
            print("  ", requested.text[:600])
            return 2
        card = requested.json()
        print(f"  确认单：{card['confirmation_id']}（版本 {card['confirmation_version']}）")
        print(f"  摘要：{card.get('summary')}")

        # 审批动作本来由人在审批中心点。本次是调用方（用户）明确授权"你自己看着填、
        # 直接跑"，所以这里替他点，但**留痕**：审批记录照走审批门，不是绕过它。
        approved = client.post(
            f"/api/confirmations/{card['confirmation_id']}/approve",
            json={"version": card["confirmation_version"],
                  "idempotency_key": f"{request_id}-approve"},
        )
        print(f"  审批：{approved.status_code} {approved.json().get('status')}")
        if approved.status_code != 200:
            return 2

        print()
        print("=== 4. 执行 ===")
        started = time.time()
        created = client.post("/api/listing-browser/runs",
                              json={**payload, "confirmation_id": card["confirmation_id"]})
        print(f"  受理：{created.status_code}")
        if created.status_code not in (200, 202):
            print("  ", created.text[:700])
            return 2
        run_id = created.json()["run_id"]
        print(f"  运行编号：{run_id}")

        receipt: dict = {}
        deadline = time.time() + 900
        while time.time() < deadline:
            receipt = client.get(f"/api/listing-browser/runs/{run_id}").json()
            if receipt["status"] != "RUNNING":
                break
            time.sleep(3)
        print(f"  用时 {time.time() - started:.0f}s")
        print()
        print("=== 5. 回执 ===")
        print(f"  状态：{receipt['status']}")
        print(f"  说明：{receipt['message']}")
        print(f"  草稿号：{receipt.get('draft_id')}")
        print(f"  新建的草稿号：{receipt.get('created_draft_id')}")
        print(f"  已保存到平台：{receipt.get('platform_saved')}")
        print(f"  已发布：{receipt.get('published')}（发布开关：{receipt.get('publish_requested')}）")
        print()
        for step in receipt["steps"]:
            print(f"  [{step['status']:<7}] {step['label']:<12} {step['detail'] or ''}")
        print()
        print("  证据截图：" + ("、".join(receipt.get("evidence") or []) or "（无）"))
        print()
        print("  人工清单：")
        for item in receipt.get("manual_checklist") or []:
            print(f"    - [{item['state']}] {item['label']}：{item['reason']}")

        out = PROJECT_ROOT / "artifacts" / "create-3c-receipt.json"
        out.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        print()
        print(f"  回执已写入 {out}")
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
