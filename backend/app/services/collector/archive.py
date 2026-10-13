"""竞品档案表 + 数据字典 v1（1.6）。

## 这一层解决什么

`api_collect` 产出的是**一批一批的采集结果**（文件），而后续所有板块
（统计、建议、投流）需要的是**一个能反复查的画像库**：
"这个商品是谁家的、卖多少钱、多久了、改过没有"。

`store.py` 里早就写明了这个分工：
> 原始记录是**证据**，不是查询面 …… 真正要查的东西是归一化之后的**竞品档案**（那是 1.6 的活，会建表）。

## ★ 本模块的核心是**字段契约**，表只是它的载体

`FIELDS` 是**单一事实来源**：每个字段的含义 / 来源 / 取值域 / 可空性 / 实测覆盖率
都写在那里，**数据字典文档由它生成**（`render_dictionary()`）。
理由很直接：文档和表**分成两份写，迟早分叉** —— 而分叉的表现是
"文档说有这一栏、表里没有"，或者反过来，两种都不报错。

`tests/test_archive.py` 里有一条测试**直接对比 DDL 建出来的列与 `FIELDS`**，
所以"加了列没写进契约"当场就会被抓住。

## ★ 三条设计取舍（都会无声出错，所以写在这里）

### ① 数字一律**存原文 + 解析值 + 边界类型**，三件一起存

平台的成交数是**约数**：实测 25 件里 `last30DaysSales` **没有一条是精确值**
（17 条 `200+` 这种"至少"、8 条 `<10` 这种"不到"）。
只存数字会让下游把 `200+` 当 200 去算均值，**结论整体偏低且看起来完全正常**。
所以每个计数都是三列：`*_raw`（原文）/ `*_value`（数值）/ `*_bound`（exact/at_least/at_most/unknown）。

### ② 「变没变」的哈希字段集**必须显式列出**，不能"把整行哈希一下"

`CHANGE_HASH_FIELDS` 是一个**白名单**。要是把整行都塞进哈希，
`last_seen_at` / `seen_batches` 每次采集都会变，于是**每一行每次都被判成"变了"** ——
1.10 的增量采集就彻底失效，而它看起来还在正常工作（每次都全量重跑而已）。
白名单里只放**商家真的改了才算变**的那些；元数据与"采集属性"一律排除，且逐条写明理由。

### ③ 归属行业进主键

同一个商品可能被**两个行业包**分别采到（行业包不同 → 类目白名单不同 → 对"是不是同行"判断不同）。
合成一行会把两套判断搅在一起；而拆开之后，`(industry, offer_id)` 才是一个明确的档案。

**没有租户（tenant）字段**：竞品数据是**公开数据**，用服务商自己的开发者账号采的，
一份数据可以服务 N 个客户 —— 这正是服务商形态的卖点之一，
把租户写进来反而会把同一份公开数据按客户复制 N 份。

## 边界

本模块只做：**表结构 / 字段契约 / 落库（upsert）**。
查询与统计是 1.7（`GET /api/collector/archive`）的活 ——
但那要建立在"契约已冻结"之上，所以这里先把契约定下来。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from app.services.collector import ai_shopkeeper as ask
from app.services.collector import offer_detail as od

ARCHIVE_FILENAME = "competitor-archive.sqlite3"
TABLE = "competitor_offer"


# ================================================================ 字段契约

@dataclass(frozen=True)
class FieldSpec:
    """一个字段的契约。**数据字典就是它的渲染结果。**"""

    name: str
    sql_type: str
    meaning: str
    source: str
    domain: str
    nullable: bool
    coverage: str
    """实测覆盖率（**写数字，不写"通常有"**）—— 取自 2026-09-17 那批 25 件真实数据。
    可空性有没有写对，看的就是这一栏。"""
    in_change_hash: bool = False
    exclude_reason: str = ""
    """`in_change_hash=False` 且**看起来应该算变化**时，必须在这里写清为什么不算。"""
    note: str = ""


_L1 = "L1 `searchoffer`"
_L2 = "L2 `offer_detail`"


FIELDS: tuple[FieldSpec, ...] = (
    # ---------------------------------------------------------- 身份
    FieldSpec("offer_id", "TEXT NOT NULL", "商品号", f"{_L1}：`data` 的 key（= `stats.offerId`）",
              "数字串", False, "25/25", True),
    FieldSpec("industry", "TEXT NOT NULL", "归属行业（行业包 slug）",
              "采集时指定的行业包，**不是接口返回的**", "如 `paper-box`", False, "取决于是哪个包",
              note="进主键。同一个商品被两个行业包采到会各存一行（两套类目判断不能混）。"),
    FieldSpec("url", "TEXT", "商品页地址", "由 `offer_id` 拼出（`detail.1688.com/offer/<id>.html`）",
              "URL", True, "25/25（拼的）", True,
              note="★ 拼的、不是接口给的。实测该地址返回 **200 但未登录是风控页**，"
                   "只能在已登录的浏览器里打开。"),
    FieldSpec("title", "TEXT", "商品标题", f"{_L1}：`item.title`", "自由文本", True, "25/25", True),
    FieldSpec("image_url", "TEXT", "主图地址（外链）", f"{_L1}：`item.image`",
              "`cbu01.alicdn.com` 外链", True, "25/25", True,
              note="外链，**不入报告**（报告要自包含）。存它只为将来算主图/找同款。"),

    # ---------------------------------------------------------- 类目
    FieldSpec("category_path", "TEXT", "类目全路径", f"{_L1}：`stats.categoryListName`",
              "三级，`A > B > C`", True, "25/25", True,
              note="L1 与 L2 的类目**实测 25/25 逐字一致**，所以只存一列，不存两份。"),
    FieldSpec("category_leaf", "TEXT", "类目末级名", f"{_L1}：`stats.categoryName`",
              "如 `烘焙包装`", True, "25/25"),

    # ---------------------------------------------------------- L1 计数（原文 + 数值 + 边界）
    FieldSpec("sales_30d_raw", "TEXT", "近 30 天成交（原文）",
              f"{_L1}：`stats.last30DaysSales`", "`200+` / `<10` / `-`", True, "25/25", True,
              note="★ 实测**没有一条是精确值**：17 条 `at_least`、8 条 `at_most`。"),
    FieldSpec("sales_30d_value", "REAL", "近 30 天成交（数值）", "上列解析",
              "浮点或 NULL", True, "25/25",
              exclude_reason="派生于原文列：原文变了它自然变，重复进哈希没有增量信息。"),
    FieldSpec("sales_30d_bound", "TEXT", "近 30 天成交（边界类型）", "上列解析",
              "`exact` / `at_least` / `at_most` / `unknown`", True, "25/25", True,
              note="**只有 `exact` 能参与求平均**（本项目既有口径）。"),
    FieldSpec("sales_total_raw", "TEXT", "累计成交（原文）",
              f"{_L1}：`stats.totalSales`", "`200+` 这种", True, "25/25", True,
              note="实测 25 条全是 `at_least`。"),
    FieldSpec("sales_total_value", "REAL", "累计成交（数值）", "上列解析", "浮点或 NULL", True, "25/25",
              exclude_reason="派生于原文列。"),
    FieldSpec("sales_total_bound", "TEXT", "累计成交（边界类型）", "上列解析",
              "同 `sales_30d_bound`", True, "25/25", True),
    FieldSpec("orders_total_raw", "TEXT", "累计订单数（原文）",
              f"{_L1}：`stats.totalOrder`", "同成交", True, "25/25",
              exclude_reason="与 `sales_total_raw` 同源同形，一起变；进哈希是重复计数。"),
    FieldSpec("orders_total_value", "REAL", "累计订单数（数值）", "上列解析", "浮点或 NULL", True, "25/25",
              exclude_reason="派生于原文列。"),
    FieldSpec("downstream_offers_raw", "TEXT", "铺货商家数（原文）",
              f"{_L1}：`stats.downstreamOffer`", "整数字串；**没给时是 `-`**", True,
              "**17/25**", True,
              note="★ 实测 8 条是 `-`（unknown）。空值是**平台没给**，不是 0。"),
    FieldSpec("downstream_offers_value", "REAL", "铺货商家数（数值）", "上列解析", "浮点或 NULL", True,
              "17/25", exclude_reason="派生于原文列。"),
    FieldSpec("drop_shipping_30d_raw", "TEXT", "近 30 天代发量（原文）",
              f"{_L1}：`stats.last30DaysDropShippingSales`", "`<10` 这种", True, "25/25",
              exclude_reason="与成交同源同形，一起变。"),
    FieldSpec("drop_shipping_30d_bound", "TEXT", "近 30 天代发量（边界类型）", "上列解析",
              "同 `sales_30d_bound`", True, "25/25",
              exclude_reason="与成交同源同形。"),
    FieldSpec("remark_count", "INTEGER", "评价条数", f"{_L1}：`stats.remarkCnt`",
              "整数（实测精确值）", True, "25/25", True,
              note="实测这一项**是精确值**，与成交那种约数不同 —— 别混着算。"),

    # ---------------------------------------------------------- L1 比率（一律归一到 0-1）
    FieldSpec("good_rate", "REAL", "好评率", f"{_L1}：`stats.goodRates`",
              "**0-1 小数**（存前已归一）", True, "25/25", True,
              note="★ 原始量纲是 **0-100 的百分数**（实测 `100.0`）。"
                   "同名字段量纲不同是这里最容易错的地方，落库前统一除以 100。"),
    FieldSpec("repurchase_rate", "REAL", "复购率", f"{_L1}：`stats.repurchaseRate`",
              "**0-1 小数**", True, "25/25", True,
              note="★ 原始量纲是**字符串形式的 0-1 小数**（实测 `'0.3461…'`）—— 与好评率不同，别再除。"),
    FieldSpec("collect_rate_24h", "REAL", "24 小时收藏率", f"{_L1}：`stats.collectionRate24h`",
              "**0-1 小数**", True, "**20/25**", True,
              note="实测 5 条没有这个字段。"),

    # ---------------------------------------------------------- L1 时间
    FieldSpec("listed_at", "TEXT", "商品首次上架时间", f"{_L1}：`stats.earliestListingTime`",
              "`YYYY-MM-DD HH:MM:SS`", True, "25/25", True,
              note="★ 是**商品**上架时间，**不是店铺年限** —— 报告与统计都别混用。"),
    FieldSpec("platform_updated_at", "TEXT", "平台侧最近更新时间", f"{_L1}：`stats.latestUpdateTime`",
              "同上格式", True, "25/25",
              exclude_reason="平台每次编辑都会动，改动频繁但未必影响经营判断。"
                             "要看它直接读这一列即可；不进哈希，免得把 1.10 的增量误判成「全变了」。"),

    # ---------------------------------------------------------- 跨词信号（采集属性）
    FieldSpec("source_keywords", "TEXT", "出现在哪些关键词下",
              "采集编排（`api_collect`）算出来的，**不是接口返回的**",
              "JSON 数组", True, "25/25",
              exclude_reason="**采集属性，不是商品属性** —— 换个词表它就会变，"
                             "而商品本身没变。进哈希会让增量采集误报。"),
    FieldSpec("hit_rounds_by_word", "TEXT", "每个词里各命中几轮",
              "同上", "JSON 对象（词 → 轮数）", True, "25/25",
              exclude_reason="同 `source_keywords`；且它天然每次采集都变。"),
    FieldSpec("word_count", "INTEGER", "出现在几个关键词下", "同上", "整数", True, "25/25",
              exclude_reason="派生于 `source_keywords`。",
              note="★ 跨词是比「词内重复」更硬的信号，但不属于商品自身。"),

    # ---------------------------------------------------------- L2 价格与店铺
    FieldSpec("price_list", "TEXT", "列表页单价（原文）", f"{_L1}：`item.price`",
              "数字串", True, "25/25", True),
    FieldSpec("price_list_value", "REAL", "列表页单价（数值）", "上列解析", "浮点或 NULL", True, "25/25",
              exclude_reason="派生于原文列。"),
    FieldSpec("price_detail", "TEXT", "详情页单价（原文）", f"{_L2}：`all_info` 的 `# 商品价格`",
              "如 `3.2元`", True, "25/25（有详情的才有）", True,
              note="★ 实测**与 `price_list` 有 4/25 不一致**（如 0.70 vs 1.70）—— "
                   "平台两层展示的价本来就不是同一个数，**别互相替代**。"),
    FieldSpec("price_detail_value", "REAL", "详情页单价（数值）", "上列解析", "浮点或 NULL", True,
              "25/25（有详情的才有）", exclude_reason="派生于原文列。"),
    FieldSpec("shop_name", "TEXT", "店铺简称", f"{_L2}：`# 商家信息` 的 `商家名称`",
              "自由文本", True, "25/25", True),
    FieldSpec("shop_company", "TEXT", "公司全名", f"{_L2}：`# 商家信息` 的 `公司名称`",
              "自由文本（对得上工商）", True, "25/25", True,
              note="★ 报告与统计**优先用这个**：简称核不实「这是哪家公司」。"),
    FieldSpec("shop_city", "TEXT", "注册城市", f"{_L2}：`# 商家信息` 的 `注册城市名称`",
              "城市名", True, "25/25", True),
    FieldSpec("shop_address", "TEXT", "地址", f"{_L2}：`# 商家信息` 的 `地址`",
              "自由文本；**只有一部分商家给**", True, "**23/25**",
              exclude_reason="部分商家才给，隐私敏感度高、对经营判断帮助小。"),
    FieldSpec("business_mode", "TEXT", "经营模式", f"{_L2}：`# 商家信息` 的 `经营模式`",
              "实测只有 `生产加工`", True, "25/25", True),
    FieldSpec("factory_type", "TEXT", "工厂类型", f"{_L2}：`# 商家信息` 的 `工厂类型`",
              "实测 `实力工厂` / `普通工厂` / `实力潜力`",
              True, "**10/25**", True,
              note="★ **存原文、不转布尔**：取值不止两个，转了会把没见过的值悄悄变成错的意思。"
                   "没标的**不等于没有工厂**。"),
    FieldSpec("is_strength", "TEXT", "是否实力商家", f"{_L2}：`# 商家信息` 的 `是否实力商家`",
              "`是` / `否`", True, "25/25", True,
              note="同上：存原文，不转布尔。"),
    FieldSpec("founded_year", "INTEGER", "公司成立年份", f"{_L2}：`# 商家信息` 的 `公司成立年份`",
              "4 位年份；**没给时是 NULL**", True, "**24/25**", True,
              note="★ 口径：是**公司**成立，**不等于店铺开通时间**（可以先成立后开店）。"
                   "经营年限要**显式传参考年**算，不读系统时钟。"),
    FieldSpec("sku_json", "TEXT", "SKU 规格（原文串）", f"{_L2}：`# 商品SKU属性` 属性名→值",
              "JSON 对象；实测只有 `规格型号`", True, "25/25", True,
              note="★ 值里会带 `;10套` 这类尾巴 —— 那是**包装规格，不是起订量**。"),

    # ---------------------------------------------------------- 版本与变更
    # ---------------------------- L2 页面路（需人过一次滑块）
    FieldSpec("page_begin_num", "INTEGER", "**起订量**（页面路）",
              "页面 `orderParamModel.orderParam.beginNum`", "整数", True, "39/44 为 1、5/44 为 2", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_can_booked", "INTEGER", "可订购量（页面路）",
              "页面 `...orderParam.canBookedAmount`", "整数", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_saled_count", "INTEGER", "页面口径的已售数",
              "页面 `...orderParam.saledCount`", "整数", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_support_mix", "INTEGER", "是否支持混批（0/1）",
              "页面 `...orderParam.mixParam.supportMix`", "0 / 1 / NULL", True, "43/44（1 件整块缺）", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_mix_num", "INTEGER", "混批件数",
              "页面 `...mixParam.mixNum`", "整数", True, "43/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_mix_amount", "INTEGER", "混批金额",
              "页面 `...mixParam.mixAmount`", "整数", True, "43/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_sku_range_json", "TEXT", "阶梯/SKU 价原文（JSON 数组）",
              "页面 `...skuParam.skuRangePrices`", "JSON 文本", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_delivery_text", "TEXT", "**发货时效**（原文）",
              "页面 `shippingServices.fields.deliveryLimitText`", "自由文本", True, "43/44（**1 件是空的**）", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_delivery_day", "INTEGER", "承诺发货天数",
              "页面 `...deliveryLimitTimeModel.limitTimeDay`", "整数", True, "待补", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_delivery_location", "TEXT", "发货地",
              "页面 `shippingServices.fields.location`", "如 `江西省南昌市`", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_start_amount", "INTEGER", "起发量（与起订量互为印证）",
              "页面 `shippingServices.fields.startAmount`", "整数", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_unit", "TEXT", "计价单位",
              "页面 `shippingServices.fields.unit`", "如 `个`", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_main_img_count", "INTEGER", "**主图数**",
              "页面 `gallery.fields.mainImage` 条数", "整数", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_offer_img_count", "INTEGER", "主图区图片总数",
              "页面 `gallery.fields.offerImgList` 条数", "整数", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_has_video", "INTEGER", "有没有主图视频（0/1）",
              "页面 `gallery.fields.video` 是否存在", "0 / 1", True, "44/44", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_detail_img_count", "INTEGER", "**详情图数**",
              "页面 `window.offer_details.content` 里 `<img>` 的条数", "整数", True, "6/6（小样本）", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_detail_url", "TEXT", "详情描述源文件地址",
              "页面 `description.fields.detailUrl`", "URL", True, "6/6", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_leaf_category_id", "TEXT", "叶子类目号",
              "页面 `description.fields.leafCategoryId`", "数字串", True, "6/6", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_sale_num", "TEXT", "销量原文",
              "页面 `productTitle.fields.saleNum`", "如 `900+`", True, "6/6", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_sale_count_date", "TEXT", "销量口径",
              "页面 `productTitle.fields.saleCountDate`", "如 `一年内`", True, "6/6", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("page_company", "TEXT", "公司名（**与 L2 的 `shop_company` 对账用**）",
              "页面 `productTitle.fields.shopInfo.companyName`", "公司全名", True, "6/6", True,
              note="★ **来自页面路**（真 Chrome + 人过一次滑块），**不是接口契约** —— "
                   "平台改版就可能变；取不到就如实留空，绝不拿相近字段顶。"),
    FieldSpec("first_seen_at", "TEXT NOT NULL", "首次见到（ISO 时间）", "本模块写入",
              "ISO8601", False, "—",
              exclude_reason="采集元数据：每次采集都可能变，但商品没变。"),
    FieldSpec("last_seen_at", "TEXT NOT NULL", "最近一次见到", "本模块写入", "ISO8601", False, "—",
              exclude_reason="同上。★ 把它放进哈希，会让每行每次都被误判成「变了」。"),
    FieldSpec("last_batch_id", "TEXT NOT NULL", "最近一次来自哪个批次", "本模块写入", "批次号", False, "—",
              exclude_reason="同上（溯源用，不是商品属性）。"),
    FieldSpec("seen_batches", "INTEGER NOT NULL", "一共被采到过几次", "本模块累加", "整数", False, "—",
              exclude_reason="同上；它本身就是「被采了几次」的计数。"),
    FieldSpec("detail_fetched_at", "TEXT", "详情层**上次取到**的时间（ISO）", "本模块写入", "ISO8601 或 NULL", True, "—",
              exclude_reason="采集元数据：只有「我们去取过没有」这一个事实，跟商品本身无关。",
              note="★ 它是 1.10「刷新档案」的排队依据：一次刷新按 **最久没取过的优先** 取 K 条，"
                   "**成本因此与档案总条数无关**（累计 1000 条时一次刷新照样只取 K 条）。"
                   "⚠️ 它的含义是「**我们上次去看是什么时候**」，"
                   "**不是「平台上次改动是什么时候」** —— 后者是 `platform_updated_at`，两者别混。"),
    FieldSpec("content_hash", "TEXT NOT NULL", "商品内容指纹（只看 `change_hash` 那一组字段）",
              "本模块计算", "sha256 前 16 位", False, "—",
              exclude_reason="它本身就是指纹。"),
    FieldSpec("field_hashes", "TEXT", "逐字段指纹", "本模块计算", "JSON 对象（字段 → 指纹）", True, "—",
              exclude_reason="派生于 `content_hash` 那一组。",
              note="★ 存逐字段的指纹，1.10 才能说清是**哪一项**变了（价格？标题？属性？），"
                   "而不是只知道「变了」。"),
    FieldSpec("raw_json", "TEXT", "原始返回体（两层合并）", f"{_L1} 的 `stats` + {_L2} 的 `raw_sections`",
              "JSON 对象", True, "25/25",
              exclude_reason="是证据原文；它含采集元数据，进哈希会误报。",
              note="★ 每条断言都要能顺着它回到出处 —— 这是这张表能被信任的前提。"),
)


CHANGE_HASH_FIELDS: tuple[str, ...] = tuple(f.name for f in FIELDS if f.in_change_hash)
"""参与"变没变"判断的字段白名单。见模块开头 ② 的说明。"""


def field_spec(name: str) -> FieldSpec:
    for spec in FIELDS:
        if spec.name == name:
            return spec
    raise KeyError(f"字段契约里没有 {name!r} —— 加了列就必须同时写进 FIELDS")


# ================================================================ 表

def ddl(table: str = TABLE) -> str:
    """建表语句。**列必须与 `FIELDS` 一一对应**（测试会把两边对起来比）。"""
    columns = ",\n  ".join(f"{f.name} {f.sql_type}" for f in FIELDS)
    return (
        f"CREATE TABLE IF NOT EXISTS {table} (\n  {columns},\n"
        f"  PRIMARY KEY (industry, offer_id)\n)"
    )


def ensure_columns(conn: sqlite3.Connection) -> list[str]:
    """把契约里**新增的列**补进既有表。返回补了哪些列。

    ★ 为什么必须显式做：`ddl()` 是 `CREATE TABLE IF NOT EXISTS` ——
    对一个**已经建好的档案库**它什么都不做。于是给人加的列在**新库**里有、
    在**老库**里没有，而症状是某个查询突然报 `no such column` ——
    它看起来像"代码写错了"，其实是"库是老的"。

    ★ 只自动补**可空**的列。`NOT NULL` 的列没法在不重写数据的情况下加
    （SQLite 的 `ADD COLUMN` 要求给默认值，而给一个默认值等于**替历史数据编了个事实**），
    所以这种直接报错，交给人决定怎么迁 —— **不替人猜**。
    """
    live = {row["name"] for row in conn.execute(f"PRAGMA table_info({TABLE})")}
    added: list[str] = []
    for spec in FIELDS:
        if spec.name in live:
            continue
        if "NOT NULL" in spec.sql_type.upper():
            raise RuntimeError(
                f"新增了非空列 `{spec.name}`，但它没法自动补进已有的档案库。"
                f"要么把它改成可空，要么写一次迁移把历史值补出来 —— "
                f"**不要用默认值糊过去，那等于替历史数据编了个事实**。"
            )
        conn.execute(f"ALTER TABLE {TABLE} ADD COLUMN {spec.name} {spec.sql_type}")
        added.append(spec.name)
    if added:
        conn.commit()
    return added


def open_archive(path: str | Path) -> sqlite3.Connection:
    """打开（必要时建）档案库。返回的 `Connection` 调用方负责关。

    **写入路径**用它（导入批次）。只读接口请用 `open_archive_readonly()`。
    """
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute(ddl())
    # ★ 建表之后必须再补一次列：`ddl()` 对**已存在**的表什么都不做，
    #   所以老档案库缺新列这件事**只有在这里才拦得住**。
    ensure_columns(conn)
    conn.commit()
    return conn


def open_archive_readonly(path: str | Path) -> sqlite3.Connection | None:
    """**只读**打开档案库。文件不存在时返回 `None`（不是抛错、不是建空库）。

    ★ 为什么要在引擎层加只读，而不是"我们的查询恰好没写"：
    只读接口的"只读"应该是**引擎保证的**，不是**代码习惯保证的**。
    习惯保证不了 —— 某天有人在查询路径上加一句 `CREATE TEMP TABLE`、
    或调用了一个会隐式建表的函数，就悄悄变成可写了，而这件事没有任何人会发现。

    用 `mode=ro` 之后，"这个接口不会改数据"是一个**外部可验证的事实**。

    文件不存在返回 `None`：让调用方给出"还没有档案"这个**明确结果**，
    而不是 500 —— 空档案库是正常状态（还没采过），不是故障。
    """
    target = Path(path).expanduser()
    if not target.is_file():
        return None
    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


# ================================================================ 只读查询
#
# 查询逻辑放在服务层、不放路由里 —— 这样它可以**不经过 HTTP** 直接被测，
# 而路由只负责参数与错误码。

#: 允许排序的字段白名单。**不接受任意列名**：拼接列名进 SQL 是注入面，
#: 而且"排出来的顺序不稳"会让分页重复或漏行。
ORDER_FIELDS: dict[str, str] = {
    "word_count": "word_count",
    "price": "price_list_value",
    "detail_price": "price_detail_value",
    "sales_30d": "sales_30d_value",
    "sales_total": "sales_total_value",
    "remark_count": "remark_count",
    "downstream_offers": "downstream_offers_value",
    "good_rate": "good_rate",
    "repurchase_rate": "repurchase_rate",
    "listed_at": "listed_at",
    "seen_batches": "seen_batches",
    "last_seen_at": "last_seen_at",
    "offer_id": "offer_id",
}
DEFAULT_ORDER_BY = "word_count"

#: 单页上限。**超了就报错，不静默夹紧** ——
#: 夹紧的后果是调用方以为"我要的 10 万条都拿到了"，而实际只有 200 条。
#: 这类"看起来成功"的错，比一个明确的 400 贵得多。
MAX_PAGE_SIZE = 200

#: 列表里返回的列。**不含 `raw_json`**（那是证据，单条接口才给）。
LIST_COLUMNS: tuple[str, ...] = (
    "offer_id", "industry", "url", "title", "image_url",
    "category_path", "category_leaf",
    "sales_30d_raw", "sales_30d_value", "sales_30d_bound",
    "sales_total_raw", "sales_total_bound",
    "downstream_offers_raw", "remark_count",
    "good_rate", "repurchase_rate", "collect_rate_24h",
    "listed_at", "platform_updated_at",
    "price_list", "price_list_value", "price_detail", "price_detail_value",
    "shop_name", "shop_company", "shop_city", "shop_address",
    "business_mode", "factory_type", "is_strength", "founded_year", "sku_json",
    "source_keywords", "word_count", "hit_rounds_by_word",
    "first_seen_at", "last_seen_at", "last_batch_id", "seen_batches",
    "content_hash", "field_hashes",
)

#: 这几个列在库里是 JSON 串，**返回前解出来** —— 免得每个调用方各写一遍 `json.loads`。
_JSON_COLUMNS = frozenset({"sku_json", "source_keywords", "hit_rounds_by_word",
                           "field_hashes", "raw_json",
                           # 页面路的阶梯价也是 JSON 串（`page_columns()` 里 dumps 的）。
                           # 空的时候库里存的是空串 → 解出来是 `{}`（不是 `[]`），
                           # 调用方要按"没有"处理，别把 `{}` 当成"有阶梯价"。
                           "page_sku_range_json"})


def _row_to_dict(row: sqlite3.Row, columns: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in columns:
        value = row[name]
        if name in _JSON_COLUMNS:
            try:
                value = json.loads(value) if value else {}
            except (TypeError, ValueError):
                value = {}
        out[name] = value
    return out


def _category_prefix_clause(prefix: str) -> tuple[str, list[Any]]:
    """类目前缀 → SQL 条件。**按 `>` 分段的整段前缀**，不是裸 `LIKE '包装%'`。

    裸 `LIKE '包装%'` 会把「包装袋」这种以「包装」开头的**别的类目**也算进来 ——
    而它混进来的表现只是"结果更多了"，看起来完全正常。

    整段前缀的写法：等于该前缀，或以「前缀 + ` > `」开头。
    """
    seg = prefix.strip()
    return ("(category_path = ? OR category_path LIKE ?)", [seg, f"{seg} > %"])


def query_offers(
    conn: sqlite3.Connection,
    *,
    industry: str | None = None,
    q: str | None = None,
    category: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    order_by: str = DEFAULT_ORDER_BY,
    order: str = "desc",
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    """查档案库（列表 + 筛选 + 排序 + 分页）。

    ★ **排序一定带兜底键 `offer_id`。** 不带的话，按 `word_count` 这种有大量并列的列
    排序时每页的边界是不确定的 —— 翻页会**重复或漏掉**行，
    而每一页单独看都完全正常。这也是"同批次重跑结果一致"的前提。
    """
    if order_by not in ORDER_FIELDS:
        raise ValueError(
            f"不支持按 {order_by!r} 排序。可用的：{'、'.join(sorted(ORDER_FIELDS))}"
        )
    if order not in {"asc", "desc"}:
        raise ValueError("order 只能是 asc 或 desc")
    if page < 1:
        raise ValueError(f"page 从 1 开始，收到 {page}")
    if not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError(f"page_size 要在 1–{MAX_PAGE_SIZE} 之间，收到 {page_size}")

    where: list[str] = []
    params: list[Any] = []
    if industry:
        where.append("industry = ?")
        params.append(industry)
    if category and category.strip():
        clause, extra = _category_prefix_clause(category)
        where.append(clause)
        params.extend(extra)
    if min_price is not None:
        where.append("price_list_value >= ?")
        params.append(float(min_price))
    if max_price is not None:
        where.append("price_list_value <= ?")
        params.append(float(max_price))
    if q and q.strip():
        needle = f"%{q.strip()}%"
        where.append(
            "(title LIKE ? OR shop_company LIKE ? OR shop_name LIKE ?"
            " OR category_path LIKE ? OR offer_id LIKE ?)"
        )
        params.extend([needle] * 5)

    clause = f" WHERE {' AND '.join(where)}" if where else ""
    total = conn.execute(f"SELECT COUNT(*) AS n FROM {TABLE}{clause}", params).fetchone()["n"]

    column = ORDER_FIELDS[order_by]
    direction = "ASC" if order == "asc" else "DESC"
    # `NULLS LAST` 两个方向都显式写：**缺值的行排在最后**，
    # 而不是"升序时缺值冲在最前面"（那会让第一页全是没数据的行）。
    tie = "" if column == "offer_id" else ", offer_id ASC"
    order_sql = f"ORDER BY {column} {direction} NULLS LAST{tie}"

    rows = conn.execute(
        f"SELECT {', '.join(LIST_COLUMNS)} FROM {TABLE}{clause}"
        f" {order_sql} LIMIT ? OFFSET ?",
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()

    return {
        "items": [_row_to_dict(r, LIST_COLUMNS) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "order_by": order_by,
        "order": order,
        "note": (
            "按数值列排序时，带 `+`/`<` 的**约数用的是解析值** —— "
            "`200+` 实际可能远大于 200。要比精确的大小请用 `remark_count`。"
        ),
    }


def fetch_offer(
    conn: sqlite3.Connection, *, offer_id: str, industry: str | None = None,
) -> dict[str, Any] | None:
    """取一条档案（**含 `raw_json` 证据与逐字段指纹**）。

    `industry` 不给而同一商品在多个行业包下都有时，返回第一条并附 `other_industries`
    —— **不静默挑一个**。
    """
    sql = f"SELECT * FROM {TABLE} WHERE offer_id = ?"
    params: list[Any] = [str(offer_id)]
    if industry:
        sql += " AND industry = ?"
        params.append(industry)
    sql += " ORDER BY industry ASC"
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return None
    payload = _row_to_dict(rows[0], [f.name for f in FIELDS])
    if len(rows) > 1:
        payload["other_industries"] = [r["industry"] for r in rows[1:]]
        payload["note"] = (
            "这条商品在多个行业包下都有档案，这里只给第一个；其余见 `other_industries`"
            "（**不自动合并** —— 两个包对类目的判断不同）。"
        )
    return payload


def _bound_distribution(
    conn: sqlite3.Connection, column: str, clause: str, params: list[Any],
) -> dict[str, int]:
    rows = conn.execute(
        f"SELECT {column} AS b, COUNT(*) AS n FROM {TABLE}{clause} GROUP BY {column}",
        params,
    ).fetchall()
    return {(r["b"] or "unknown"): r["n"] for r in rows}


def archive_stats(
    conn: sqlite3.Connection, *, industry: str | None = None,
) -> dict[str, Any]:
    """档案库的**覆盖情况与分布**。

    ★ 两条口径必须跟着数字一起出：

    1. **覆盖数**（"多少条有这一栏"）永远和总数一起给 —— 单给一个 25，读者不知道分母。
       而且它让人能区分"平台没给"与"我们没采到"。
    2. **平均数只用 `exact` 参与**（本项目既有口径）。实测这批成交数
       **一条 exact 都没有**，所以 `avg_of_exact` 是 `null` 而不是某个数 ——
       把 `200+` 当 200 算出来的"平均"会整体偏低，而且看起来完全正常。
    """
    clause = " WHERE industry = ?" if industry else ""
    params: list[Any] = [industry] if industry else []
    joiner = " AND " if clause else " WHERE "

    total = conn.execute(f"SELECT COUNT(*) AS n FROM {TABLE}{clause}", params).fetchone()["n"]
    by_industry = {
        r["industry"]: r["n"]
        for r in conn.execute(
            f"SELECT industry, COUNT(*) AS n FROM {TABLE} GROUP BY industry ORDER BY n DESC"
        )
    }

    def covered(condition: str) -> int:
        return conn.execute(
            f"SELECT COUNT(*) AS n FROM {TABLE}{clause}{joiner}{condition}", params
        ).fetchone()["n"]

    coverage = {
        "有店铺全名": covered("shop_company <> ''"),
        "有公司成立年份": covered("founded_year IS NOT NULL"),
        "有工厂类型": covered("factory_type <> ''"),
        "有注册城市": covered("shop_city <> ''"),
        "有地址": covered("shop_address <> ''"),
        "列表价可读": covered("price_list_value IS NOT NULL"),
        "有详情页价": covered("price_detail_value IS NOT NULL"),
        "有铺货数": covered("downstream_offers_value IS NOT NULL"),
        "近30天成交有值": covered("sales_30d_value IS NOT NULL"),
    }

    prices = [
        r["v"] for r in conn.execute(
            f"SELECT price_list_value AS v FROM {TABLE}{clause}{joiner}"
            "price_list_value IS NOT NULL ORDER BY price_list_value",
            params,
        )
    ]
    price_summary: dict[str, Any] = {"n": len(prices), "total": total}
    if prices:
        mid = len(prices) // 2
        price_summary.update({
            "min": prices[0],
            "median": prices[mid] if len(prices) % 2 else (prices[mid - 1] + prices[mid]) / 2,
            "max": prices[-1],
        })

    exact_values = [
        r["v"] for r in conn.execute(
            f"SELECT sales_30d_value AS v FROM {TABLE}{clause}{joiner}"
            "sales_30d_bound = 'exact'",
            params,
        ) if r["v"] is not None
    ]
    sales_summary = {
        "bound_distribution": _bound_distribution(conn, "sales_30d_bound", clause, params),
        "exact_count": len(exact_values),
        "avg_of_exact": (sum(exact_values) / len(exact_values)) if exact_values else None,
        "note": (
            "**只有 `exact` 参与平均**。`at_least`（`200+`）与 `at_most`（`<10`）都不算 —— "
            "把它们当精确值会让平均值整体偏低，而且看起来完全正常。"
        ),
    }

    def top(column: str, limit: int = 12) -> list[dict[str, Any]]:
        # `column` 只来自本函数内部的字面量（不走外部输入），所以可以直接拼；
        # 值仍然走参数绑定。
        rows = conn.execute(
            f"SELECT {column} AS k, COUNT(*) AS n FROM {TABLE}{clause}{joiner}"
            f"{column} <> '' GROUP BY {column} ORDER BY n DESC, k ASC LIMIT ?",
            [*params, limit],
        ).fetchall()
        return [{"value": r["k"], "rows": r["n"]} for r in rows]

    seen = conn.execute(
        f"SELECT MIN(first_seen_at) AS a, MAX(last_seen_at) AS b FROM {TABLE}{clause}", params
    ).fetchone()

    return {
        "total": total,
        "industry": industry,
        "by_industry": by_industry,
        "coverage": coverage,
        "price": price_summary,
        "sales_30d": sales_summary,
        "top_categories": top("category_path"),
        "top_cities": top("shop_city"),
        "business_modes": top("business_mode"),
        "factory_types": top("factory_type"),
        "strength": top("is_strength"),
        "first_seen_at": seen["a"],
        "last_seen_at": seen["b"],
    }


def attribute_coverage(
    conn: sqlite3.Connection, *, industry: str | None = None,
) -> dict[str, Any]:
    """**能标出的属性各有多少行标了它** —— 用来回答"N 条里有多少条标了「工艺」"。

    ⚠️ `items` 里只会有 SKU 规格类属性（实测就一个「规格型号」）。
    真正的**平台属性参数表**（工艺 / 纸张克重 / 风格…）在**两层的返回体里都没有**，
    所以查它是查不到的 —— **不是过滤条件写错了**。
    另外 SKU 值里的 `;10套` 是**包装规格、不是起订量**，别当属性用。
    """
    clause = " WHERE industry = ?" if industry else ""
    params: list[Any] = [industry] if industry else []
    counts: dict[str, int] = {}
    for row in conn.execute(f"SELECT sku_json FROM {TABLE}{clause}", params):
        try:
            sku = json.loads(row["sku_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(sku, dict):
            for name in sku:
                counts[name] = counts.get(name, 0) + 1
    return {
        "items": [
            {"attribute": k, "rows": v}
            for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "available_note": (
            "这些是详情层 `# 商品SKU属性` 里真的出现过的属性名。"
            "**平台属性参数表（工艺 / 纸张克重 / 风格…）两层都没有** —— "
            "查不到时是「这一层不提供」，不是「同行没标」。"
        ),
    }


# ================================================================ 归一化

def _count_triple(raw: Any) -> tuple[str, float | None, str]:
    """计数 → `(原文, 数值, 边界类型)`。

    **三件一起存**：只存数字会让下游把 `200+` 当 200 算均值
    （结论整体偏低，且看起来完全正常）。
    """
    parsed = ask.parse_count(raw)
    return parsed.raw, parsed.value, parsed.bound


def _ratio(raw: Any, field_name: str) -> float | None:
    """比率 → 0-1。量纲来自 `ask.RATE_DIVISORS`（**显式声明，不猜**）。"""
    try:
        return ask.read_ratio({field_name: raw}, field_name)
    except KeyError:
        return None


def rows_from_batch(batch: Any, *, industry: str) -> list[dict[str, Any]]:
    """把一批（L1 + 可选 L2）结果摊成可落库的行。

    纯函数。**`industry` 必填** —— 它进主键，缺了就没法判断"这行是哪个行业包下的档案"。
    """
    if not industry or not industry.strip():
        raise ValueError("industry 不能为空 —— 它进主键，空值会让两个行业包的档案混在一起")

    rows: list[dict[str, Any]] = []
    for entry in batch.cross_word:
        offer = entry.offer
        stats: Mapping[str, Any] = offer.stats or {}
        detail = batch.detail_of(offer.offer_id)
        merchant = detail.merchant if detail is not None else None
        offer_id = str(offer.offer_id)

        sales_30d = _count_triple(stats.get("last30DaysSales"))
        sales_total = _count_triple(stats.get("totalSales"))
        orders_total = _count_triple(stats.get("totalOrder"))
        downstream = _count_triple(stats.get("downstreamOffer"))
        drop_30d = _count_triple(stats.get("last30DaysDropShippingSales"))

        raw_json: dict[str, Any] = {"l1_stats": dict(stats)}
        if detail is not None:
            raw_json["l2_sections"] = dict(detail.raw_sections)

        rows.append({
            "offer_id": offer_id,
            "industry": industry,
            "url": f"https://detail.1688.com/offer/{offer_id}.html",
            "title": offer.title or "",
            "image_url": offer.image or "",
            "category_path": offer.category,
            "category_leaf": str(stats.get("categoryName") or ""),

            "sales_30d_raw": sales_30d[0],
            "sales_30d_value": sales_30d[1],
            "sales_30d_bound": sales_30d[2],
            "sales_total_raw": sales_total[0],
            "sales_total_value": sales_total[1],
            "sales_total_bound": sales_total[2],
            "orders_total_raw": orders_total[0],
            "orders_total_value": orders_total[1],
            "downstream_offers_raw": downstream[0],
            "downstream_offers_value": downstream[1],
            "drop_shipping_30d_raw": drop_30d[0],
            "drop_shipping_30d_bound": drop_30d[2],
            "remark_count": _as_int(stats.get("remarkCnt")),

            "good_rate": _ratio(stats.get("goodRates"), "goodRates"),
            "repurchase_rate": _ratio(stats.get("repurchaseRate"), "repurchaseRate"),
            "collect_rate_24h": _ratio(stats.get("collectionRate24h"), "collectionRate24h"),

            "listed_at": str(stats.get("earliestListingTime") or ""),
            "platform_updated_at": str(stats.get("latestUpdateTime") or ""),

            "source_keywords": json.dumps(entry.words, ensure_ascii=False),
            "hit_rounds_by_word": json.dumps(entry.hits_by_word, ensure_ascii=False),
            "word_count": entry.word_count,

            "price_list": offer.price or "",
            "price_list_value": _as_float(offer.price),
            **detail_columns(detail),
            "raw_json": json.dumps(raw_json, ensure_ascii=False),
        })
    return rows


DETAIL_COLUMNS: tuple[str, ...] = (
    "price_detail", "price_detail_value",
    "shop_name", "shop_company", "shop_city", "shop_address",
    "business_mode", "factory_type", "is_strength", "founded_year", "sku_json",
)
"""详情层（L2）独占的那些列。

