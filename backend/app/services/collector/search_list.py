"""L1 列表层采集：从站内搜索结果页取前排商品卡片。

**定位（这句话决定后面所有写法）**
这不是爬虫，是**在一个已登录的真人浏览器里、像人一样慢速浏览**。
我们约束的不是"能不能拿到"，而是"像不像人"。

**这一层为什么先做**
一页结果就有 30+ 条：标题、价格区间、起订量、成交笔数、店铺名与年限、实力商家标、
主图缩略、商品链接。性价比最高的一层；详情页（L2）是逐条访问、风控压力最大的一层，
必须等边界量出来之后再写。

**哪些是纯的、哪些必须真机**

* `parse_cards()` 是**纯函数** —— 它把页面抽出来的原始字典归一成 `ProductCard`。
  字段读不到就记 `None`（**不许编值**），解析不出来的单独计数。
  这一段可以在单测里跑，判据是"同输入同输出 + 缺字段不编"。
* `EXTRACT_JS` / `PROBE_JS` 是页面内脚本，**没法在单测里验**（要真页面）。
* `run_plan()` 那一层要真浏览器。**所以它不会在"选择器还没确认"时就跑起来 ——
  见 `require_confirmed()`。** 猜一个选择器去点，比不跑更坏：它可能点到别的东西，
  而风控现场不可逆。

**已知的坑（这个仓库踩过，别再踩）**
* 键盘输入要用 `Input.dispatchKeyEvent`；`Input.dispatchMouseEvent` 在这个项目里**静默不生效**。
* 滚动用 `Runtime.evaluate` 里的 `scrollIntoView`，不要用 Input 滚轮。
* `evaluate` 里不许写 `location.reload()`（会造成假超时），要刷新用 `Page.reload`。
* **不要按下标定位元素**（重渲染会打歪），按上层文案定位。
* 页面混着两套设计系统（Next 与 Ant Design），读选项时两套都要认。
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field

from app.services.collector.gate import CollectorGate, Decision
from app.services.collector.gate import StopReason
from app.services.collector.store import BatchStore, utc_now_iso
from app.services.listing_browser.drivers import RiskControlDetected, RiskWatchdog

# ---------------------------------------------------------------------------
# 站点入口与选择器 —— **尚未在真机上确认，所以默认关闭**
# ---------------------------------------------------------------------------
# 这些值不能靠猜。1688 的首页搜索框与结果卡片结构必须**在真页面上读一次**拿到，
# 做法见 scripts/collector_probe_search_page.py（只读，不点任何东西）。
# 确认之后把值填进来、把 CONFIRMED 改成 True，并在这里写上是哪一天在哪张页面上确认的。
SEARCH_HOME_URL = "https://www.1688.com/"
SEARCH_BOX_FINDER = ""      # 例：'input[name="keywords"]'
RESULT_CARD_SELECTOR = ""   # 例：'div[class*="offer-list"] div[class*="offer"]'
SEARCH_CONFIRMED = False
SEARCH_CONFIRMED_ON = ""    # 例："2026-09-17，首页 + 搜索结果页（关键词：食品类包装盒）"


class CollectorNotReady(RuntimeError):
    """采集还没准备好跑 —— 缺的不是代码，是**没在真页面上确认过的东西**。

    单独成一类异常的原因：它不是"执行失败"，重跑一百次也一样。
    报成失败会让人以为写错了代码，而真正该做的是先去跑探针。
    """


def require_confirmed() -> None:
    """没确认过就**不许跑**。

    猜一个选择器去点，比不跑更坏：它可能点到别的东西（比如某个提交按钮），
    而风控现场不可逆 —— 不像草稿写错了还能删。
    """
    missing = [
        name for name, value in (
            ("SEARCH_BOX_FINDER", SEARCH_BOX_FINDER),
            ("RESULT_CARD_SELECTOR", RESULT_CARD_SELECTOR),
        ) if not value
    ]
    if missing or not SEARCH_CONFIRMED:
        raise CollectorNotReady(
            "列表层采集还没准备好："
            + (f"缺 {'、'.join(missing)}；" if missing else "")
            + ("尚未在真页面上确认（SEARCH_CONFIRMED=False）。" if not SEARCH_CONFIRMED else "")
            + "先跑 scripts/collector_probe_search_page.py 把页面结构读出来（只读、不点任何东西），"
            "把值填进 search_list.py 并写明确认日期。"
        )


# ---------------------------------------------------------------------------
# 页面内脚本
# ---------------------------------------------------------------------------
# 探针：只读页面结构，**不点、不滚、不改**。它的产物是给人看的候选选择器。
PROBE_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const seen = new Map();
  for (const el of document.querySelectorAll('input')) {
    const key = el.tagName + '|' + (el.type || '') + '|' + (el.name || '') + '|' + (el.placeholder || '');
    if (!seen.has(key) && !seen.has(key)) {
      seen.set(key, {
        tag: el.tagName, type: el.type || '', name: el.name || '',
        id: el.id || '', cls: String(el.className || '').slice(0, 120),
        placeholder: norm(el.placeholder || ''),
      });
    }
  }
  return {
    href: String(location.href || '').slice(0, 300),
    title: String(document.title || '').slice(0, 120),
    inputs: Array.from(seen.values()).slice(0, 40),
    shadows: document.querySelectorAll('*').length,
  };
})()
"""

