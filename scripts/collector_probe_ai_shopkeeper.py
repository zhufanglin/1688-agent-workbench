#!/usr/bin/env python3
"""只读探针：用官方 AK 调一次 `searchoffer`，把**真实返回体**存下来。

## 它回答什么

「1688 官方那条 `ainext.1688.com` 通道，我们到底能不能用、能拿到什么字段」——
在这之前，那些字段名都只是文档示例，**没被真实返回验证过**。

## 为什么先 dry-run

按项目规矩：**动手前先把要发的东西给人看**。dry-run 会打印将要发出的请求
（凭证字段已遮蔽），确认无误再去真跑。

## 只读

只调 `searchoffer`（搜商品）。**不调任何写接口、不碰任何店铺数据。**

用法：
    python scripts/collector_probe_ai_shopkeeper.py --dry-run
    python scripts/collector_probe_ai_shopkeeper.py --query "食品类包装盒"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.collector import ai_shopkeeper as ask  # noqa: E402


ENV_FILE = ROOT / "backend" / ".env"
DEFAULT_OUT_DIR = ROOT / "backend" / "data" / "storage"


def load_ak() -> str | None:
    """先从环境变量取，再从 `backend/.env` 取。

    **不在任何输出里回显它的值** —— 只回显"有没有拿到"和长度。
    """
    # 实现在 `ai_shopkeeper` 里，**别在这里再写一份** ——
    # 两份实现迟早会分叉（比如一份少读环境变量），而且分叉了不报错。
    return ask.read_ak_from_env(ENV_FILE)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读探针：1688 官方 AI 店长通道（searchoffer）")
    parser.add_argument("--query", default="食品类包装盒", help="搜索关键词")
    parser.add_argument("--channel", default="", help="下游渠道（研究竞品时留空）")
    parser.add_argument("--out", default="", help="返回体落盘路径")
    parser.add_argument("--dry-run", action="store_true", help="只显示将要发出的请求，不发")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args(argv)

    ak = load_ak()
    if not ak:
        print("❌ 没找到 AK。请把 clawhub.1688.com 取到的 AK 填进 backend/.env 的 ALI_1688_AK=")
        return 2

    key_id, secret = ask.extract_ak_keys(ak)
    print(f"AK：已读取（长度 {len(ak)}）；解析 → key_id {len(key_id or '')} 字符 / secret {len(secret or '')} 字符")
    print(f"关键词：{args.query!r}    渠道：{args.channel or '（留空）'}")
    print(f"目标：{ask.BASE_URL}/1688claw/skill/searchoffer   x-csk-version={ask.SKILL_VERSION}")
    print()

    if args.dry_run:
        req = ask.build_signed_request(
            "/1688claw/skill/searchoffer",
            {"query": args.query, "channel": args.channel},
            ak=ak,
        )
        print("=== 将要发出的请求（凭证字段已遮蔽）===")
        for k, v in ask.redact(req.headers).items():
            print(f"  {k}: {v}")
        print(f"  body: {req.body}")
        print()
        print("=== 待签名串（不含 secret，可安全打印）===")
        print(req.string_to_sign)
        print()
        print("（dry-run 结束，没有发出任何请求）")
        return 0

    print("→ 正在调用…")
    started = time.time()
    try:
        result = ask.search_offers(
            args.query, ak=ak, channel=args.channel, timeout=args.timeout
        )
    except ask.AuthError as e:
        print(f"\n⛔ {type(e).__name__}：{e}")
        print("\n下一步：回 https://clawhub.1688.com/ 登录后点右上角钥匙图标，重新取一个 AK，")
        print("       更新 backend/.env 里的 ALI_1688_AK= （AK 会过期，这不是程序坏了）。")
        return 3
    except ask.RateLimitError as e:
        print(f"\n⏳ {type(e).__name__}：{e}\n（这个可以隔一会儿再试一次）")
        return 4
    except ask.AiShopkeeperError as e:
        print(f"\n❌ {type(e).__name__}：{e}")
        return 5

    elapsed = time.time() - started
    cards = ask.parse_search_result(result.model)

    print(f"✅ 调用成功（{elapsed:.1f}s）　HTTP {result.http_status}　拿到 {len(cards)} 条")
    print()

    if cards:
        print(f"{'#':<4} {'标题':<34} {'价格':<9} 30天销量  好评率  复购率  铺货  类目")
        print("-" * 118)
        for c in cards[:20]:
            s = c.stats

            def fmt_count(key):
                """**显示原值**（'900+' 就显示 '900+'）。

                显示解析后的数字会让人以为它是精确值 —— 而平台给的是约数。
                原值在报告里才诚实：看的人一眼就知道这是约数。
                """
                return ask.parse_count(s.get(key)).raw or "-"

            def fmt_ratio(key):
                """「率」统一显示成百分比（内部先归一到 0-1，量纲见 RATE_DIVISORS）。"""
                r = ask.read_ratio(s, key)
                return "-" if r is None else f"{r:.1%}"

            title = (c.title or "")[:32]
            print(
                f"{c.position:<4} {title:<34} {c.price:<9} "
                f"{fmt_count('last30DaysSales'):<9} {fmt_ratio('goodRates'):<8} "
                f"{fmt_ratio('repurchaseRate'):<8} {fmt_count('downstreamOffer'):<5} {c.category[:16]}"
            )
        print()

    out = Path(args.out) if args.out else DEFAULT_OUT_DIR / f"ai-shopkeeper-search-{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "probe": "ai_shopkeeper.searchoffer",
                "query": args.query,
                "channel": args.channel,
                "read_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "http_status": result.http_status,
                "card_count": len(cards),
                "raw_model": result.model,
                "parsed": [
                    {"position": c.position, "item_id": c.item_id, "title": c.title,
                     "price": c.price, "url": c.url, "stats": c.stats}
                    for c in cards
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"原始返回体已存到：{out}")
    print()
    print("**下一步**：拿这份真实返回体验证字段名（文档示例只是示例），")
    print("尤其是 stats 里到底有哪些键 —— M2 的字段契约要以它为准，不照文档抄。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
