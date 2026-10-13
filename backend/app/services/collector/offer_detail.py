"""L2 详情层：把「一件商品的详情」解析成结构化字段。

## 为什么需要这一层

L1（`searchoffer`）只给列表页级别的东西：价格、30 天销量、好评率、复购率、铺货数、类目、上架时间。
**「店铺是谁、开了多久」这一栏它完全没有** —— 而那正是「同行信息表」里被标成"还没有"的一栏。

L2 走**同一条官方通道的另一个端点**：`workflow(code="offer_detail")`。
所以它同样**不经过被 `cloud_ip_bl` 拦的买家前台，也不碰客户账号**。

## ★ 返回体不是结构化字段，是一段 Markdown 文本

实测（2026-09-17）：每件商品回一段 `all_info` 文本，形如

```
# 商品ID
1032142920813
# 商品标题
一次性餐盒食品级饭盒碗筷…
# 商品价格
3.2元
# 商品类目
|类目级别|类目名称|
|--|--|
|一级类目|包装|
...
# 商品SKU属性
|属性名|属性值|
...
# 商家信息
|属性名|属性值|
|商家名称|温州忆北食品|
|公司成立年份|2016|
...
```

所以这一层的工作是**解析文本**，这带来两条必须守住的东西：

### ① 它必须**可复现**，否则不能当字段来源

实测：同一件商品连查两次，`all_info` **逐字一致** → 是模板渲染，不是现生成的。
（要是它每次措辞都变，那就只能当"一次快照"，不能拿来对两家做对比 ——
因为差异里会混进它自己的措辞漂移。）
**新增字段前先验这一条**，验法见 `tests/test_offer_detail.py::test_two_calls_are_byte_identical` 的思路。

### ② 解析出来的东西，**每一栏都要能回答"从哪来"**

所以 `OfferDetail` 保留 `raw_sections`（每个小节的原文）与 `raw_text`（整段原文）——
报告里任何一句断言都能顺着它回到原文。**没有这一条，"店铺成立 2016"就是个孤立的数**。

## ★ 六个小节里，到底给了什么（实测 25/25 覆盖）

| 小节 | 覆盖 | 内容 |
|---|---|---|
| 商品ID / 商品标题 / 商品价格 | 25/25 | 与 L1 交叉校验用 |
| 商品类目 | 25/25 | 一级/二级/三级 —— **与 L1 的 `categoryListName` 25/25 一致** |
| 商品SKU属性 | 25/25 | 属性名→属性值（实测都是「规格型号」，值里带尺寸与包装数量） |
| 商家信息 | 25/25 | 商家名称 / 公司名称 / **公司成立年份** / 注册城市 / 经营模式 / 是否实力商家 / 工厂类型(10/25) / 地址(23/25) |

**⚠️ 仍然拿不到的**（这一层也没有，别指望它）：
**起订量（起批量）/ 阶梯价 / 主图数 / 详情图数 / 发货时效**。
这五样在返回体里连线索都没有 —— 报告里必须继续如实列为"还没有"，
**不许拿一个相近的字段顶上**（比如把 SKU 值里的"10套"当成起订量：那不是起订量，
是包装规格，把两者混起来特别像对的）。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from app.services.collector import ai_shopkeeper as ask

# 一次请求塞几件商品。实测一次给 25 件也能全部返回，但**故意小于上限**：
# 一次塞满的代价是"一个请求坏了就丢掉一整批"，而且进度只有两档（开始/结束）。
# 采集是长任务，人需要看得见它在动 —— 见 `on_chunk`。
DEFAULT_CHUNK = 8

# 块与块之间的间隔。**不是绕风控**（官方接口按 QPS 管），是不给对方添瞬时压力。
DEFAULT_CHUNK_INTERVAL = 1.5

SECTION_OFFER_ID = "商品ID"
SECTION_TITLE = "商品标题"
SECTION_PRICE = "商品价格"
SECTION_CATEGORY = "商品类目"
SECTION_SKU = "商品SKU属性"
SECTION_MERCHANT = "商家信息"

# 小节名 → 报告里怎么说。**别在展示层再写一遍中文字面量** —— 两个地方各写一份，
# 改了一处就会对不上，而且不报错。
CATEGORY_LEVELS = ("一级类目", "二级类目", "三级类目")


@dataclass(frozen=True)
class Merchant:
    """商家（同行）信息。**每个字段都可能没有** —— 缺就留 `None`，不猜、不填占位值。"""

    name: str = ""
    """店铺名（`商家名称`）。"""
    company: str = ""
    """公司全名（`公司名称`）。"""
    city: str = ""
    business_mode: str = ""
    """`经营模式`，实测取值：`生产加工`。"""
    factory_type: str = ""
    """`工厂类型`，实测取值：`普通工厂`。**只有 10/25 件有** —— 缺就是缺。"""
    address: str = ""
    is_strength: str = ""
    """`是否实力商家`，实测取值：`是` / `否`。**保留原文，别转 bool** ——
    原文里还有别的可能值，转 bool 会把没见过的值悄悄变成 False。"""
    founded_year: int | None = None
    """`公司成立年份`。**是"公司"成立年份，不是"店铺"开通年份** —— 报告里要写清，
    两者在中国电商语境里经常不是一回事（公司先成立、后来才开店）。"""

    def years_until(self, reference_year: int) -> int | None:
        """距 `reference_year`（含）多少年。**必须显式传参考年**，不读系统时钟。

        理由和 `render_batch_html(generated_at=...)` 一样：
        报告要能逐字复现，就不能有一处偷偷读"现在" —— 否则同一份数据今天导和明天导不一样，
        而差异只有一个数字，极难发现。
        """
        if self.founded_year is None:
            return None
        span = reference_year - self.founded_year
        return span if span >= 0 else None


@dataclass
class PageFacts:
    """**商品详情页**里拿到、官方接口给不了的那几栏（2026-09-18 实测打通）。

    ## 来源与前提（两条，别丢）
    * 必须**真 Chrome** —— 裸 HTTP 客户端只会拿到「打回首页」页。
    * 门是**人过一次滑块**；实测过一次之后能连读 **50 条**（没摸到上限）。
      ★ 铁律：**滑块永不自动化**，遇到就记 `NEEDS_HUMAN`。

    ## ★ 它是**页面内部对象，不是接口契约**
    平台改版就可能变。所以**每个字段都可能没有** —— 缺就是 `None` / `""`，
    **绝不猜、绝不拿相近字段顶**。取不到要如实报「读不到」。
    """

    # ── 起订量 / 可订购 / 已售 / 混批 / 阶梯价
    begin_num: int | None = None
    """`orderParamModel.orderParam.beginNum` —— **起订量**。实测 44 件里 `1` 有 39 件、`2` 有 5 件。"""
    can_booked_amount: int | None = None
    """可订购量。⚠️ 是**平台侧的数**，不是库存承诺。"""
    saled_count: int | None = None
    """`saledCount`（页面口径的已售）。"""
    support_mix: bool | None = None
    """是否支持混批。**实测有商品整块 `mixParam` 就是 `None`** → 那就是 `None`，别补。"""
    mix_num: int | None = None
    mix_amount: int | None = None
    mix_begin: int | None = None
    sku_price_type: str = ""
    sku_range_prices: list[dict[str, Any]] = field(default_factory=list)
    """`skuParam.skuRangePrices` 原文（`[{price, beginAmount}, ...]`）。**不拆成列** ——
    它会变长，拆了就多一行出来，而"多一行"不会报错。"""

    # ── 发货时效 / 发货地 / 起发量
    delivery_limit_text: str = ""
    """`shippingServices.fields.deliveryLimitText` —— **发货时效**。
    实测三种形态都出现过：`承诺48小时发货` / `预计6小时发货，承诺48小时发货` / **空**。"""
    delivery_limit_day: int | None = None
    delivery_location: str = ""
    start_amount: int | None = None
    unit: str = ""
    unit_weight: float | None = None

    # ── 图
    main_image_count: int | None = None
    """`gallery.fields.mainImage` 的条数（主图）。"""
    offer_img_count: int | None = None
    """`gallery.fields.offerImgList` 的条数。"""
    has_video: bool | None = None
    detail_image_count: int | None = None
    """**详情图数** —— 从 `window.offer_details.content`（详情描述 HTML）里数 `<img>`。
    ★ 注意：`offer_details` 只有 `content` 一个键，**但它不是空壳**，详情描述就在里面。"""
    detail_url: str = ""

    # ── 其它顺带拿到的
    leaf_category_id: str = ""
    sale_num: str = ""
    sale_count_date: str = ""
    page_company: str = ""
    """页面上的公司名（`productTitle.fields.shopInfo.companyName`）——
    **与官方接口那条路的 `merchant.company` 互为对账**，不是替代。"""

    def any(self) -> bool:
        """有没有拿到任何一项 —— 全空说明这一页其实没读到（别当成"这家没有"）。"""
        for name in ("begin_num", "can_booked_amount", "delivery_limit_text",
                     "main_image_count", "detail_image_count", "detail_url"):
            value = getattr(self, name)
            if value not in (None, "", 0):
                return True
        return False


@dataclass
class OfferDetail:
    """一件商品的详情层解析结果。"""

    offer_id: str
    title: str = ""
    price_text: str = ""
    """`商品价格` 原文（如 `3.2元`）。"""
    price: float | None = None
    """解析成数字；解析不出来是 `None`（**不猜、不填 0**）。"""
    category_levels: list[str] = field(default_factory=list)
    """`['包装', '食品包装', '烘焙包装']`（按一级/二级/三级顺序，缺的层级不补空串）。"""
    sku: dict[str, str] = field(default_factory=dict)
    """属性名 → 值原文。实测都只有 `规格型号` 一项。"""
    merchant: Merchant | None = None
    """`商家信息` 小节**整节缺失**时是 `None` ——
    这与"商家信息存在但某个字段空着"是两件事，报告里要分开说。"""
    raw_sections: dict[str, str] = field(default_factory=dict)
    raw_text: str = ""
    source: str = "api"
    """这份详情是**哪条路**来的：`api`（官方 claw 接口）/ `page`（商品详情页）。
    ★ 写回时按它决定**这次真取过哪些列** —— 见 `archive.detail_owned_columns()`。"""
    page: PageFacts | None = None
    """**页面路**拿到的补充事实（起订量 / 阶梯价 / 混批 / 发货时效 / 图数）。
    官方接口那条路给 `None` —— 两条路共用一个类型，写回那条路就只有一份实现。"""

    @property
    def category_list_name(self) -> str:
        """和 L1 的 `categoryListName` **同样的形状**（`A > B > C`），便于对账。"""
        return " > ".join(self.category_levels)

    @property
    def shop_name(self) -> str:
        """报告里「店铺」那一栏。优先公司全名，退回店铺名。

        ★ 为什么优先公司全名：`商家名称` 实测是简称（「温州忆北食品」），
        用来核对"这是哪家公司"不够；`公司名称`（「温州市盒记食品有限公司」）才对得上工商。
        两个都留下来了，报告里用全名、`raw_sections` 里能查回简称。
        """
        if self.merchant is None:
            return ""
        return self.merchant.company or self.merchant.name


# ---------------------------------------------------------------- 解析（纯函数）

def _split_sections(text: str) -> dict[str, str]:
    """按 `# 小节名` 切段。返回 `{小节名: 正文}`（正文已 strip）。

    用 `^#` + 行首锚定，**不是为了好看** —— 属性值里会含 `#`（色号之类），
    不加锚定就会把一条属性值腰斩成两段，而结果看起来仍然"有内容"。
    """
    if not text:
        return {}
    parts = re.split(r"^#\s*(.+?)\s*$", text, flags=re.M)
    # 切完是 ['前导', 名1, 正文1, 名2, 正文2, ...]
    sections: dict[str, str] = {}
    for index in range(1, len(parts) - 1, 2):
        name = parts[index].strip()
        body = parts[index + 1].strip()
        if name:
            # 同名小节出现两次时**后面的覆盖前面的**（实测没出现过；写清是为了不静默丢）
            sections[name] = body
    return sections


def _parse_table(body: str) -> list[tuple[str, str]]:
    """把 markdown 表格解析成 `[(键, 值)]`。

    只认 `|a|b|` 形状、跳过 `|--|--|` 分隔行与表头。
    **表头不靠"是不是第一行"判断** —— 靠白名单（`属性名` / `类目级别`），
    因为没有分隔行的表格也出现过（那时按第一行切就会把表头当数据）。
    """
    rows: list[tuple[str, str]] = []
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        key, value = cells[0], cells[1]
        if not key or set(key) <= {"-", " "}:
            continue
        if key in {"属性名", "类目级别"}:
            continue
        rows.append((key, value))
    return rows


def _parse_price(raw: Any) -> float | None:
    """`'3.2元'` → `3.2`；认不出返回 `None`（**不许退化成 0**）。"""
    text = str(raw or "").strip()
    if not text:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    if not match:
        return None
    try:
        value = float(match.group(0))
    except ValueError:  # pragma: no cover  正则已保证可转
        return None
    return value


def _parse_year(raw: Any) -> int | None:
    """`'2016'` → `2016`；`'--'` / `'未知'` / 空 → `None`。

    ★ 只认 4 位年份且在合理区间内的 —— 属性值里可能混 `'2016年成立'` 这种，
    取第一个 4 位数；但**不接"成立 20 年"这种相对表述**（那需要参考年，会引入时钟依赖）。
    """
    text = str(raw or "").strip()
    match = re.search(r"(1[89]\d{2}|20\d{2})", text)
    if not match:
        return None
    year = int(match.group(1))
    return year if 1900 <= year <= 2100 else None


def parse_all_info(text: str, *, offer_id: str = "") -> OfferDetail:
    """把一段 `all_info` 解析成 `OfferDetail`。**纯函数、不读时钟、可复现。**

    `offer_id` 给了就用它（接口的 key 是权威的），否则取文本里 `商品ID` 小节的值 ——
    这样单测可以直接喂文本，不用先编一个 id。
    """
    sections = _split_sections(text or "")
    detail = OfferDetail(offer_id=offer_id, raw_sections=sections, raw_text=text or "")

    detail.title = sections.get(SECTION_TITLE, "").strip()
    detail.price_text = sections.get(SECTION_PRICE, "").strip()
    detail.price = _parse_price(detail.price_text)

    category_rows = _parse_table(sections.get(SECTION_CATEGORY, ""))
    by_level = dict(category_rows)
    detail.category_levels = [
        by_level[level] for level in CATEGORY_LEVELS if by_level.get(level)
    ]

    detail.sku = dict(_parse_table(sections.get(SECTION_SKU, "")))

    if SECTION_MERCHANT in sections:
        raw_merchant = dict(_parse_table(sections[SECTION_MERCHANT]))
        detail.merchant = Merchant(
            name=raw_merchant.get("商家名称", ""),
            company=raw_merchant.get("公司名称", ""),
            city=raw_merchant.get("注册城市名称", ""),
            business_mode=raw_merchant.get("经营模式", ""),
            factory_type=raw_merchant.get("工厂类型", ""),
            address=raw_merchant.get("地址", ""),
            is_strength=raw_merchant.get("是否实力商家", ""),
            founded_year=_parse_year(raw_merchant.get("公司成立年份")),
        )

    if not detail.offer_id:
        detail.offer_id = sections.get(SECTION_OFFER_ID, "").strip()
    return detail


# ---------------------------------------------------------------- 抓取

@dataclass
class DetailResult:
    """一批商品的详情层结果。"""

    details: dict[str, OfferDetail] = field(default_factory=dict)
    requested: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    """**请求了但返回体里没有**的商品号 —— 必须报出来。
    悄悄少几件，报告上只会显示"这家没数据"，而实际是我们没拿到。"""
    failed_chunks: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def coverage(self) -> float | None:
        if not self.requested:
            return None
        return len(self.details) / len(self.requested)

    def get(self, offer_id: str) -> OfferDetail | None:
        return self.details.get(offer_id)


def _chunks(items: Sequence[str], size: int) -> list[list[str]]:
    return [list(items[i:i + size]) for i in range(0, len(items), size)]


def fetch_details(
    item_ids: Sequence[str],
    *,
    ak: str,
    chunk: int = DEFAULT_CHUNK,
    interval: float = DEFAULT_CHUNK_INTERVAL,
    call: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_chunk: Callable[[int, int, int], None] | None = None,
) -> DetailResult:
    """拉一批商品的详情。**单块失败不中断整体**（与 `collect_keyword` 同一取舍）。

    `call` / `sleep` / `on_chunk` 可注入 —— 测试里换掉就能毫秒级验证
    「一块坏了、其余仍然保留」这类行为。
    """
    wanted = [str(i) for i in item_ids if str(i or "").strip()]
    if not wanted:
        raise ValueError("item_ids 不能为空")
    if chunk < 1:
        raise ValueError("chunk 至少是 1")

    caller = call or ask.workflow
    # ★ `sleep or time.sleep`：**不能让"调用方显式传了 None"把默认值顶掉**。
    #   踩过一次：`add_details_to_file(sleep=None)` 一路传进来，
    #   于是这里拿到 None，跑到第二块就 `TypeError: 'NoneType' object is not callable` ——
    #   而且是**第一块成功之后**才炸，看起来像"网络问题"。
    #   这类兜底放在被调用方，比要求每个调用方都记得"别传 None"可靠。
    sleeper = sleep or time.sleep
    result = DetailResult(requested=list(wanted))
    groups = _chunks(wanted, chunk)

    for index, group in enumerate(groups):
        try:
            response = caller(
                "offer_detail", {"item_id": group}, ak=ak, timeout=60.0,
            )
            model = getattr(response, "model", None)
            biz = model.get("bizData") if isinstance(model, Mapping) else None
            if not isinstance(biz, Mapping):
                result.failed_chunks += 1
                result.notes.append(
                    f"第 {index + 1} 块返回体里没有 `bizData` —— 这一块的 "
                    f"{len(group)} 件商品没有详情"
                )
            else:
                for offer_id, node in biz.items():
                    text = node.get("all_info") if isinstance(node, Mapping) else None
                    if not isinstance(text, str) or not text.strip():
                        continue
                    result.details[str(offer_id)] = parse_all_info(
                        text, offer_id=str(offer_id),
                    )
        except Exception as error:  # noqa: BLE001  单块失败不影响其余块
            result.failed_chunks += 1
            result.notes.append(
                f"第 {index + 1} 块失败：{type(error).__name__}: {str(error)[:120]}"
            )
        if on_chunk is not None:
            on_chunk(index + 1, len(groups), len(result.details))
        if index < len(groups) - 1 and interval > 0:
            sleeper(interval)

    result.missing = [i for i in wanted if i not in result.details]
    if result.missing:
        result.notes.append(
            f"有 {len(result.missing)} 件商品没拿到详情（请求了 {len(wanted)} 件）—— "
            "报告里这几栏会空着。**那不是「这家没有」，是我们没拿到**"
        )
    if result.failed_chunks:
        result.notes.append(f"有 {result.failed_chunks} 块请求失败，上面的覆盖数不含它们")
    return result


def render_details(result: DetailResult, *, reference_year: int, limit: int = 10) -> str:
    """终端里给人看的一页（真正的交付物是 HTML，这里用于跑完当场自查）。"""
    lines: list[str] = []
    add = lines.append
    if result.coverage is None:
        add("详情层：没有请求任何商品")
    else:
        add(f"详情层：请求 {len(result.requested)} 件，拿到 {len(result.details)} 件"
            f"（覆盖 {result.coverage:.0%}）")
    add("")
    add(f"{'#':<4}{'店铺（公司全名）':<30}{'成立':<6}{'经营模式':<10}{'实力':<5}{'类目'}")
    add("-" * 108)
    for index, offer_id in enumerate(result.requested[:limit], 1):
        detail = result.details.get(offer_id)
        if detail is None:
            add(f"{index:<4}{'（没拿到详情）':<30}{'—':<6}{'—':<10}{'—':<5}{'—'}")
            continue
        merchant = detail.merchant
        add(
            f"{index:<4}{(detail.shop_name or '—')[:28]:<30}"
            f"{str(merchant.founded_year) if merchant and merchant.founded_year else '—':<6}"
            f"{(merchant.business_mode if merchant else '—') or '—':<10}"
            f"{(merchant.is_strength if merchant else '—') or '—':<5}"
            f"{detail.category_list_name[:34]}"
        )
    add("")
    add(f"「成立」= `公司成立年份`（**公司**成立，不是店铺开通）—— 截至 {reference_year} 年。")
    if result.notes:
        add("")
        for note in result.notes:
            add(f"⚠️ {note}")
    return "\n".join(lines)