# 抽取：按**已确认的**选择器取卡片。字段读不到就返回 null —— 不编。
EXTRACT_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const cards = Array.from(document.querySelectorAll(%(card_selector)s));
  return cards.map((card, index) => {
    const pick = (selector) => {
      if (!selector) return '';
      const el = card.querySelector(selector);
      return el ? norm(el.textContent || el.getAttribute('alt') || '') : '';
    };
    const link = card.querySelector('a[href]');
    const img = card.querySelector('img');
    return {
      position: index + 1,
      title: norm(card.getAttribute('title') || pick('[class*="title"]')),
      price: pick('[class*="price"]'),
      moq: pick('[class*="moq"], [class*="min-order"]'),
      sold: pick('[class*="sold"], [class*="trade"]'),
      shop: pick('[class*="company"], [class*="shop"]'),
      image: img ? norm(img.getAttribute('src') || img.getAttribute('data-src') || '') : null,
      url: link ? String(link.getAttribute('href') || '') : null,
      raw_text: norm(card.textContent || '').slice(0, 400),
    };
  }).filter(c => c.url || c.title);
})()
"""


# ---------------------------------------------------------------------------
# 归一化（纯函数）
# ---------------------------------------------------------------------------

class ProductCard(BaseModel):
    """一条列表层卡片。**读不到的字段一律 None，不许填推测值。**

    位置是这里最要紧的字段：后面所有"前排 vs 后排"的统计都靠它。
    所以即使别的字段全读不到，只要 URL 在，这条也要留下来（记进 missing 里说明缺什么）。
    """

    batch_id: str
    keyword: str
    category_leaf: str
    position: int
    collected_at: str
    title: str | None = None
    price_text: str | None = None
    price_low: Decimal | None = None
    price_high: Decimal | None = None
    moq_text: str | None = None
    moq: int | None = None
    sold_text: str | None = None
    shop_name: str | None = None
    shop_years: int | None = None
    is_strength_shop: bool = False
    image_url: str | None = None
    offer_url: str
    offer_id: str | None = None
    missing: list[str] = Field(default_factory=list)
    unparsed: list[str] = Field(default_factory=list)


class CardParseResult(BaseModel):
    cards: list[ProductCard] = Field(default_factory=list)
    dropped: list[dict[str, str]] = Field(default_factory=list)
    missing_counts: dict[str, int] = Field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.cards)


# 价格形如「¥2.80 - 3.50」「￥2.8起批」「2.80~3.50」。只认数字，认不出就不填。
_PRICE_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_OFFER_ID = re.compile(r"/(?:offer|selloffer)/(\d+)\.html")
_YEARS = re.compile(r"(\d+)\s*年")
_MOQ = re.compile(r"(\d+)")


def _decimal(text: str) -> Decimal | None:
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def parse_price(text: str | None) -> tuple[Decimal | None, Decimal | None, bool]:
    """把价格文本拆成 (低, 高, 解析成功)。

    平台自己会把 `2.80` 归一成 `2.8`，所以比对一律走十进制而不是字符串。
    认不出来就返回 (None, None, False) —— **绝不用 0 或猜测值顶替**，
    那会让下游"价格带"统计里混进一个假的零点。
    """
    if not text:
        return None, None, False
    numbers = _PRICE_NUMBER.findall(text.replace(",", ""))
    if not numbers:
        return None, None, False
    values = [v for v in (_decimal(n) for n in numbers) if v is not None]
    if not values:
        return None, None, False
    return min(values), max(values), True


def parse_moq(text: str | None) -> tuple[int | None, bool]:
    if not text:
        return None, False
    match = _MOQ.search(text.replace(",", ""))
    if not match:
        return None, False
    try:
        return int(match.group(1)), True
    except ValueError:
        return None, False


def parse_years(text: str | None) -> int | None:
    if not text:
        return None
    match = _YEARS.search(text)
    return int(match.group(1)) if match else None


def offer_id_of(url: str | None) -> str | None:
    if not url:
        return None
    match = _OFFER_ID.search(url)
    return match.group(1) if match else None


def parse_cards(
    raw_cards: list[dict[str, Any]],
    *,
    batch_id: str,
    keyword: str,
    category_leaf: str,
    collected_at: str | None = None,
) -> CardParseResult:
    """把页面抽出的原始字典归一成 `ProductCard`。**纯函数**：同输入同输出。

    两种"丢"要分开记，因为处理方式不同：
      * **丢弃**（`dropped`）：这条根本没法用（没有链接）。位置会因此断号，要能解释得出来。
      * **缺失**（`missing`）：这条能用，但某个字段没读到。下游统计按字段算覆盖率时
        用的正是这个 —— 它必须可见，否则"27/30 标了工艺"里的 30 会是假的。
    """
    moment = collected_at or utc_now_iso()
    cards: list[ProductCard] = []
    dropped: list[dict[str, str]] = []
    missing_counts: dict[str, int] = {}
    seen_ids: set[str] = set()

    for index, raw in enumerate(raw_cards or []):
        if not isinstance(raw, dict):
            dropped.append({"position": str(index + 1), "reason": "不是字典"})
            continue
        url = str(raw.get("url") or "").strip()
        if not url.startswith("http"):
            dropped.append({
                "position": str(index + 1),
                "reason": f"没有可用的商品链接（读到的是 {url[:60]!r}）",
            })
            continue
        offer_id = offer_id_of(url)
        if offer_id and offer_id in seen_ids:
            dropped.append({
                "position": str(index + 1),
                "reason": f"同一条商品重复出现（offer_id={offer_id}）",
            })
            continue
        if offer_id:
            seen_ids.add(offer_id)

        position = raw.get("position")
        try:
            position = int(position)
        except (TypeError, ValueError):
            position = index + 1

        def text_of(key: str) -> str | None:
            value = raw.get(key)
            if value is None:
                return None
            cleaned = str(value).strip()
            return cleaned or None

        missing: list[str] = []
        unparsed: list[str] = []

        title = text_of("title")
        if not title:
            missing.append("title")

        price_text = text_of("price")
        price_low, price_high, price_ok = parse_price(price_text)
        if not price_text:
            missing.append("price")
        elif not price_ok:
            unparsed.append("price")

        moq_text = text_of("moq")
        moq, moq_ok = parse_moq(moq_text)
        if not moq_text:
            missing.append("moq")
        elif not moq_ok:
            unparsed.append("moq")

        sold_text = text_of("sold")
        if not sold_text:
            missing.append("sold")

        shop_name = text_of("shop")
        if not shop_name:
            missing.append("shop")

        shop_years = parse_years(shop_name)
        image_url = text_of("image")
        if not image_url:
            missing.append("image")

        for field in missing:
            missing_counts[field] = missing_counts.get(field, 0) + 1

        cards.append(ProductCard(
            batch_id=batch_id,
            keyword=keyword,
            category_leaf=category_leaf,
            position=position,
            collected_at=moment,
            title=title,
            price_text=price_text,
            price_low=price_low,
            price_high=price_high,
            moq_text=moq_text,
            moq=moq,
            sold_text=sold_text,
            shop_name=shop_name,
            shop_years=shop_years,
            is_strength_shop=bool(raw.get("strength")),
            image_url=image_url,
            offer_url=url,
            offer_id=offer_id,
            missing=missing,
            unparsed=unparsed,
        ))

    return CardParseResult(cards=cards, dropped=dropped, missing_counts=missing_counts)


# ---------------------------------------------------------------------------
# 编排（需要真浏览器，**未真机验证**）
# ---------------------------------------------------------------------------

def run_plan(plan, *, session, gate: CollectorGate, store_root, watchdog: RiskWatchdog | None = None,
             opened_at: str | None = None) -> dict:
    """跑一个检索计划。

    **这是薄薄的一层，而且未在真机上跑过。** 它把三件事串起来：
    闸门决定不决定取（`gate`）、风控看门狗（`watchdog`）、落盘（`BatchStore`）。
    真正跟页面打交道的那两句（输入关键词、读卡片）依赖尚未确认的选择器，
    所以入口处有 `require_confirmed()` 挡着。

    风控一命中，`gate.guard()` 会把 `RiskControlDetected` 原样抛出去 ——
    调用方（service 层）照既有约定记 `NEEDS_HUMAN`、保留标签页、留证据截图。
    """
    require_confirmed()
    watcher = watchdog or RiskWatchdog()
    summary: dict[str, Any] = {"targets": [], "cards": 0, "batches": []}

    for target in plan.targets:
        batch_id = f"{opened_at or utc_now_iso()}-{target.word}"
        store = BatchStore(store_root, _slug(batch_id))
        store.write_meta({
            "batch_id": store.batch_id,
            "keyword": target.word,
            "category_path": target.category_path,
            "category_leaf": target.category_leaf,
            "closes_loop": target.closes_loop,
            "samples_planned": target.samples,
            "pack_version": plan.pack_version,
            "opened_at": opened_at or utc_now_iso(),
        })
        collected = 0
        with gate.guard():
            while True:
                decision = gate.before_each()
                if decision is not Decision.GO:
                    break
                watcher.inspect(session)
                raw_cards = session.evaluate(EXTRACT_JS % {"card_selector": RESULT_CARD_SELECTOR})
                parsed = parse_cards(
                    raw_cards if isinstance(raw_cards, list) else [],
                    batch_id=store.batch_id,
                    keyword=target.word,
                    category_leaf=target.category_leaf,
                )
                if not parsed.ok:
                    break
                store.append_cards([c.model_dump(mode="json") for c in parsed.cards])
                collected += len(parsed.cards)
                if collected >= target.samples:
                    break

        report = gate.finish(reason=StopReason.QUOTA if collected >= target.samples
                             else StopReason.FINISHED)
        store.write_meta({**store.read_meta(), "gate": report.as_dict(),
                          "cards_collected": collected})
        summary["targets"].append({
            "keyword": target.word, "batch_id": store.batch_id, "cards": collected,
        })
        summary["cards"] += collected
        summary["batches"].append(store.batch_id)

    return summary


def _slug(text: str) -> str:
    return "".join(ch for ch in text if ch not in '\\/:*?"<>|').strip()[:60]


__all__ = [
    "CollectorNotReady",
    "Decision",
    "EXTRACT_JS",
    "PROBE_JS",
    "ProductCard",
    "RiskControlDetected",
    "SEARCH_CONFIRMED",
    "parse_cards",
    "parse_moq",
    "parse_price",
    "parse_years",
    "offer_id_of",
    "require_confirmed",
    "run_plan",
]
