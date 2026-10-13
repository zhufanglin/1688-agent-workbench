"""从**真 Chrome 打开的商品详情页**里取「官方接口给不了的那几栏」。

## 为什么有这条（和官方接口那条的关系）

1.5 原本想用官方接口拿起订量 / 阶梯价 / 图数 / 发货时效 —— 拿不到。
2026-09-18 实测发现它们**全在页面里**，但门是**人过一次滑块**。

于是同一个商品有**两条互补的路**（1.12 的核心）：

| | 路 A：官方 claw 接口 `offer_detail` | 路 B：本模块（真 Chrome 读详情页） |
|---|---|---|
| 要不要人动手 | 不要 | **要过一次滑块** |
| 风控风险 | 无 | 有，但落在**服务商自己这台机器**上 |
| 数据性质 | 接口（较稳） | **页面内部对象（平台改版会变）** |
| 拿到 | 类目、店铺名 + 公司名 + 成立年份、SKU 属性 | **起订量、阶梯价、混批、发货时效、主图数、详情图数、发货地** |

两条**都写进同一张档案表**（`page_*` 前缀的列），共用 `archive.detail_columns()` 一份映射。

## ⚠️ 三条不许破的规矩

1. **滑块永不自动化。** 撞到验证码就**立刻停**、记 `NEEDS_HUMAN`（**不是 `failed`**），等人过门。
   本模块不点、不滑、不重试、不关标签页。
2. **页面内部对象 ≠ 契约。** 取不到就如实留空，**绝不猜、绝不拿相近字段顶**。
3. **一定要真 Chrome。** 裸 HTTP 客户端只会拿到「打回首页」页，看不出这是验证码页
   —— 那会让人得出**刚好相反**的结论（这条我栽过）。

用法：
    python -m app.services.collector.detail_page --industry paper-box --budget 50
    python -m app.services.collector.detail_page --industry paper-box --budget 50 --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from app.services.collector import archive, detail_budget
from app.services.collector.offer_detail import OfferDetail, PageFacts

# ── 抽取脚本：一次 evaluate 把要的都拿出来
EXTRACT_JS = r"""JSON.stringify((() => {
  const d = window.context && window.context.result && window.context.result.data;
  const txt = document.body ? document.body.innerText : '';
  const base = {
    href: location.href,
    title: document.title,
    readyState: document.readyState,
    hasContext: !!d,
    isCaptcha: document.title.indexOf('验证码') >= 0 || txt.indexOf('拖动滑块') >= 0,
    textLen: txt.length
  };
  if (!d) return base;

  const f = (name) => (d[name] && d[name].fields) || null;
  const dj = (d.Root && d.Root.fields && d.Root.fields.dataJson) || null;
  const op = dj && dj.orderParamModel && dj.orderParamModel.orderParam;
  const sku = (op && op.skuParam) || null;
  const mix = (op && op.mixParam) || null;
  const sh = f('shippingServices') || {};
  const ga = f('gallery') || {};
  const de = f('description') || {};
  const ti = f('productTitle') || {};
  const dtl = (sh.deliveryLimitTimeModel) || null;

  // ★ 详情图：在 window.offer_details.content 里数 <img>。
  //   注意 offer_details 只有 content 一个键，**但它不是空壳** —— 详情描述就在里面。
  const odc = (window.offer_details && window.offer_details.content) || '';
  const detailImgs = odc.match(/<img[^>]*>/gi) || [];
  // ★ `offer_details.content` 是**另一个资源**（CDN 上的 JS），比 window.context 晚到。
  //   还没到的时候**给 null（不知道）**，千万别给 0 ——
  //   0 会被读成"这家真的没有详情图"，而那是假的。
  const detailImageCount = odc ? detailImgs.length : null;

  base.facts = {
    order: op ? {
      beginNum: op.beginNum,
      canBookedAmount: op.canBookedAmount,
      saledCount: op.saledCount,
      skuPriceType: sku && sku.skuPriceType,
      skuRangePrices: sku && sku.skuRangePrices,
      mixNum: mix && mix.mixNum,
      mixAmount: mix && mix.mixAmount,
      mixBegin: mix && mix.mixBegin,
      supportMix: mix && mix.supportMix
    } : null,
    shipping: {
      deliveryLimitText: sh.deliveryLimitText,
      limitTimeDay: dtl && dtl.limitTimeDay,
      location: sh.location,
      startAmount: sh.startAmount,
      unit: sh.unit,
      unitWeight: sh.unitWeight
    },
    gallery: {
      mainImageCount: (ga.mainImage || []).length,
      offerImgCount: (ga.offerImgList || []).length,
      hasVideo: !!ga.video
    },
    detail: {detailUrl: de.detailUrl, leafCategoryId: de.leafCategoryId,
             imageCount: detailImageCount, detailLoaded: !!odc},
    titleBlock: {title: ti.title, saleNum: ti.saleNum, saleCountDate: ti.saleCountDate,
                 companyName: ti.shopInfo && ti.shopInfo.companyName}
  };
  return base;
})())"""


# ---------------------------------------------------------------- 页面读取

@dataclass
class PageCapture:
    """一件商品的页面读取结果。"""
    offer_id: str
    kind: str                      # ok / captcha / other
    facts: PageFacts | None = None
    href: str = ""
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.kind == "ok"


@dataclass
class CaptureResult:
    requested: list[str] = field(default_factory=list)
    captured: dict[str, PageFacts] = field(default_factory=dict)
    blocked_offer_id: str = ""
    blocked_reason: str = ""
    captures: list[PageCapture] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def needs_human(self) -> bool:
        """**撞到验证码`≠`失败** —— 它要传的是「需要人在场过一下」。"""
        return self.blocked_reason == "captcha"

    @property
    def coverage(self) -> float | None:
        if not self.requested:
            return None
        return len(self.captured) / len(self.requested)


def _int(value: Any) -> int | None:
    """数字就转，转不了给 `None` —— **不猜、不填 0**。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def facts_from_payload(payload: dict) -> PageFacts | None:
    """页面返回体 → `PageFacts`。没拿到 `facts` 就给 `None`（**别造一个空的出来**）。"""
    facts = payload.get("facts")
    if not isinstance(facts, dict):
        return None
    order = facts.get("order") or {}
    shipping = facts.get("shipping") or {}
    gallery = facts.get("gallery") or {}
    detail = facts.get("detail") or {}
    title_block = facts.get("titleBlock") or {}
    prices = order.get("skuRangePrices")
    support = order.get("supportMix")
    return PageFacts(
        begin_num=_int(order.get("beginNum")),
        can_booked_amount=_int(order.get("canBookedAmount")),
        saled_count=_int(order.get("saledCount")),
        support_mix=(None if support is None else bool(support)),
        mix_num=_int(order.get("mixNum")),
        mix_amount=_int(order.get("mixAmount")),
        mix_begin=_int(order.get("mixBegin")),
        sku_price_type=str(order.get("skuPriceType") or ""),
        sku_range_prices=list(prices) if isinstance(prices, list) else [],
        delivery_limit_text=str(shipping.get("deliveryLimitText") or ""),
        delivery_limit_day=_int(shipping.get("limitTimeDay")),
        delivery_location=str(shipping.get("location") or ""),
        start_amount=_int(shipping.get("startAmount")),
        unit=str(shipping.get("unit") or ""),
        unit_weight=_float(shipping.get("unitWeight")),
        main_image_count=_int(gallery.get("mainImageCount")),
        offer_img_count=_int(gallery.get("offerImgCount")),
        has_video=(None if gallery.get("hasVideo") is None else bool(gallery.get("hasVideo"))),
        detail_image_count=_int(detail.get("imageCount")),
        detail_url=str(detail.get("detailUrl") or ""),
        leaf_category_id=str(detail.get("leafCategoryId") or ""),
        sale_num=str(title_block.get("saleNum") or ""),
        sale_count_date=str(title_block.get("saleCountDate") or ""),
        page_company=str(title_block.get("companyName") or ""),
    )


