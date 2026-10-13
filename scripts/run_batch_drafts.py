"""批量把素材候选跑成 1688 草稿：**换素材、换类目、标题交给 AI 或手给**。

和 `run_create_draft_3c.py` 走的是同一条生产链路
（文件夹解析 → 桥接成执行请求 → 人工确认单 → 审批 → 执行器 → 回执），
区别只在于：这条是按 **规格文件（JSON）** 跑一串，而不是把值写死在代码里。

    python scripts/run_batch_drafts.py --spec scripts/batch-specs/20260915.json --dry-run
    python scripts/run_batch_drafts.py --spec ... --only 3c-ai-title
    python scripts/run_batch_drafts.py --spec ...            # 全跑

规格文件里每一项：

    {
      "name": "给人和文件用的短名（也是输出文件名）",
      "candidate": "候选 key（folder_intake 的 key，不是显示名）",
      "platform_category": "平台类目路径，必须与平台上的一致",
      "product_type": "现货",
      "main_set_index": 0,
      "title_mode": "ai" | "manual",
      "title": "manual 时用这个；ai 时忽略",
      "title_pick": 0,              // ai 出多条时取第几条（默认 0，越界自动夹紧）
      "compare_with": "手工标题（只在报告里并列显示，不写进平台）",
      "price": "9999.00",
      "price_tiers": [{"quantity": 1000, "price": "9999.00"}],
      "stock": 1000,
      "dimensions": {"length_cm":20,...} | null,   // null = 留空，记进"待给值"
      "category_attributes": {"原产国/地区": "中国"},
      "main_images_expect": 5       // 只用于报告里核对，不参与写入
    }

**刻意不做的事**：
  * 不发布（`publish` 恒为 False，规格文件里也没有这个键 —— 不给"手滑"留入口）；
  * 单价一律填**显式占位值**。规格文件里给什么就填什么，
    但报告里会把它标出来，别让它悄悄变成"看起来像真的"；
  * 标题**只由 AI 给候选、由人（或本规格）点选**，AI 不自动填。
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
ARTIFACTS = PROJECT_ROOT / "artifacts" / "batch"


def _ai_title(settings, candidate, root: str, index: int, facts: dict, pick: int) -> dict:
    """让 AI 看图给候选标题。**只返回候选**，选哪条由调用方决定。"""
    from app.services.listing_title_assist import TitleAssist

    group = candidate.main_sets[index]
    paths = [Path(root) / image.relative_path for image in group.images][:3]
    assist = TitleAssist(settings)
    ok, reason = assist.available()
    if not ok:
        raise SystemExit(f"AI 标题不可用：{reason}")
    result = assist.from_images(image_paths=paths, facts=facts)
    candidates = result.get("candidates") or []
    if not candidates:
        raise SystemExit("AI 没给出任何候选标题")
    # 超长的会被平台截断，优先挑没超的；全超了就取第一条并留痕。
    usable = [c for c in candidates if not c.get("over_limit")]
    chosen = (usable or candidates)[0]
    if not usable:
        chosen = candidates[0]
    idx = min(pick, len(candidates) - 1) if pick < len(candidates) else 0
    chosen = candidates[idx]
    result["chosen"] = chosen
    result["_images_used"] = [p.name for p in paths]
    return result


def _clean_stray_tabs(port: int) -> list[str]:
    """关掉上一轮遗留的**空白新建商品页**（`publish.htm` 但没有 `draftId`）。

    不关不行：`attach()` 靠"哪个页先过就绪探针"挑标签页，留着一个同构的空页
    就有挑错的机会（项目笔记里明确记过这个歧义，实测栽过一次）。
    **只关这一种页** —— 有 draftId 的、以及别的页面一律不动。
    """
    import urllib.request

    from app.services.listing_browser import cdp

    closed: list[str] = []
    for page in cdp.list_targets(port):
        if page.get("type") != "page":
            continue
        url = page.get("url") or ""
        if "publish.htm" in url and "draftId" not in url:
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/json/close/{page['id']}", timeout=8).read()
                closed.append(url[:90])
            except Exception:
                pass
    return closed


def _images_in_folder(plan, folder: str) -> list[str]:
    """按素材组自己的顺序取某个文件夹下的图（**不自己排序**）。

    为什么强调这点：顺序要跟 `folder_intake` 的扫描结果**完全一致**，
    自己再 `sorted()` 一遍就有了第二个"顺序的定义"，两边迟早会不一致。
    所以这里只做查找，顺序原样搬。
    """
    wanted = (folder or "").strip().strip("/")
    if not wanted:
        return []
    groups = []
    for candidate in plan.candidates:
        groups.extend(candidate.main_sets or [])
        groups.extend(getattr(candidate, "detail_groups", None) or [])
    groups.extend(plan.loose_groups)
    for group in groups:
        if (getattr(group, "folder", "") or "").strip("/") == wanted:
            return [str(Path(plan.root) / image.relative_path) for image in group.images]
    return []


def _execute(client, payload: dict, request_id: str, port: int) -> dict:
    """申请 → 审批 → 执行 → 等回执。审批这一步是**替人点**，但审批门照走、留痕。"""
    requested = client.post("/api/listing-browser/requests", json=payload)
    if requested.status_code != 201:
        return {"_abort": f"申请失败 {requested.status_code}: {requested.text[:400]}"}
    card = requested.json()
    print(f"  确认单：{card['confirmation_id']}（版本 {card['confirmation_version']}）")
    print(f"  摘要：{card.get('summary')}")

    approved = client.post(
        f"/api/confirmations/{card['confirmation_id']}/approve",
        json={"version": card["confirmation_version"],
              "idempotency_key": f"{request_id}-approve"},
    )
    print(f"  审批：{approved.status_code} {approved.json().get('status')}")
    if approved.status_code != 200:
        return {"_abort": f"审批失败：{approved.text[:300]}"}

    created = client.post("/api/listing-browser/runs",
                          json={**payload, "confirmation_id": card["confirmation_id"]})
    print(f"  受理：{created.status_code}")
    if created.status_code not in (200, 202):
        return {"_abort": f"执行受理失败：{created.text[:400]}"}
    run_id = created.json()["run_id"]
    print(f"  运行编号：{run_id}")

    receipt: dict = {}
    deadline = time.time() + 900
    while time.time() < deadline:
        receipt = client.get(f"/api/listing-browser/runs/{run_id}").json()
        if receipt["status"] != "RUNNING":
            break
        time.sleep(3)
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description="批量：素材 × 类目 → 1688 草稿")
    parser.add_argument("--spec", required=True, help="规格文件（JSON）")
    parser.add_argument("--only", action="append", default=None,
                        help="只跑某一项（按 name；可重复）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只出确认单（含 AI 候选标题），不申请不执行")
    parser.add_argument("--skip-ai", action="store_true",
                        help="跳过 AI 标题（dry-run 时想省 token 就用它）")
    parser.add_argument("--pause", type=int, default=45,
                        help="两项之间停多少秒（默认 45；连着跑容易招风控）")
    parser.add_argument("--cdp-port", type=int, default=9222)
    args = parser.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    items = spec["items"]
    if args.only:
        wanted = set(args.only)
        items = [i for i in items if i["name"] in wanted]
        if not items:
            raise SystemExit(f"没有匹配的项；可用的 name：{', '.join(i['name'] for i in spec['items'])}")

    os.chdir(BACKEND)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)

    from app.config import Settings
    from app.main import create_app
    from app.services.folder_intake import build_plan
    from app.services.listing_browser.from_intake import build_draft_request
    from fastapi.testclient import TestClient

    settings = Settings(listing_browser_cdp_port=args.cdp_port, session_required=False)

    print("=== 解析文件夹（一次，全部项共用）===")
    plan = build_plan(FOLDER)
    print(f"  {len(plan.candidates)} 个候选")

    app = create_app(settings)
    client = TestClient(app)          # 不触发 lifespan：那会去锁 storage_dir 的 service.lock
    summary: list[dict] = []
    try:
        for seq, item in enumerate(items, 1):
            name = item["name"]
            print()
            print("=" * 68)
            print(f"### [{seq}/{len(items)}] {name}  —— {item.get('note') or ''}")
            print("=" * 68)

            if not args.dry_run:
                closed = _clean_stray_tabs(args.cdp_port)
                if closed:
                    print(f"  先关掉上一轮遗留的空白页 {len(closed)} 个：")
                    for url in closed:
                        print(f"    - {url}")

            request_id = f"batch-{name}-{time.strftime('%m%d-%H%M%S')}"
            candidate = next(c for c in plan.candidates if c.key == item["candidate"])
            index = int(item.get("main_set_index") or 0)

            # ---- 标题：AI 或手给。**必须在建请求之前定下来**，
            #      因为内容指纹把标题绑进去了，事后改等于换了另一份确认单。
            title = item.get("title")
            ai_result = None
            if item.get("title_mode") == "ai" and not args.skip_ai:
                facts = {
                    "品类": candidate.display_name,
                    "平台类目": item.get("platform_category"),
                    "起订量": getattr(candidate, "minimum_order", None),
                }
                print(f"  让 AI 识图出标题（看第 {index + 1} 套主图的前 3 张）…")
                ai_result = _ai_title(settings, candidate, plan.root, index,
                                      facts, int(item.get("title_pick") or 0))
                print(f"  AI 给的候选（{len(ai_result.get('candidates') or [])} 条）：")
                for n, c in enumerate(ai_result.get("candidates") or []):
                    mark = " ←选它" if n == int(item.get("title_pick") or 0) else ""
                    print(f"    [{n}] ({c.get('chars')}字{' 超长' if c.get('over_limit') else ''}) "
                          f"{c.get('title')}{mark}")
                title = ai_result["chosen"]["title"]
                print(f"  → 采用：{title}")

            if item.get("compare_with"):
                print(f"  （手工标题对照：{item['compare_with']}）")

            # ---- 详情页：清单（或规格）指定了文件夹就用它，**指定了找不到就报空**，
            #      绝不悄悄回落到"候选自带的那套" —— 那是替换，不是默认。
            detail_folder = (item.get("detail_folder") or "").strip()
            detail_paths = None
            if detail_folder:
                detail_paths = _images_in_folder(plan, detail_folder)
                if detail_paths:
                    print(f"  详情页：指定 {detail_folder} → {len(detail_paths)} 张")
                else:
                    print(f"  ⚠ 详情页文件夹在素材里找不到：{detail_folder}")
                    print("    → 这一项按「没有详情图」走，不替你换别的详情页")
                    detail_paths = []

            result = build_draft_request(
                plan, item["candidate"],
                request_id=request_id,
                platform_category=item["platform_category"],
                create_draft=True,
                product_type=item.get("product_type") or "现货",
                main_set_index=index,
                main_image_order=item.get("main_image_order"),
                category_hint=item.get("category_hint"),
                detail_images=detail_paths,
                title=title,
                price=item.get("price"),
                price_tiers=item.get("price_tiers"),
                stock=item.get("stock"),
                dimensions=item.get("dimensions"),
                category_attributes=item.get("category_attributes") or {},
            )
            sheet, payload = result["sheet"], result["request"]

            print()
            print("  ---- 确认单 ----")
            print(f"  候选      ：{sheet['candidate']['display_name']}")
            print(f"  类目      ：{item['platform_category']}")
            print(f"  标题      ：{title}")
            print(f"  价格阶梯  ：{item.get('price_tiers')}")
            print(f"  件重尺    ：{item.get('dimensions')}  "
                  f"{'（留空 → 记进待给值）' if not item.get('dimensions') else ''}")
            print(f"  类目属性  ：{item.get('category_attributes') or {}}")
            print(f"  主图      ：{len(sheet['main_images'])} 张（第 {index + 1} 套）")
            print(f"  详情图    ：{len(sheet['detail_images'])} 张")
            print(f"  发布      ：{sheet['will_write']['publish']}   ← 恒为 False")
            print(f"  卡点 {len(result['blocked'])} 项：{result['blocked']}")
            print(f"  待给值 {len(result['asks'])} 项：{result['asks']}")

            (ARTIFACTS / f"{name}-request.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

            row = {"name": name, "title": title, "blocked": result["blocked"],
                   "asks": result["asks"], "status": "DRY" if args.dry_run else "?"}
            if ai_result is not None:
                row["ai_candidates"] = [c.get("title") for c in ai_result.get("candidates") or []]
                row["ai_seen_text"] = (ai_result.get("seen_text") or [])[:12]

            if args.dry_run:
                summary.append(row)
                continue

            if not payload:
                print("\n  请求组不出来，跳过。")
                row["status"] = "BUILD_FAILED"
                summary.append(row)
                continue

            print()
            print("  ==== 执行 ====")
            started = time.time()
            receipt = _execute(client, payload, request_id, args.cdp_port)
            if "_abort" in receipt:
                print("  ", receipt["_abort"])
                row["status"] = "ABORT"
                row["note"] = receipt["_abort"][:200]
                summary.append(row)
                # **只有风控才整批停下**（那要交人，后面的项一律不跑）。
                # 别的失败（缺模板、编号写错…）是这一项自己的事，
                # 连坐后面几项只会让人少看到结果 —— 实测栽过一次。
                if any(word in receipt["_abort"] for word in ("风控", "验证", "NEEDS_HUMAN")):
                    print("  ⚠ 像是风控 —— 批量中止，交给你。")
                    break
                print("  这一项跳过，后面的继续。")
                if seq < len(items):
                    time.sleep(args.pause)
                continue

            print(f"  用时 {time.time() - started:.0f}s")
            print(f"  状态：{receipt['status']}   草稿号：{receipt.get('created_draft_id') or receipt.get('draft_id')}")
            print(f"  已保存：{receipt.get('platform_saved')}   已发布：{receipt.get('published')}")
            for step in receipt["steps"]:
                print(f"    [{step['status']:<7}] {step['label']:<12} {step['detail'] or ''}")
            for entry in receipt.get("manual_checklist") or []:
                print(f"    待人工 [{entry['state']}] {entry['label']}：{entry['reason']}")

            (ARTIFACTS / f"{name}-receipt.json").write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")

            row["status"] = receipt["status"]
            row["draft_id"] = receipt.get("created_draft_id") or receipt.get("draft_id")
            row["platform_saved"] = receipt.get("platform_saved")
            row["published"] = receipt.get("published")
            row["manual"] = [f"{e['state']}:{e['label']}" for e in receipt.get("manual_checklist") or []]
            summary.append(row)

            # 风控要立刻停下交人 —— 后面的项**一律不再跑**。
            # 判据只认执行器给出的 NEEDS_HUMAN（它内部只认具体信号），不是我猜。
            if receipt.get("status") == "NEEDS_HUMAN" or receipt.get("risk_control"):
                print("\n  ⚠ 执行器报了风控/需人工 —— 批量立刻中止，交给你。")
                break
            if seq < len(items):
                print(f"\n  停 {args.pause} 秒再跑下一项（连着跑容易招风控）…")
                time.sleep(args.pause)
    finally:
        client.close()

    out = ARTIFACTS / "batch-summary.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print("=" * 68)
    print("批量结果")
    print("=" * 68)
    for row in summary:
        extra = f"  草稿={row.get('draft_id')}" if row.get("draft_id") else ""
        print(f"  [{row['status']:<12}] {row['name']:<16}{extra}")
    print(f"\n明细已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
