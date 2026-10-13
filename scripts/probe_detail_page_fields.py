"""从**真 Chrome 打开的商品详情页**里提取 1.5 缺的那四栏（及其他有用字段）。

## 这个脚本解决什么

1.5（L2 详情层）走官方接口只拿到 3/6 项，起订量 / 阶梯价 / 图数 / 发货时效一直缺。
2026-09-18 实测发现：**这几项全在商品详情页里** —— 页面内嵌一个 `window.context`
对象，路径 `window.context.result.data...`，里面有：

| 要的栏 | 路径（实测） |
|---|---|
| **起订量** | `data.Root.fields.dataJson.orderParamModel.orderParam.beginNum`（另有 `shippingServices.startAmount`） |
| **阶梯价 / 区间价** | `...orderParam.skuParam.skuRangePrices`（`[{price, beginAmount}, ...]`） |
| **混批设置** | `...orderParam.mixParam`（`supportMix` / `mixAmount` / `mixNum` / `mixBegin`） |
| **可订购量** | `...orderParam.canBookedAmount` |
| **主图** | `data.gallery.fields.mainImage`（另有 `offerImgList`） |
| **发货时效** | `data.shippingServices.fields.deliveryLimitText`（实测「承诺48小时发货」）+ `deliveryLimitTimeModel` |
| **详情图** | `data.description.fields.detailUrl` → 另一个 CDN 文件（图数要去那边数） |
| 店铺 / 标题销量 | `data.productTitle.fields`（`title` / `saleNum` / `countDate` / `shopInfo` / `rateInfo`） |

## ⚠️ 两条必须记住的前提（别把它们弄丢）

1. **门是「人过一次滑块」**。未登录的裸 HTTP 只会拿到一张打回页；
   真 Chrome 拿到的是**滑块验证码页**。实测**人工过一次之后**，
   接着打开 **3 件没打开过的商品全部直接加载**（没有再拦）。
   ★ 铁律：**登录与滑块永不自动化** —— 这个脚本不点、不滑、不关标签页。
2. **这是页面内部对象，不是接口契约**。平台改版就可能变。
   所以取不到时要**如实报「读不到」**，不许退回猜或拿相近字段顶。

用法：
    python scripts/probe_detail_page_fields.py --port 19223
    python scripts/probe_detail_page_fields.py --port 19223 --open <商品号> [<商品号> ...]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.collector import browser as br  # noqa: E402
from app.services.listing_browser import cdp  # noqa: E402

EXTRACT = r"""JSON.stringify((() => {
  const d = window.context && window.context.result && window.context.result.data;
  if (!d) return {hasContext: false, href: location.href, title: document.title,
                  isCaptcha: document.body.innerText.indexOf('拖动滑块') >= 0};
  const f = (name) => (d[name] && d[name].fields) || null;
  const dj = (d.Root && d.Root.fields && d.Root.fields.dataJson) || null;
  const op = dj && dj.orderParamModel && dj.orderParamModel.orderParam;
  const sh = f('shippingServices');
  const ga = f('gallery');
  const de = f('description');
  const ti = f('productTitle');
  const pk = f('productPackInfo');
  const pick = (o, keys) => { const r = {}; if (!o) return r;
    for (const k of keys) if (o[k] !== undefined) r[k] = o[k]; return r; };
  return {
    hasContext: true,
    href: location.href,
    title: document.title,
    isCaptcha: document.title.indexOf('验证码') >= 0,
    offeringId: (dj && dj.offerId) || null,
    // ── ★ 起订量 / 混批 / 阶梯价 / 可订购量
    order: op ? {
      beginNum: op.beginNum,
      canBookedAmount: op.canBookedAmount,
      saledCount: op.saledCount,
      supportOnePieceRetail: op.supportOnePieceRetail,
      mixParam: op.mixParam,
      skuPriceType: op.skuParam && op.skuParam.skuPriceType,
      skuRangePrices: op.skuParam && op.skuParam.skuRangePrices
    } : null,
    // ── ★ 发货时效 / 件重尺 / 发货地
    shipping: sh ? pick(sh, ['deliveryLimitText', 'deliveryLimitTimeModel', 'location',
                             'startAmount', 'unitWeight', 'volume', 'unit',
                             'postFeeValue', 'postFree', 'deliveryFee', 'templateId']) : null,
    // ── ★ 主图 / 视频
    gallery: ga ? {
      mainImageCount: (ga.mainImage || []).length,
      offerImgListCount: (ga.offerImgList || []).length,
      mainImage: (ga.mainImage || []).slice(0, 3),
      hasVideo: !!ga.video,
      video: ga.video ? pick(ga.video, ['videoId', 'title', 'videoUrl']) : null
    } : null,
    // ── 详情图（在另一个 CDN 文件里，这里只拿地址）
    description: de ? pick(de, ['detailUrl', 'leafCategoryId']) : null,
    // ── 标题 / 销量 / 店铺
    title_block: ti ? pick(ti, ['title', 'saleNum', 'saleCountDate', 'unit',
                                'shopInfo', 'rateInfo']) : null,
    pack: pk ? pick(pk, ['unitWeight', 'volume', 'pieceWeightScale']) : null,
    // ── dataJson 顶层还有哪些（别漏东西）
    dataJsonKeys: dj ? Object.keys(dj).slice(0, 60) : null,
    seller: dj && dj.frontSellerMemberModel ? dj.frontSellerMemberModel : null
  };
})())"""


def offer_tabs(port: int) -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=6) as r:
        return [t for t in json.loads(r.read())
                if t.get("type") == "page"
                and "detail.1688.com/offer/" in str(t.get("url") or "")
                and "punish" not in str(t.get("url") or "")]


def read_one(tab: dict) -> dict:
    s = cdp.CdpSession(tab["webSocketDebuggerUrl"], timeout=60.0)
    try:
        raw = s.evaluate(EXTRACT)
        return json.loads(raw) if isinstance(raw, str) else raw
    finally:
        s.close()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=19223)
    ap.add_argument("--open", nargs="*", default=[], help="要额外打开的商品号（会真的导航）")
    ap.add_argument("--out", default=str(ROOT / "backend/data/storage"))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv[1:])

    for offer_id in args.open:
        br.find_or_open_tab(args.port, f"https://detail.1688.com/offer/{offer_id}.html")
        time.sleep(8)

    tabs = offer_tabs(args.port)
    if not tabs:
        print("❌ 没有落在真商品页的标签 —— 门可能又关上了（需要人再过一次滑块）。")
        return 2

    results: dict[str, dict] = {}
    for tab in tabs:
        offer_id = str(tab["url"]).split("/offer/")[-1].split(".")[0]
        row = read_one(tab)
        results[offer_id] = row
        if args.quiet:
            continue
        print("=" * 74)
        print(f"商品 {offer_id}")
        if not row.get("hasContext"):
            print("   ❌ 没有 window.context.result.data —— 这一页不是真商品页")
            print(f"      href={row.get('href')}  isCaptcha={row.get('isCaptcha')}")
            continue
        print(f"   标题        {str(row.get('title'))[:58]}")
        o = row.get("order") or {}
        print(f"   ★ 起订量    {o.get('beginNum')}")
        print(f"   ★ 混批      {o.get('mixParam')}")
        print(f"   ★ SKU 价    {o.get('skuRangePrices')}")
        print(f"     可订购量  {o.get('canBookedAmount')} | 已售 {o.get('saledCount')}")
        sh = row.get("shipping") or {}
        print(f"   ★ 发货时效  {sh.get('deliveryLimitText')}")
        print(f"     发货地    {sh.get('location')} | 起发量 {sh.get('startAmount')} | 单位 {sh.get('unit')}")
        g = row.get("gallery") or {}
        print(f"   ★ 主图      mainImage={g.get('mainImageCount')} / offerImgList={g.get('offerImgListCount')} | 视频={g.get('hasVideo')}")
        de = row.get("description") or {}
        print(f"   ★ 详情地址  {str(de.get('detailUrl'))[:70]}")
        tb = row.get("title_block") or {}
        print(f"     销量      {tb.get('saleNum')}（{tb.get('saleCountDate')}）")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"detail-page-fields-{stamp}.json"
    path.write_text(json.dumps({
        "_note": ("真 Chrome 打开的商品详情页里 window.context.result.data 的抽取结果。"
                  "★ 来源是**页面内部对象，不是接口契约** —— 平台改版可能变，取不到就如实报读不到。"
                  "★ 门是**人过一次滑块**（铁律：滑块永不自动化）；实测过一次之后，"
                  "接着打开 3 件没打开过的商品全部直接加载。"),
        "_captured_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "_port": args.port,
        "offers": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(f"证据已落盘: {path}  ({path.stat().st_size} 字节, {len(results)} 件)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