def classify(payload: dict) -> str:
    """`ok` / `captcha` / `other` —— 只有这三种，别加第四种（加了没人知道怎么处理）。"""
    if payload.get("hasContext"):
        return "ok"
    if payload.get("isCaptcha"):
        return "captcha"
    return "other"


def page_tabs(port: int) -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=6) as response:
        return [t for t in json.loads(response.read()) if t.get("type") == "page"]


def make_browser_driver(port: int, *, wait: float = 22.0) -> Callable[[str], dict]:
    """真浏览器驱动：在**同一个标签页**里顺着导航（不新开一堆标签）。

    返回的 `driver(offer_id)` 给页面返回体；测试可以注入假驱动，
    **不必起浏览器**。
    """
    from app.services.listing_browser import cdp

    tabs = page_tabs(port)
    if not tabs:
        raise RuntimeError("CDP 上没有页面 —— 浏览器没起？")
    session = cdp.CdpSession(tabs[0]["webSocketDebuggerUrl"], timeout=45.0)

    def driver(offer_id: str) -> dict:
        session.send("Page.navigate",
                     {"url": f"https://detail.1688.com/offer/{offer_id}.html"})
        deadline = time.time() + wait
        context_seen_at: float | None = None
        payload: dict = {}
        while time.time() < deadline:
            time.sleep(1.5)
            try:
                raw = session.evaluate(EXTRACT_JS)
                payload = json.loads(raw) if isinstance(raw, str) else raw
            except Exception as error:  # noqa: BLE001 页面没就绪是常态，继续等
                payload = {"error": f"{type(error).__name__}: {str(error)[:60]}"}
                continue
            if offer_id not in str(payload.get("href") or ""):
                continue
            if payload.get("isCaptcha"):
                break
            if payload.get("hasContext"):
                if context_seen_at is None:
                    context_seen_at = time.time()
                # ★ 详情描述（`offer_details.content`）比 context 晚到 ——
                #   多等一小会儿再定「详情图数」；等不到就给 null（不知道），**不给 0**。
                if payload.get("detailLoaded") or time.time() - context_seen_at > 10:
                    break
        return payload

    return driver


