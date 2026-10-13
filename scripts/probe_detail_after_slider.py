"""人工过完滑块之后，商品详情页到底给了什么。

**用途**：回答 1.5 缺的那四栏（起订量 / 阶梯价 / 主图数·详情图数 / 发货时效）
在**真 Chrome 打开的真商品页**里到底有没有。

只读：不点击、不滑动、不关标签页（铁律：登录与滑块永不自动化、执行器永不关标签页）。

用法：
    python scripts/probe_detail_after_slider.py --port 19223
    python scripts/probe_detail_after_slider.py --port 19223 --save-html
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

# 1.5 缺的那四栏 + 可能的样子（英文字段名先当线索，不当前提）
PROBE_KEYS = [
    # 起订量 / 起批量
    "minOrderQuantity", "minOrder", "beginAmount", "startQuantity", "minOrderCount",
    "orderQuantity", "moq", "saleInfo", "amountOnSale", "canBookedAmount",
    # 阶梯价 / 价格区间
    "priceRange", "priceRanges", "priceInterval", "ladderPrice", "consignPrice",
    "wholesalePrice", "priceList",
    # 混批
    "isSupportMix", "mixAmount", "mixNumber", "mixFreePostage",
    # 图
    "imageUrl", "images", "imageList", "detailImage", "mainImage",
    # 发货 / 库存
    "deliveryTime", "sendGoodsAddress", "shippingTime", "postage", "stock", "amount",
]

CN_KEYS = ["起订", "起批量", "起批", "阶梯", "混批", "批发价", "发货", "库存",
           "主图", "详情图", "规格", "现货", "订购", "批发", "销量"]

JS_STATE = """JSON.stringify((() => {
  const h = document.documentElement.outerHTML;
  const t = document.body ? document.body.innerText : '';
  const globals = Object.keys(window).filter(k => /detail|offer|data|init|__/i.test(k)).slice(0, 80);
  return {
    href: location.href,
    title: document.title,
    readyState: document.readyState,
    htmlLen: h.length,
    textLen: t.length,
    textHead: t.slice(0, 400),
    canvases: document.querySelectorAll('canvas').length,
    cn: %s.filter(k => h.includes(k)),
    en: %s.filter(k => h.includes(k)),
    globals: globals
  };
})())""" % (json.dumps(CN_KEYS, ensure_ascii=False), json.dumps(PROBE_KEYS, ensure_ascii=False))

JS_DIG = """JSON.stringify((() => {
  const pick = (o, keys) => {
    const out = {};
    for (const k of keys) { if (o && o[k] !== undefined) out[k] = o[k]; }
    return out;
  };
  const out = {found: {}};
  for (const name of ['iDetailData', 'detailData', 'offerData', '__INITIAL_STATE__',
                      '__NEXT_DATA__', 'pageData', 'iDetailDataNew']) {
    const v = window[name];
    if (!v) continue;
    out.found[name] = { type: typeof v, jsonLen: (() => { try { return JSON.stringify(v).length; } catch (e) { return -1; } })() };
    try { out.found[name].keys = Object.keys(v).slice(0, 40); } catch (e) {}
  }
  return out;
})())"""


def targets(port: int) -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=6) as r:
        return [t for t in json.loads(r.read()) if t.get("type") == "page"]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=19223)
    ap.add_argument("--save-html", action="store_true", help="把商品页 HTML 落盘当证据")
    ap.add_argument("--out", default="backend/data/storage")
    args = ap.parse_args(argv[1:])

    pages = targets(args.port)
    print(f"=== 当前 {len(pages)} 个标签页 ===")
    for t in pages:
        print("  ", str(t.get("url"))[:100])
    print()

    offer_pages = [t for t in pages
                   if "detail.1688.com" in str(t.get("url") or "")
                   and "punish" not in str(t.get("url") or "")]
    if not offer_pages:
        print("❌ 没有落在「真商品页」的标签 —— 滑块可能还没过，或又被弹回验证页了。")
        print("   （下面仍会打印每个 punish 页的现状，便于判断）")
    print(f"落在真商品页的标签: {len(offer_pages)} 个")
    print()

    for t in pages:
        url = str(t.get("url") or "")
        if url.startswith("about:") or "login" in url or "work.1688.com" in url:
            continue
        print("=" * 78)
        print("标签:", url[:96])
        s = cdp.CdpSession(t["webSocketDebuggerUrl"], timeout=45.0)
        try:
            raw = s.evaluate(JS_STATE)
            info = json.loads(raw) if isinstance(raw, str) else raw
            for k, v in info.items():
                if k == "textHead":
                    v = " ".join(str(v).split())[:300]
                print(f"  {k:<11} {v}")

            if url in [str(x.get("url")) for x in offer_pages]:
                print()
                print("  --- 深挖 window 上的数据对象 ---")
                raw2 = s.evaluate(JS_DIG)
                dig = json.loads(raw2) if isinstance(raw2, str) else raw2
                if dig.get("found"):
                    for name, meta in dig["found"].items():
                        print(f"    {name}: type={meta['type']} jsonLen={meta['jsonLen']}")
                        print(f"      keys: {meta.get('keys')}")
                else:
                    print("    （window 上没找到常见的数据对象名）")

                if args.save_html:
                    html = s.evaluate("document.documentElement.outerHTML")
                    if isinstance(html, str) and html:
                        offer_id = url.split("/offer/")[-1].split(".")[0]
                        out = Path(args.out) / f"detail-page-{offer_id}.html"
                        out.parent.mkdir(parents=True, exist_ok=True)
                        out.write_text(html, encoding="utf-8")
                        print(f"    HTML 已落盘: {out} ({out.stat().st_size} 字节)")
        finally:
            s.close()
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