★ 必须是**单一事实来源**：`rows_from_batch()` 与刷新（`apply_detail_refresh()`）
都从这里取列名与取值。写两份映射的后果是**两边慢慢分叉** ——
而分叉的表现是"刷新出来的值和采集出来的值不一样"，不报错。
"""


PAGE_COLUMN_NAMES: tuple[str, ...] = (
    "page_begin_num", "page_can_booked", "page_saled_count",
    "page_support_mix", "page_mix_num", "page_mix_amount", "page_sku_range_json",
    "page_delivery_text", "page_delivery_day", "page_delivery_location",
    "page_start_amount", "page_unit",
    "page_main_img_count", "page_offer_img_count", "page_has_video",
    "page_detail_img_count", "page_detail_url", "page_leaf_category_id",
    "page_sale_num", "page_sale_count_date", "page_company",
)
"""`page_*` 那 21 列的列名。**写回时按它划"这次真取过哪些列"的边界。**"""


# ★ 列表接口也要带上 `page_*`：它们是档案的一部分，只是**来源不同**（页面路，
# 要人过一次滑块才有）。不带上，界面上就永远看不到补录的成果 ——
# 而且"少几栏"**不报错**，只会让人以为"这生意没有起订量"。
#
# 为什么用 `+` 拼而不是把列名抄一遍：`PAGE_COLUMN_NAMES` 是那份**单一事实来源**，
# 抄第二遍的后果和 `DETAIL_COLUMNS` 那条一样 —— 两边慢慢分叉，且分叉时看起来正常。
# ⚠️ 本语句必须排在 `PAGE_COLUMN_NAMES` **之后**（模块级自上而下执行）。
LIST_COLUMNS = LIST_COLUMNS + PAGE_COLUMN_NAMES


def detail_owned_columns(detail: Any) -> set[str]:
    """这件详情**这次真取过哪些列** —— 写回时**只更新这些**。

    ★ 为什么必须有这个：页面路只取 `page_*`，但它给出的 `detail_columns()` 里
    L2 那些列是**空的**。拿完整结果去 UPDATE，就会把接口那条路填好的
    `shop_company` / `price_detail` **清成空** —— 而"清空"看起来就像"这家没有店铺名"，
    **不报错**。（2026-09-18 实测就这么清了 8 行。）
    """
    source = str(getattr(detail, "source", "api") or "api")
    if source == "page":
        return set(PAGE_COLUMN_NAMES)
    return set(DETAIL_COLUMNS) | set(PAGE_COLUMN_NAMES)


def page_columns(page: Any) -> dict[str, Any]:
    """页面路事实 → `page_*` 那几列。`page` 为 `None`（走的是官方接口那条路）时全给「取不到」。

    **空值是 NULL 或空串，不是 0** —— 与 L2 同一条规矩：用 0 顶会让下游把「没拿到」当成「就是 0」。
    """
    def num(name: str) -> Any:
        return None if page is None else getattr(page, name, None)

    def text(name: str) -> str:
        return "" if page is None else (getattr(page, name, "") or "")

    def flag(name: str) -> Any:
        """布尔 → 0/1；**没拿到是 NULL，不是 0**。"""
        value = None if page is None else getattr(page, name, None)
        return None if value is None else (1 if value else 0)

    prices = [] if page is None else (getattr(page, "sku_range_prices", None) or [])
    return {
        "page_begin_num": num("begin_num"),
        "page_can_booked": num("can_booked_amount"),
        "page_saled_count": num("saled_count"),
        "page_support_mix": flag("support_mix"),
        "page_mix_num": num("mix_num"),
        "page_mix_amount": num("mix_amount"),
        "page_sku_range_json": json.dumps(prices, ensure_ascii=False) if prices else "",
        "page_delivery_text": text("delivery_limit_text"),
        "page_delivery_day": num("delivery_limit_day"),
        "page_delivery_location": text("delivery_location"),
        "page_start_amount": num("start_amount"),
        "page_unit": text("unit"),
        "page_main_img_count": num("main_image_count"),
        "page_offer_img_count": num("offer_img_count"),
        "page_has_video": flag("has_video"),
        "page_detail_img_count": num("detail_image_count"),
        "page_detail_url": text("detail_url"),
        "page_leaf_category_id": text("leaf_category_id"),
        "page_sale_num": text("sale_num"),
        "page_sale_count_date": text("sale_count_date"),
        "page_company": text("page_company"),
    }


def detail_columns(detail: Any) -> dict[str, Any]:
    """详情对象 → L2 那几列的值。`detail` 为 `None` 时给"取不到"的形态（空串 / NULL）。

    **空值是空串或 NULL，不是 0** —— 用 0 顶会让下游把"没拿到"算成"就是 0"。
    """
    merchant = detail.merchant if detail is not None else None
    return {
        "price_detail": (detail.price_text if detail is not None else ""),
        "price_detail_value": (detail.price if detail is not None else None),
        "shop_name": (merchant.name if merchant else ""),
        "shop_company": (merchant.company if merchant else ""),
        "shop_city": (merchant.city if merchant else ""),
        "shop_address": (merchant.address if merchant else ""),
        "business_mode": (merchant.business_mode if merchant else ""),
        "factory_type": (merchant.factory_type if merchant else ""),
        "is_strength": (merchant.is_strength if merchant else ""),
        "founded_year": (merchant.founded_year if merchant else None),
        "sku_json": json.dumps(detail.sku if detail is not None else {}, ensure_ascii=False),
        **page_columns(getattr(detail, "page", None)),
    }


def _canonical(value: Any) -> Any:
    """比"变没变"之前先把值规范化。

    主要为 `sku_json` 这类 **JSON 串**：键序不同但内容相同**不算变了**。
    直接比字符串会让"平台换了键序"被报成一次变更 —— 而那种假变更会把
    "这次有几条真变了"这个数污染掉，且看起来完全正常。
    """
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in ("{", "["):
            try:
                return json.dumps(json.loads(text), sort_keys=True, ensure_ascii=False)
            except (ValueError, TypeError):
                return value
    return value


def _is_blank(value: Any) -> bool:
    """这一列算不算"没有值"。

    ★ 三种形态都要认：`None`、空串、**空的 JSON 容器（`{}` / `[]`）**。
    只认前两种的话，`sku_json` 在"从没取过详情"时是 `"{}"`（`detail_columns(None)`
    的产物），会被判成"有值" —— 于是首次补上详情会被算成"变了"，
    把"这次有几条真变了"这个数污染掉。**而那种错看起来完全正常。**
    """
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() in ("", "{}", "[]")
    return False


@dataclass
class DetailRefreshStats:
    """一次详情刷新干了什么。**每个数都要能说清口径**。"""

    requested: int = 0
    arrived: int = 0
    """真的拿到详情的条数（`requested - arrived` 就是没拿到的）。"""
    changed_rows: int = 0
    unchanged_rows: int = 0
    first_detail: int = 0
    """以前没有详情、这次补上的（**不算"变了"** —— 之前是空的，没有可比的对象）。"""
    not_in_archive: int = 0
    """拿回来的详情在档案里找不到对应行（正常不该发生，报出来说明有别的写入路径）。"""
    changed_field_counts: dict[str, int] = dc_field(default_factory=dict)

    def summary(self) -> str:
        parts = [f"请求 {self.requested} 条，拿到 {self.arrived} 条"]
        if self.first_detail:
            parts.append(f"其中 {self.first_detail} 条是**首次**补上详情")
        parts.append(f"{self.changed_rows} 条详情**真的变了**")
        parts.append(f"{self.unchanged_rows} 条没变（只是刷新了「上次看的时间」）")
        if self.changed_field_counts:
            top = "、".join(
                f"{k}×{v}" for k, v in sorted(
                    self.changed_field_counts.items(), key=lambda kv: -kv[1]
                )[:5]
            )
            parts.append(f"变动最多：{top}")
        if self.not_in_archive:
            parts.append(f"⚠️ {self.not_in_archive} 条在档案里找不到对应行")
        return "　·　".join(parts)


def apply_detail_refresh(conn: sqlite3.Connection, details: Mapping[str, Any], *,
                         industry: str | None = None, at: str | None = None) -> DetailRefreshStats:
    """把刷新取回来的详情写回档案。**只动 L2 那几列 + `detail_fetched_at`**。

    ★ **不动 L1 的列，也不重算 `content_hash`。** 两条理由：
      1. 刷新**没有重新跑 L1 搜索**，手上没有 L1 的新值 —— 拿旧值重算指纹，
         会把每一行都判成"变了"，正是 1.6 那条白名单规则要防的错；
      2. `raw_json` 里的 `l1_stats` 是 **L1 的证据原文**，刷新**不覆盖它**，
         只换掉 `l2_sections` —— 否则一次刷新就把 L1 的出处弄丢了，
         而"能顺着证据回到出处"是这张表能被信任的前提。

    返回的统计里 **`first_detail` 与 `changed_rows` 分开**：
    以前是空的、现在有了，**不叫"变了"** —— 之前没有可比的对象。
    两者混成一个数，会让人以为"同行大改了一轮"。
    """
    moment = at or time.strftime("%Y-%m-%dT%H:%M:%S")
    stats = DetailRefreshStats(requested=len(details))
    clause, extra = "", []
    if industry:
        clause, extra = " AND industry = ?", [industry]

    for offer_id, detail in details.items():
        offer_id = str(offer_id)
        existing = conn.execute(
            f"SELECT * FROM {TABLE} WHERE offer_id = ?{clause}", [offer_id, *extra]
        ).fetchone()
        if existing is None:
            stats.not_in_archive += 1
            continue

        owned = detail_owned_columns(detail)
        fresh = {k: v for k, v in detail_columns(detail).items() if k in owned}
        # ★ 只比"这次真取过的列"：页面路不去比 L2 的列，否则每次都会报 8 条假变更
        changed = [
            name for name in fresh
            if _canonical(existing[name]) != _canonical(fresh[name])
        ]
        was_empty = all(_is_blank(existing[name]) for name in fresh)

        # 证据：换掉 l2_sections，**保住 l1_stats**
        try:
            evidence = json.loads(existing["raw_json"] or "{}")
        except (ValueError, TypeError):
            evidence = {}
        if not isinstance(evidence, dict):
            evidence = {}
        # ★ **空的 `l2_sections` 不许覆盖已有的。**
        #   空不等于"平台把它删了"，只等于"**这次没走那条路取**"。
        #   覆盖的后果是把接口那条路的**证据原文**弄没 —— 而"能顺着证据回到出处"
        #   是这张表能被信任的前提（2026-09-18 实测被清过一次）。
        sections = dict(getattr(detail, "raw_sections", {}) or {})
        if sections:
            evidence["l2_sections"] = sections
        fresh["raw_json"] = json.dumps(evidence, ensure_ascii=False)
        fresh["detail_fetched_at"] = moment

        assignments = ", ".join(f"{c} = ?" for c in fresh)
        conn.execute(
            f"UPDATE {TABLE} SET {assignments} WHERE offer_id = ?{clause}",
            [*fresh.values(), offer_id, *extra],
        )
        stats.arrived += 1
        if changed:
            if was_empty:
                stats.first_detail += 1
            else:
                stats.changed_rows += 1
                for name in changed:
                    stats.changed_field_counts[name] = (
                        stats.changed_field_counts.get(name, 0) + 1
                    )
        else:
            stats.unchanged_rows += 1

    conn.commit()
    return stats



def _as_float(raw: Any) -> float | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _as_int(raw: Any) -> int | None:
    value = _as_float(raw)
    return None if value is None else int(value)


# ================================================================ 指纹

def field_hash(row: Mapping[str, Any], name: str) -> str:
    value = row.get(name)
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def content_hash(row: Mapping[str, Any]) -> str:
    """只看 `CHANGE_HASH_FIELDS` 的指纹。**别拿整行去哈希**（见模块开头 ②）。"""
    joined = "|".join(f"{name}={field_hash(row, name)}" for name in CHANGE_HASH_FIELDS)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def field_hashes(row: Mapping[str, Any]) -> dict[str, str]:
    return {name: field_hash(row, name) for name in CHANGE_HASH_FIELDS}


def changed_fields(old_hashes: Mapping[str, str], new_hashes: Mapping[str, str]) -> list[str]:
    """对比两次的逐字段指纹，返回**变了的那几个字段名**。

    这是 1.10 要说清"变了什么"的关键 —— 只知道"变了"没法用。
    """
    names = sorted(set(old_hashes) | set(new_hashes))
    return [n for n in names if old_hashes.get(n) != new_hashes.get(n)]


# ================================================================ 落库

@dataclass
class ImportStats:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    changed_field_counts: dict[str, int] = dc_field(default_factory=dict)

    @property
    def total(self) -> int:
        return self.inserted + self.updated + self.unchanged

    def summary(self) -> str:
        line = (f"新增 {self.inserted} · 有变化 {self.updated} · 无变化 {self.unchanged}"
                f"（共 {self.total}）")
        if self.changed_field_counts:
            top = sorted(self.changed_field_counts.items(), key=lambda kv: -kv[1])[:8]
            line += "　变动最多：" + "、".join(f"{k}×{v}" for k, v in top)
        return line


def upsert(conn: sqlite3.Connection, rows: Sequence[Mapping[str, Any]], *,
           batch_id: str, seen_at: str | None = None) -> ImportStats:
    """把归一行写进档案库。

    * **首次见到** → 插入，`first_seen_at` = `last_seen_at`；
    * **已存在且指纹不变** → 只更新"见过"的元数据（`last_seen_at` / `seen_batches` / `last_batch_id`），
      **不算变化**；
    * **已存在且指纹变了** → 更新商品字段，并**报出变了哪几项**（`changed_field_counts`）。

    ★ 区分"看到了"和"变了"很重要：1.10 的增量采集要的是后者，
    而两者都更新了 `last_seen_at` —— 只看时间戳分不出来。
    """
    moment = seen_at or time.strftime("%Y-%m-%dT%H:%M:%S")
    stats = ImportStats()

    for row in rows:
        key = (row["industry"], row["offer_id"])
        existing = conn.execute(
            f"SELECT * FROM {TABLE} WHERE industry = ? AND offer_id = ?", key
        ).fetchone()

        new_hash = content_hash(row)
        new_hashes = field_hashes(row)

        if existing is None:
            payload = dict(row)
            payload.update({
                "content_hash": new_hash,
                "field_hashes": json.dumps(new_hashes, ensure_ascii=False),
                "first_seen_at": moment,
                "last_seen_at": moment,
                "last_batch_id": batch_id,
                "seen_batches": 1,
            })
            columns = list(payload)
            placeholders = ", ".join("?" for _ in columns)
            conn.execute(
                f"INSERT INTO {TABLE} ({', '.join(columns)}) VALUES ({placeholders})",
                [payload[c] for c in columns],
            )
            stats.inserted += 1
            continue

        seen_batches = int(existing["seen_batches"] or 0) + 1
        if existing["content_hash"] == new_hash:
            conn.execute(
                f"UPDATE {TABLE} SET last_seen_at = ?, last_batch_id = ?, seen_batches = ?"
                f" WHERE industry = ? AND offer_id = ?",
                (moment, batch_id, seen_batches, *key),
            )
            stats.unchanged += 1
            continue

        old_hashes = json.loads(existing["field_hashes"] or "{}")
        for name in changed_fields(old_hashes, new_hashes):
            stats.changed_field_counts[name] = stats.changed_field_counts.get(name, 0) + 1

        payload = {
            k: v for k, v in row.items()
            # 这几样**不是商品属性**，永远不许被一批采集行覆盖：
            #   · `first_seen_at` —— 「首次见到」是历史事实；
            #   · `detail_fetched_at` —— 只有"我们去取过详情"这一个动作能写它。
            #     ★ 落进这里的原因很实在：批次行根本不含详情层的采集时间，
            #       要是哪天有人在 `rows_from_batch` 里顺手补一个 `None`，
            #       它就会**把详情新鲜度整列抹掉** —— 而抹掉之后刷新排队会退化成
            #       "每次都从同一批开始"，看起来还在正常工作。
            if k not in {"industry", "offer_id", "first_seen_at", "detail_fetched_at"}
        }
        payload.update({
            "content_hash": new_hash,
            "field_hashes": json.dumps(new_hashes, ensure_ascii=False),
            "last_seen_at": moment,
            "last_batch_id": batch_id,
            "seen_batches": seen_batches,
        })
        assignments = ", ".join(f"{c} = ?" for c in payload)
        conn.execute(
            f"UPDATE {TABLE} SET {assignments} WHERE industry = ? AND offer_id = ?",
            [*payload.values(), *key],
        )
        stats.updated += 1

    conn.commit()
    return stats


# ================================================================ 详情层增量（1.10）

@dataclass(frozen=True)
class RefreshCandidate:
    """一条商品"要不要重取详情"的三个依据。**都是字符串**，ISO 时间可以直接比大小。"""

    offer_id: str
    detail_fetched_at: str | None
    """**我们上次去看它是什么时候**（不是平台改了没有）。NULL = 从没取过详情。"""
    platform_updated_at: str | None
    """**平台说它上次改动是什么时候** —— 从 L1 的 `latestUpdateTime` 存下来的。"""
    fresh_updated_at: str | None = None
    """本次 L1 搜索里看到的值。`None` = 这条没出现在本次搜索里（例如纯刷新模式）。"""

    @property
    def platform_disagrees(self) -> bool:
        """平台现在说的更新时间，跟我们存的不一样 → 它可能改过。

        ★ **不要求"更新"（`>`）**，只要**不一样**就算可疑。
        实测依据：同一个商品相隔几秒搜索两次，`latestUpdateTime` 出现过从
        `2026-08-24` 变成 `2026-07-10`（**倒退**）—— 说明这个字段本身会抖。
        既然它不可靠，就**只把它当"插队"的理由，绝不把它当"没变"的结论**：
        抖动导致的后果是多取几条（安全方向），而不是漏掉变更（静默出错）。
        """
        if self.fresh_updated_at is None or self.platform_updated_at is None:
            return False
        return self.fresh_updated_at != self.platform_updated_at


@dataclass
class RefreshPlan:
    """这次刷新取哪几条、为什么不取其余的。"""

    selected: list[str] = dc_field(default_factory=list)
    urgent_changed: int = 0
    """被选中的里，有多少条是"平台说更新过"（插队）。"""
    never_fetched: int = 0
    """被选中的里，有多少条是从没取过详情。"""
    stalest: int = 0
    """被选中的里，有多少条只是"太久没刷了"。"""
    deferred: int = 0
    """这次轮不到、留在队列里的条数。"""
    total: int = 0
    ever_fetched: int = 0
    """档案里有多少条**取过**详情（用来算"还剩多少没轮到"）。"""
    oldest_fetched_at: str | None = None
    """档案里**最旧的那次"我们去看过它"**是什么时候。

    ★ 这个数比"这次取了几条"有用得多：它回答的是
    「**这份档案到底有多旧**」—— 而"这次刷了 6 条"只说明这次干了什么。
    只报后者，一份刚建好的档案和一份放了两周没管的档案看起来一模一样。
    """
    newest_fetched_at: str | None = None
    notes: list[str] = dc_field(default_factory=list)

    @property
    def coverage_when_done(self) -> str:
        return f"{self.ever_fetched}/{self.total}"


def plan_detail_refresh(
    candidates: Sequence[RefreshCandidate], *, budget: int,
) -> RefreshPlan:
    """决定这次刷新取哪 `budget` 条详情。

    **排序（三类，依次取）**：
      ① **平台说更新过**（`platform_disagrees`）—— 有证据的"可能变了"，最该先看；
      ② **从没取过详情** —— 报告里那几栏是空的，是个明确的缺口；
      ③ **取过、但最久没再取** —— 按 `detail_fetched_at` 升序。

    ★ 为什么 ① 排在 ② 前面：② 是"缺"（报告会写明"没拿到"），① 是"**可能已经错了**"
    （报告里显示的是旧值，看不出旧）—— 本项目一贯的判据是**"错"比"缺"更贵**。

    ★ 为什么必须有 `budget`：这一条决定了**成本与档案总条数无关**。
    累计 1000 条时一次刷新照样只取 `budget` 条；跑够多次会把所有条轮一遍。
    不设上限的话，唯一能"刷新全部"的办法就是把 1000 条详情全请求一遍 ——
    那就是 1.10 要解决的那个"跑第三次就被自己拖死"。

    ★ 排序必须**确定**：末位用 `offer_id` 兜底，同参数两次调用结果逐字一致。
    否则"这次轮到谁"取决于字典序之外的偶然因素，两次刷新可能都取同一批、另一批永远轮不到。
    """
    if budget < 1:
        raise ValueError("budget 必须 ≥ 1（要取 0 条就别发起刷新）")

    def sort_key(item: RefreshCandidate) -> tuple[int, str, str]:
        if item.platform_disagrees:
            group = 0
        elif item.detail_fetched_at is None:
            group = 1
        else:
            group = 2
        # 组内：从没取过的排在最前（空串最小），其余按取到的时间升序（最旧优先）
        return (group, item.detail_fetched_at or "", item.offer_id)

    ordered = sorted(candidates, key=sort_key)
    chosen, rest = ordered[:budget], ordered[budget:]

    plan = RefreshPlan(
        selected=[c.offer_id for c in chosen],
        deferred=len(rest),
        total=len(candidates),
        ever_fetched=sum(1 for c in candidates if c.detail_fetched_at is not None),
    )
    seen = sorted(c.detail_fetched_at for c in candidates if c.detail_fetched_at)
    if seen:
        plan.oldest_fetched_at, plan.newest_fetched_at = seen[0], seen[-1]
    for item in chosen:
        if item.platform_disagrees:
            plan.urgent_changed += 1
        elif item.detail_fetched_at is None:
            plan.never_fetched += 1
        else:
            plan.stalest += 1

    if not candidates:
        plan.notes.append("档案里一条都没有 —— 先跑一次采集再刷新详情。")
    elif plan.deferred:
        plan.notes.append(
            f"这次轮不到 {plan.deferred} 条（刷新有上限，不是全部）—— "
            f"它们**数据没坏，只是还没轮到**，下次刷新会先取最久没看的那些。"
        )
    if any(c.detail_fetched_at is not None and c.platform_updated_at is None for c in candidates):
        plan.notes.append(
            "有一部分商品**没有平台更新时间**（接口没给）—— 这些只能按「我们上次看的时间」排队，"
            "插不了队。它们不会被漏掉，只是优先级靠后。"
        )
    return plan


def detail_candidates(conn: sqlite3.Connection, *, industry: str | None = None,
                      fresh: Mapping[str, str | None] | None = None) -> list[RefreshCandidate]:
    """把档案里"该不该重取详情"的三个依据读出来。

    `fresh` = 本次 L1 看到的「商品号 → `latestUpdateTime`」，没有搜索过就传 `None`。
    """
    clause, params = "", []
    if industry:
        clause, params = " WHERE industry = ?", [industry]
    rows = conn.execute(
        f"SELECT offer_id, detail_fetched_at, platform_updated_at FROM {TABLE}{clause}"
        " ORDER BY offer_id",
        params,
    ).fetchall()
    lookup = fresh or {}
    return [
        RefreshCandidate(
            offer_id=r["offer_id"],
            detail_fetched_at=r["detail_fetched_at"],
            platform_updated_at=r["platform_updated_at"],
            fresh_updated_at=lookup.get(r["offer_id"]),
        )
        for r in rows
    ]


def mark_details_fetched(conn: sqlite3.Connection, offer_ids: Iterable[str], *,
                         industry: str | None = None, at: str | None = None) -> int:
    """记下"详情这次真的取到了"。

    ★ **只传真的拿到了详情的那些** —— 请求了但没拿到（接口没返回这件）**不要标**。
    标了的后果是它被排到队尾很久，而它其实还缺数据 —— 那是**用时间戳把缺口藏起来**。
    """
    moment = at or time.strftime("%Y-%m-%dT%H:%M:%S")
    clause, extra = "", []
    if industry:
        clause, extra = " AND industry = ?", [industry]
    written = 0
    for offer_id in offer_ids:
        cursor = conn.execute(
            f"UPDATE {TABLE} SET detail_fetched_at = ? WHERE offer_id = ?{clause}",
            [moment, offer_id, *extra],
        )
        written += cursor.rowcount or 0
    conn.commit()
    return written


# ================================================================ 数据字典

_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("身份与文本", ("offer_id", "industry", "url", "title", "image_url")),
    ("类目", ("category_path", "category_leaf")),
    ("L1 计数（原文 / 数值 / 边界）", (
        "sales_30d_raw", "sales_30d_value", "sales_30d_bound",
        "sales_total_raw", "sales_total_value", "sales_total_bound",
        "orders_total_raw", "orders_total_value",
        "downstream_offers_raw", "downstream_offers_value",
        "drop_shipping_30d_raw", "drop_shipping_30d_bound",
        "remark_count",
    )),
    ("L1 比率（一律 0-1）", ("good_rate", "repurchase_rate", "collect_rate_24h")),
    ("L1 时间", ("listed_at", "platform_updated_at")),
    ("跨词信号（采集属性）", ("source_keywords", "hit_rounds_by_word", "word_count")),
    ("L2 价格与店铺", (
        "price_list", "price_list_value", "price_detail", "price_detail_value",
        "shop_name", "shop_company", "shop_city", "shop_address",
        "business_mode", "factory_type", "is_strength", "founded_year", "sku_json",
    )),
    ("L2 页面路（需人过一次滑块）", (
        "page_begin_num", "page_can_booked", "page_saled_count",
        "page_support_mix", "page_mix_num", "page_mix_amount", "page_sku_range_json",
        "page_delivery_text", "page_delivery_day", "page_delivery_location",
        "page_start_amount", "page_unit",
        "page_main_img_count", "page_offer_img_count", "page_has_video",
        "page_detail_img_count", "page_detail_url", "page_leaf_category_id",
        "page_sale_num", "page_sale_count_date", "page_company",
    )),
    ("版本与变更", (
        "first_seen_at", "last_seen_at", "last_batch_id", "seen_batches",
        "detail_fetched_at", "content_hash", "field_hashes", "raw_json",
    )),
)


def render_dictionary(*, generated_at: str | None = None) -> str:
    """生成数据字典 v1（Markdown）。**由 `FIELDS` 生成，不手写第二份。**

    `generated_at` 可注入，便于测试与"文档没变就不用改"的判断。
    """
    stamp = generated_at or time.strftime("%Y-%m-%d")
    lines: list[str] = []
    add = lines.append

    add("# 采集 · 竞品档案表与数据字典 v1")
    add("")
    add(f"> 生成于 {stamp}　·　**由 `app/services/collector/archive.py` 的 `FIELDS` 生成，不要手改本文件**")
    add(">")
    add("> 改字典的方式是改 `FIELDS`，然后重新生成：")
    add("> `python -m app.services.collector.archive --dictionary docs/采集-档案表与数据字典-v1.md`")
    add("")
    add(f"表：`{TABLE}`　主键：`(industry, offer_id)`　存储：SQLite（`{ARCHIVE_FILENAME}`）")
    add("")
    add("## 0. 先读这三条")
    add("")
    add("1. **数字一律存三列**：`*_raw`（原文）/ `*_value`（数值）/ `*_bound`（边界类型）。")
    add("   平台的成交数是**约数** —— 实测 25 件里 `last30DaysSales` **没有一条是精确值**。")
    add("   只存数字会让下游把 `200+` 当 200 算均值，**结论整体偏低而且看起来完全正常**。")
    add("2. **`content_hash` 只算白名单里的字段**（见第 9 节）。")
    add("   把整行塞进哈希的话，`last_seen_at`／`seen_batches` 每次采集都变，")
    add("   于是**每一行每次都被判成「变了」**，增量采集彻底失效 —— 而它看起来还在正常工作。")
    add("3. **本表没有租户字段**：竞品是**公开数据**，用服务商自己的开发者账号采的，")
    add("   一份数据服务 N 个客户。按客户复制会让同一份公开数据存 N 份。")
    add("")
    add("「实测覆盖率」取自 **2026-09-17 的一批真实数据（25 件商品）** ——")
    add("它是**可空性的依据**，不是「通常都有」这种话。样本还会增长，届时以新数据为准。")
    add("")

    for index, (title, names) in enumerate(_GROUPS, start=1):
        add(f"## {index}. {title}")
        add("")
        add("| 字段 | 类型 | 含义 | 来源 | 取值域 | 可空 | 实测覆盖率 |")
        add("|---|---|---|---|---|---|---|")
        for name in names:
            spec = field_spec(name)
            note = f"<br>{spec.note}" if spec.note else ""
            add(
                f"| `{spec.name}` | {spec.sql_type} | {spec.meaning}{note} | {spec.source} "
                f"| {spec.domain} | {'是' if spec.nullable else '**否**'} | {spec.coverage} |"
            )
        add("")

    add("## 9. 变更检测：`content_hash` 的白名单")
    add("")
    add("下面这些字段参与「变没变」的判断 —— **商家改了它们才算同行变了**：")
    add("")
    for name in CHANGE_HASH_FIELDS:
        add(f"- `{name}` —— {field_spec(name).meaning}")
    add("")
    add("**明确排除的**（每条都有理由，不是漏了）：")
    add("")
    add("| 字段 | 为什么不算变化 |")
    add("|---|---|")
    for spec in FIELDS:
        if not spec.in_change_hash and spec.exclude_reason:
            add(f"| `{spec.name}` | {spec.exclude_reason} |")
    add("")
    add("另外 `field_hashes` 存了**逐字段**的指纹 —— 1.10 才说得出是**哪一项**变了")
    add("（价格？标题？属性？），而不是只知道「变了」。")
    add("")
    add("## 10. 落库语义")
    add("")
    add("| 情况 | 行为 |")
    add("|---|---|")
    add("| 首次见到 | 插入；`first_seen_at` = `last_seen_at`；`seen_batches` = 1 |")
    add("| 已存在、指纹相同 | 只更新 `last_seen_at` / `last_batch_id` / `seen_batches`，**不计入变化** |")
    add("| 已存在、指纹不同 | 更新商品字段，并**报出变了哪几项** |")
    add("")
    add("★ 区分「看到了」和「变了」很重要：两者都会更新 `last_seen_at`，")
    add("只看时间戳分不出来。")
    add("")
    add("`first_seen_at` **永远不覆盖** —— 它是「这个档案从什么时候开始跟」的事实。")
    add("")
    return "\n".join(lines)


def render_table_overview(conn: sqlite3.Connection) -> str:
    """终端里看一眼库现状（有几行、几个行业、多少家有详情）。"""
    total = conn.execute(f"SELECT COUNT(*) AS n FROM {TABLE}").fetchone()["n"]
    lines = [f"档案库：{total} 行"]
    for row in conn.execute(
        f"SELECT industry, COUNT(*) AS n, SUM(CASE WHEN shop_company <> '' THEN 1 ELSE 0 END) AS with_shop"
        f" FROM {TABLE} GROUP BY industry ORDER BY n DESC"
    ):
        lines.append(f"  {row['industry']:<24} {row['n']:>5} 行（有店铺信息的 {row['with_shop']}）")
    return "\n".join(lines)


# ================================================================ CLI

def _main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="竞品档案表：导入批次 / 生成数据字典")
    parser.add_argument("--from-batch", action="append", default=[],
                        help="把已落盘的批次 JSON 导入档案库（可给多次）")
    parser.add_argument("--industry", default="paper-box",
                        help="归属行业（行业包 slug）—— 进主键，必填")
    parser.add_argument("--db", default="", help="档案库路径")
    parser.add_argument("--dictionary", default="",
                        help="生成数据字典到指定路径；给 - 表示只打印")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    if args.dictionary:
        text = render_dictionary()
        if args.dictionary == "-":
            print(text)
        else:
            out = Path(args.dictionary).expanduser().resolve()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            print(f"数据字典已写到 {out}（{len(text)} 字）")
        return 0

    if not args.from_batch:
        parser.print_help()
        return 2

    from app.services.collector import api_collect as ac

    db_path = (Path(args.db).expanduser().resolve() if args.db
               else ac.DEFAULT_OUT_DIR / ARCHIVE_FILENAME)

    if args.dry_run:
        print("将要做的事：")
        print(f"  导入     : {'、'.join(Path(p).name for p in args.from_batch)}")
        print(f"  归属行业 : {args.industry}")
        print(f"  档案库   : {db_path}")
        return 0

    conn = open_archive(db_path)
    try:
        for path in args.from_batch:
            batch = ac.load_batch(path)
            rows = rows_from_batch(batch, industry=args.industry)
            batch_id = Path(path).stem
            stats = upsert(conn, rows, batch_id=batch_id)
            # ★ 这一批**真的带了详情**的，要顺手记下「我们看过了」——
            #   不然刷新队列会把刚看过的行当成"从没取过"，跑到队首再取一遍。
            #   记的是 `batch.details` 里的键（真的拿到了的），**不是本批全部商品**：
            #   `attach_details` 已经把"请求了但没拿到"的排除在 `details` 之外。
            arrived = sorted(batch.details)
            if arrived:
                mark_details_fetched(conn, arrived, industry=args.industry)
            print(f"{Path(path).name} → {stats.summary()}"
                  + (f"　·　详情层已记 {len(arrived)} 条「看过」" if arrived else ""))
        print()
        print(render_table_overview(conn))
    finally:
        conn.close()
    print()
    print(f"档案库：{db_path}")
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(_main(sys.argv))