def capture_offers(
    offer_ids: Sequence[str],
    *,
    driver: Callable[[str], dict],
    gap: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    on_item: Callable[[int, int, PageCapture], None] | None = None,
) -> CaptureResult:
    """按顺序读，**撞到验证码立刻停且不重试**。

    ★ 为什么停下来而不是跳过继续：验证码是**整条通道**的状态，不是这一件的问题。
    继续打只会让情况更糟，而且会掩盖「需要人」这个事实。
    """
    result = CaptureResult(requested=list(offer_ids))
    for index, offer_id in enumerate(offer_ids, 1):
        payload = driver(offer_id)
        kind = classify(payload)
        capture = PageCapture(offer_id=offer_id, kind=kind,
                              href=str(payload.get("href") or "")[:120])
        if kind == "ok":
            capture.facts = facts_from_payload(payload)
            if capture.facts is None:
                capture.kind = "other"
                capture.note = "页面有 context 但取不到 facts —— 页面结构可能变了"
            else:
                result.captured[offer_id] = capture.facts
        result.captures.append(capture)
        if on_item is not None:
            on_item(index, len(offer_ids), capture)
        if capture.kind != "ok":
            result.blocked_offer_id = offer_id
            result.blocked_reason = capture.kind
            break
        if index < len(offer_ids):
            sleep(gap)
    if result.blocked_reason == "captcha":
        result.notes.append(
            "撞到滑块验证码 → 需要人过一下（`NEEDS_HUMAN`，**不是失败**）。"
            "过完之后再跑一次即可，已读到的那些已经写回档案了。"
        )
    elif result.blocked_reason == "other":
        result.notes.append(
            f"{result.blocked_offer_id} 既没数据也不是验证码 —— 可能是打回页或页面改版，"
            "要人看一眼那一页现在长什么样。"
        )
    return result


def to_detail(offer_id: str, facts: PageFacts) -> OfferDetail:
    """页面事实 → `OfferDetail`（**与官方接口那条路同一个类型**，写回只有一份实现）。

    标题 / 价格 / 店铺这些**不从这里取** —— 页面上的标题是页面渲染的，
    官方接口那条路已经有更干净的版本。**两条路各取所长，不互相覆盖。**
    """
    return OfferDetail(offer_id=offer_id, source="page", page=facts)


# ---------------------------------------------------------------- 与档案对接

@dataclass
class PageRefreshReceipt:
    plan: archive.RefreshPlan
    stats: archive.DetailRefreshStats
    capture: CaptureResult

    @property
    def needs_human(self) -> bool:
        return self.capture.needs_human

    def summary(self) -> str:
        parts = [f"连读 {len(self.capture.captured)}/{len(self.capture.requested)} 件成功"]
        if self.capture.blocked_offer_id:
            parts.append(f"在 {self.capture.blocked_offer_id} 停下（{self.capture.blocked_reason}）")
        parts.append(self.stats.summary())
        return "；".join(parts)


