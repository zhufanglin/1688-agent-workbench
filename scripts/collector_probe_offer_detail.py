#!/usr/bin/env python3
"""只读探针：调官方 `workflow(code=offer_detail)`，看**商品详情层**能拿到什么。

## 它回答什么

L1（`searchoffer`）只给列表页级别的字段：价格、30 天销量、好评率、复购率、铺货数、
类目、上架时间。**起订量 / 阶梯价 / 属性参数表 / 主图数 / 详情图数 / 发货时效
这六样一样都没有** —— 而它们是「同行信息表」里被标成"还没有"的那几栏。

在写任何抽取代码之前，必须先回答：**这些字段到底在不在返回体里、叫什么名字。**
两件事导致"照文档抄字段名"在这里一定失败：

1. 官方文档只给了 `code` 与 `bizParams` 的形状，**没给返回体字段名**；
2. L1 已经吃过一次亏 —— 真实返回的 `stats` 里混着 `class`（Java 类名）这种噪音，
   而且「率」的量纲同名字段都不一样。**字段名只能从真实返回体来。**

## 为什么先 dry-run

按项目规矩：**动手前先把要发的东西给人看**。dry-run 打印将要发出的请求
（凭证字段已遮蔽），确认无误再真跑。

## 只读

只调 `offer_detail`（读商品详情）。**不调任何写接口、不碰任何店铺数据、不碰店铺后台。**

用法：
    python scripts/collector_probe_offer_detail.py --dry-run
    python scripts/collector_probe_offer_detail.py --item-id 1032142920813
    python scripts/collector_probe_offer_detail.py --from-batch backend/data/storage/api-collect-batch-xxx.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.collector import ai_shopkeeper as ask  # noqa: E402

ENV_FILE = ROOT / "backend" / ".env"
DEFAULT_OUT_DIR = ROOT / "backend" / "data" / "storage"

# 详情层要回答的六个问题。**用来核对"到底有没有"，不是一个"期望清单"** ——
# 缺哪个就如实说缺哪个，不许拿一个相近的字段顶上（那是最容易犯的错）。
WANTED = [
    ("起订量 / 起批量", ("moq", "minOrder", "beginAmount", "startQuantity", "minOrderQuantity")),
    ("阶梯价", ("priceRange", "priceRanges", "ladderPrice", "priceLadder", "priceList")),
    ("属性参数表", ("attributes", "attributeList", "props", "productAttribute")),
    ("主图", ("images", "mainImages", "imageList", "imageUrls")),
    ("详情图 / 详情内容", ("detail", "detailUrl", "desc", "description", "detailImages")),
    ("发货时效", ("deliveryTime", "sendTime", "shippingTime", "delivery")),
]


def load_ak() -> str | None:
    """从环境变量 / `backend/.env` 取 AK。**不回显它的值**（只报长度与解析形状）。"""
    return ask.read_ak_from_env(ENV_FILE)


def _walk(node, prefix="", out=None, depth=0):
    """把返回体的**结构**摊平成 `路径 : 类型(样例)`，用来一次看清有哪些键。

    只在浅层取样（`depth` 限 4）—— 目的是找到字段名，不是把整份数据摊出来。
    """
    if out is None:
        out = []
    if depth > 4:
        return out
    if isinstance(node, dict):
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, (dict, list)):
                out.append((path, type(value).__name__, f"len={len(value)}"))
                _walk(value, path, out, depth + 1)
            else:
                text = str(value)
                out.append((path, type(value).__name__, text[:60]))
    elif isinstance(node, list):
        for index, value in enumerate(node[:2]):
            path = f"{prefix}[{index}]"
            if isinstance(value, (dict, list)):
                out.append((path, type(value).__name__, f"len={len(value)}"))
                _walk(value, path, out, depth + 1)
            else:
                out.append((path, type(value).__name__, str(value)[:60]))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读探针：1688 官方通道 workflow(offer_detail)")
    parser.add_argument("--item-id", action="append", default=[],
                        help="商品号，可给多次")
    parser.add_argument("--from-batch", default="",
                        help="从一次批量采集的 JSON 里取前几个 offerId（省得手抄）")
    parser.add_argument("--take", type=int, default=2, help="--from-batch 时取前几个")
    parser.add_argument("--out", default="", help="返回体落盘路径")
    parser.add_argument("--dry-run", action="store_true", help="只显示将要发出的请求，不发")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args(argv)

    item_ids = list(args.item_id)
    if args.from_batch:
        batch = json.loads(Path(args.from_batch).expanduser().read_text(encoding="utf-8"))
        picked = [e["offerId"] for e in (batch.get("cross_word") or [])][: args.take]
        item_ids.extend(picked)
        print(f"从 {Path(args.from_batch).name} 取了 {len(picked)} 个商品号：{'、'.join(picked)}")
    if not item_ids:
        print("❌ 要么给 --item-id，要么给 --from-batch")
        return 2

    ak = load_ak()
    if not ak:
        print("❌ 没找到 AK。请把 clawhub.1688.com 取到的 AK 填进 backend/.env 的 ALI_1688_AK=")
        return 2

    key_id, secret = ask.extract_ak_keys(ak)
    print(f"AK：已读取（长度 {len(ak)}）；解析 → key_id {len(key_id or '')} 字符 / secret {len(secret or '')} 字符")
    print(f"商品号：{'、'.join(item_ids)}")
    print(f"目标：{ask.BASE_URL}/1688claw/skill/workflow   code=offer_detail   x-csk-version={ask.SKILL_VERSION}")
    print()

    body = {"code": "offer_detail", "bizParams": {"item_id": item_ids}}

    if args.dry_run:
        req = ask.build_signed_request("/1688claw/skill/workflow", body, ak=ak)
        print("=== 将要发出的请求（凭证字段已遮蔽）===")
        for k, v in ask.redact(req.headers).items():
            print(f"  {k}: {v}")
        print(f"  body: {req.body}")
        print()
        print("（dry-run 结束，没有发出任何请求）")
        return 0

    print("→ 正在调用…")
    started = time.time()
    try:
        result = ask.workflow("offer_detail", {"item_id": item_ids}, ak=ak, timeout=args.timeout)
    except ask.AuthError as e:
        print(f"\n⛔ {type(e).__name__}：{e}")
        print("       下一步：回 https://clawhub.1688.com/ 重新取 AK（AK 会过期，不是程序坏了）")
        return 3
    except ask.RateLimitError as e:
        print(f"\n⏳ {type(e).__name__}：{e}\n（隔一会儿再试）")
        return 4
    except ask.AiShopkeeperError as e:
        print(f"\n❌ {type(e).__name__}：{e}")
        return 5

    elapsed = time.time() - started
    model = result.model
    print(f"✅ 调用成功（{elapsed:.1f}s）　HTTP {result.http_status}")
    print()

    print("=== 返回体结构（路径 : 类型 : 样例）===")
    rows = _walk(model)
    for path, kind, sample in rows[:220]:
        print(f"  {path:<58} {kind:<6} {sample}")
    if len(rows) > 220:
        print(f"  …… 还有 {len(rows) - 220} 行，完整结构见落盘的 JSON")
    print()

    flat = json.dumps(model, ensure_ascii=False).lower()
    print("=== 六个「还没有的栏目」到底在不在 ===")
    for label, keys in WANTED:
        hit = next((k for k in keys if k.lower() in flat), None)
        print(f"  {'✅' if hit else '❌'} {label:<18} {'命中线索：' + hit if hit else '返回体里找不到线索'}")
    print()

    out = Path(args.out) if args.out else DEFAULT_OUT_DIR / f"probe-offer-detail-{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "probe": "ai_shopkeeper.workflow:offer_detail",
                "item_ids": item_ids,
                "read_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "http_status": result.http_status,
                "raw_model": model,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"原始返回体已存到：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
