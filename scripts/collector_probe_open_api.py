"""只读探针：1688 开放平台（`open.1688.com`）到底能不能拿到竞品数据。

## 为什么要有这个脚本

`alibaba.product.get` 的官方文档写着一句很要命的话：
「由商品ID获取商品详细信息，请注意：**只能查询自己所有的产品**。」
→ 如果真是这样，它对"竞品采集"**没有价值**（哪怕它返回起订量/价格阶梯）。

而另一族接口（`product.search.*`：词搜 / 商详 / 图搜）看描述是**能查任意商品**的，
字段里也正好有我们缺的（起批+包邮标记、混批设置、货源价、复购率）——
**但它们挂在跨境/分销解决方案下，要不要订购、要不要资质，都没验证过。**

所以这个脚本做两件事，**都只看返回体原文、不下结论**：
1. 用一个**别人的商品号**去调 `alibaba.product.get` —— 看它是不是真的拒绝；
2. 拿几个候选接口名去试 `product.search.*` —— 看服务端对每个名字说什么。

## 用法

    # 先看凭据齐不齐（不联网）
    python scripts/collector_probe_open_api.py --dry-run

    # 凭据齐了再真跑（会落盘原始返回体）
    python scripts/collector_probe_open_api.py

    # 只想试某个接口
    python scripts/collector_probe_open_api.py --only com.alibaba.product:alibaba.product.get

★ 探针**只读、不写任何业务数据**；落盘的是 `data/storage/probe-open-api-<时间戳>.json`，
那是证据，报告里的每句话都要能顺着它回到出处。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.collector import open_api as oa  # noqa: E402

OUT_DIR = ROOT / "backend" / "data" / "storage"

# 一个**别人的**商品号（纸包装行业那批里的），用来验「只能查自己的」是不是真的。
OTHER_OFFER_ID = "1032142920813"

# 候选接口：(namespace, api, 入参)。**名字来自官方文档/解决方案页的原文**，
# 不是猜的；但**命名空间可能不对**，所以试出来什么就记什么。
CANDIDATES: tuple[tuple[str, str, dict], ...] = (
    # ① 官方文档明文：只能查自己所有的产品 —— 验证这条限制是不是真的
    ("com.alibaba.product", "alibaba.product.get", {"productID": OTHER_OFFER_ID,
                                                     "webSite": "1688"}),
    # ② 跨境分销解决方案页里点名的关键词搜索（能搜任意商品）
    ("com.alibaba.fenxiao", "product.search.keywordQuery",
     {"keyword": "食品包装盒", "page": 1, "pageSize": 10}),
    # ③ 同族的多语言商详
    ("com.alibaba.fenxiao", "product.search.queryProductDetail",
     {"offerId": OTHER_OFFER_ID}),
    # ④ 同族的图搜（名字里带 search，一起试）
    ("com.alibaba.fenxiao", "product.search.imageQuery", {"imageId": ""}),
    # ⑤ 商品搜索的另一种命名空间（万一 ② 的命名空间不对）
    ("com.alibaba.product", "alibaba.product.search", {"keywords": "食品包装盒",
                                                       "pageNo": 1, "pageSize": 10}),
)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="探 1688 开放平台能不能拿到竞品数据（只读）")
    parser.add_argument("--dry-run", action="store_true", help="只报凭据状态与将要调用的接口")
    parser.add_argument("--only", default="", help="只试这一个接口（namespace:api）")
    parser.add_argument("--env", default=str(ROOT / "backend" / ".env"))
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args(argv[1:])

    creds = oa.read_credentials(args.env)
    print("凭据状态：", "齐了" if creds.ready and creds.access_token else "不齐")
    print("  ", oa.setup_hint(creds).replace("\n", "\n   "))
    print()

    todo = [c for c in CANDIDATES if not args.only or f"{c[0]}:{c[1]}" == args.only]
    print("将要调用的接口：")
    for namespace, api, params in todo:
        print(f"  · {namespace}:{api}")
        print(f"      入参 {json.dumps(params, ensure_ascii=False)}")
    print()
    print(f"落盘到：{OUT_DIR / 'probe-open-api-<时间戳>.json'}")
    if args.dry_run:
        print("\n（--dry-run：只出清单，没有真的调用）")
        return 0

    if not creds.ready:
        print("⛔ 凭据不齐，没法调用 —— 按上面的步骤先建应用。**这一步本身就是要顺带验的事**：")
        print("   个人实名到底够不够、商品类接口要不要订购解决方案，两边说法矛盾、都没实调过。")
        return 2

    results: list[dict] = []
    for namespace, api, params in todo:
        label = f"{namespace}:{api}"
        print(f"→ {label} …", flush=True)
        try:
            result = oa.call(namespace, api, params, credentials=creds, timeout=args.timeout)
        except oa.OpenApiError as error:
            print(f"   ❌ 没发出去：{error}")
            results.append({"target": label, "params": params, "transport_error": str(error)})
            continue
        # ★ 原文完整保留 —— 探通路阶段"服务端说了什么"才是最值钱的东西
        body = result.model if result.model is not None else result.text
        preview = json.dumps(body, ensure_ascii=False)[:220] if result.model is not None else result.text[:220]
        print(f"   HTTP {result.status}　{preview}")
        results.append({
            "target": label, "params": params, "status": result.status,
            "body": body, "url_path": result.url.split("?", 1)[0],
        })
        time.sleep(0.8)   # 别给网关添压力

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = OUT_DIR / f"probe-open-api-{stamp}.json"
    path.write_text(json.dumps({
        "_note": "1688 开放平台探针原始返回体（只读，未下结论）。"
                 "重点看两件事：① alibaba.product.get 对别人的商品号是不是真的拒绝；"
                 "② product.search.* 哪一个名字被服务端认了、返回里有没有起批量/价格区间。",
        "_captured_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "_gateway": oa.GATEWAY,
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(f"原始返回体已写到 {path}")
    print("★ 下一步是**读这份原文**再下结论 —— 尤其是：")
    print("  ① `alibaba.product.get` 对别人的商品号是不是真的拒绝；")
    print("  ② `product.search.*` 哪一个名字被服务端认了、返回里有没有起批量/价格区间。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