def refresh_from_pages(
    *,
    industry: str,
    db_path: str | Path,
    budget: int = 50,
    driver: Callable[[str], dict] | None = None,
    gap: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    on_item: Callable[[int, int, PageCapture], None] | None = None,
    conn: Any | None = None,
) -> PageRefreshReceipt:
    """**补录**：队列挑最久没看的 K 条（复用 1.10），读页面，写回档案（复用同一份映射）。

    `driver` 可注入 —— 测试不用起浏览器。
    """
    own = conn is None
    connection = conn or archive.open_archive(db_path)
    try:
        candidates = archive.detail_candidates(connection, industry=industry)
        plan = archive.plan_detail_refresh(candidates, budget=budget)
        if not plan.selected:
            empty = CaptureResult(requested=[])
            return PageRefreshReceipt(
                plan=plan, capture=empty,
                stats=archive.DetailRefreshStats(requested=0),
            )
        # 只对真页面才用浏览器；否则调用方会以为「没配驱动」是 bug
        active = driver
        if active is None:
            raise RuntimeError("必须给 driver（生产用 make_browser_driver(port)，测试用假驱动）")
        capture = capture_offers(plan.selected, driver=active, gap=gap,
                                 sleep=sleep, on_item=on_item)
        details = {oid: to_detail(oid, facts) for oid, facts in capture.captured.items()}
        stats = (
            archive.apply_detail_refresh(
                connection, details, industry=industry,
                at=time.strftime("%Y-%m-%dT%H:%M:%S"),
            )
            if details
            else archive.DetailRefreshStats()
        )
        return PageRefreshReceipt(plan=plan, stats=stats, capture=capture)
    finally:
        if own:
            connection.close()


def render_receipt(receipt: PageRefreshReceipt) -> str:
    """终端里给人看的一页。真正的交付物是报告，这里用于跑完当场自查。"""
    lines: list[str] = []
    add = lines.append
    plan, stats, capture = receipt.plan, receipt.stats, receipt.capture
    add(f"档案里 {plan.total} 条，其中 {plan.ever_fetched} 条看过详情")
    add(f"这次挑 {len(plan.selected)} 条（平台说变过的 {plan.urgent_changed} / "
        f"没取过 {plan.never_fetched} / 最久的 {plan.stalest}），轮不到 {plan.deferred} 条")
    if plan.oldest_fetched_at:
        add(f"★ 最旧的一条是 {plan.oldest_fetched_at} 看的（最新 {plan.newest_fetched_at}）")
    add("")
    add(f"页面路：连读成功 {len(capture.captured)} 件"
        + (f"，在 {capture.blocked_offer_id} 停下（{capture.blocked_reason}）"
           if capture.blocked_offer_id else ""))
    add(stats.summary())
    for note in capture.notes:
        add(f"⚠️ {note}")
    return "\n".join(lines)


# ---------------------------------------------------------------- CLI

def _default_db() -> Path:
    """和采集那边**同一个档案库文件** —— 两条路写的是同一张表。

    ★ 必须取采集器的绝对路径，**不能用相对的 `Path("data/storage")`**：
    相对路径跟着当前工作目录走，从别处一跑就会**再建一个档案库** ——
    而症状是「报告里那些字段一半有一半没有」，不报错。
    """
    from app.services.collector import api_collect

    return api_collect.DEFAULT_OUT_DIR / archive.ARCHIVE_FILENAME


def _default_budget_path() -> Path:
    """预算台账。**和证据文件放同一个目录** —— 它记的是「这条通道今天用了多少」。"""
    from app.services.collector import api_collect

    return api_collect.DEFAULT_OUT_DIR / detail_budget.BUDGET_FILENAME


def main(argv: list[str]) -> int:
    from app.services.collector import client_browser

    parser = argparse.ArgumentParser(
        description="商品详情页补录（路 B）：人过一次滑块之后，批量补 page_* 那几栏")
    parser.add_argument("--industry", required=True, help="行业包 slug（档案按行业分行）")
    parser.add_argument("--budget", type=int, default=0,
                        help="这次最多读几条。**默认 0 = 按台账** —— 台账按自然日累计、"
                             "撞一次线降一档（见 detail_budget）。它不是「一次过门能读多少」："
                             "那个数只测过一次，而且 50 是主动停的地方、不是被拦的地方")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--gap", type=float, default=5.0, help="每件之间的间隔秒数")
    parser.add_argument("--db", default="")
    parser.add_argument("--dry-run", action="store_true",
                        help="只出清单：不动浏览器、也不写库")
    args = parser.parse_args(argv[1:])

    port = args.port or client_browser.DEFAULT_CDP_PORT
    db = Path(args.db) if args.db else _default_db()
    budget_path = _default_budget_path()

    state = detail_budget.load_state(budget_path)
    want = args.budget if args.budget > 0 else detail_budget.TIERS[0]
    verdict = detail_budget.plan_allowance(state, want)

    if args.dry_run:
        # ★ 用只读打开：dry-run 不该顺手把档案库建出来
        connection = archive.open_archive_readonly(db)
        if connection is None:
            print(f"❌ 没有档案库：{db} —— 先跑一次采集并导入")
            return 2
        try:
            plan = archive.plan_detail_refresh(
                archive.detail_candidates(connection, industry=args.industry),
                budget=verdict.allow,
            )
        finally:
            connection.close()
        print("将要做的事：")
        print(f"  行业包   : {args.industry}")
        print(f"  档案库   : {db}")
        print(f"  台账     : {detail_budget.describe(state)}")
        if state.load_warning:
            print(f"  ⚠️ 台账   : {state.load_warning}")
        if not verdict.ok:
            print(f"  ⛔ 不给额度: {verdict.note}")
            return 4
        print(f"  额度     : {verdict.note}")
        print(f"  这次挑   : {len(plan.selected)} 条"
              f"（插队 {plan.urgent_changed} / 没取过 {plan.never_fetched} / 最久 {plan.stalest}）")
        print(f"  轮不到   : {plan.deferred} 条")
        print(f"  怎么读   : 真 Chrome（端口 {port}），每件隔 {args.gap}s")
        print(f"  预计耗时 : ≥ {len(plan.selected) * (args.gap + 8.7):.0f}s（按实测 8.7s/件）")
        print()
        print("  会写的列 : `page_*` 那 21 列 + `detail_fetched_at`")
        print("            （**不动 L1 的列、不重算 `content_hash`**）")
        print("  撞到滑块 : **立刻停**并记 `NEEDS_HUMAN`（不是失败），已读到的照样写回")
        return 0

    if not verdict.ok:
        print(f"⛔ 不给额度：{verdict.note}")
        print(f"台账：{detail_budget.describe(state)}")
        detail_budget.save_state(budget_path, state)
        return 4

    driver = make_browser_driver(port)

    def on_item(index: int, total: int, capture: PageCapture) -> None:
        mark = {"ok": "✅", "captcha": "🚧", "other": "❓"}[capture.kind]
        extra = ""
        if capture.facts is not None:
            f = capture.facts
            extra = (f" 起订量={f.begin_num}"
                     f" 发货={f.delivery_limit_text or '（空）'}"
                     f" 主图={f.main_image_count} 详情图={f.detail_image_count}")
        print(f"  {mark} 第 {index}/{total} 件 {capture.offer_id}{extra}", flush=True)

    print(f"台账：{detail_budget.describe(state)}")
    if state.load_warning:
        print(f"⚠️ {state.load_warning}")
    print(f"→ {verdict.note}")
    print(f"→ 开始读页面（端口 {port}，每件隔 {args.gap}s）…")
    receipt = refresh_from_pages(
        industry=args.industry, db_path=db, budget=verdict.allow,
        driver=driver, gap=args.gap, on_item=on_item,
    )

    # ---- 记账（跑完才算，中途被杀就不算账 —— 宁可下次更保守）----------------
    loads = len(receipt.capture.captured)
    if loads:
        detail_budget.note_loads(state, loads)
    if receipt.capture.blocked_offer_id:
        detail_budget.note_block(
            state,
            kind=receipt.capture.blocked_reason or "other",
            offer_id=receipt.capture.blocked_offer_id,
        )
    detail_budget.save_state(budget_path, state)

    print()
    print(render_receipt(receipt))
    print()
    print(f"台账（跑完）：{detail_budget.describe(state)}")
    print()
    if receipt.needs_human:
        print("⛔ 需要人过一次滑块 —— 过完之后**先用 `--budget 1` 或探测脚本探一件**确认通道通了，"
              "再跑批量（台账会挡住直接批量重来）。已读到的那几条已经写回档案了。")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
