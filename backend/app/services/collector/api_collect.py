"""按关键词采集同行商品（走官方 `searchoffer` 接口）。

## 为什么需要这一层

`ai_shopkeeper.search_offers()` 已经能拿回 20 条，但**「能拿 20 条」不等于「一条采集能力」**。
中间差三件事，这个模块就是把它们做出来：

### ① 同词多轮 —— 因为位置不稳定，而且这反过来是好事

实测（2026-09-17）：同一个关键词连搜两次，
**20 条里只有第 1 位相同**，13 条只在其中一次出现，连集合都不一样。

这说明它不是"平台搜索排名"，而是**推荐/召回** —— 每次从更大的池子里抽 20 条。
所以：

* ❌ **不能**把返回顺序当「排名」用（原计划的「前排 vs 后排」统计因此不成立）；
* ✅ **但每轮抽的不一样，意味着多轮合并的覆盖面比单次 20 条大得多。**

### ② 合并去重 + `hit_rounds`（本次实测的意外收获）

既然"排在第几位"不可靠，那「**被多轮反复抽中**」就成了一个更硬的信号 ——
它至少说明这个商品在这个词下**稳定地进入了召回集**，而不是只被抽中一次。

所以合并时按 `offerId` 去重，并记录 `hit_rounds`。
**但它也不是排名** —— 报告里必须连样本量一起说（"12 轮里出现 9 次，样本 12 轮"）。

### ③ 类目过滤 —— 因为接口是"选品找货"语义，会掺进非同行

实测：搜「食品类包装盒」返回一堆**塑料餐盒、保鲜盒、不锈钢饭盒**；
搜「茶叶礼盒」返回的是**卖茶叶的成品**（类目「食品酒水 > 茶叶 > 红茶」）。

所以按 `categoryListName` 前缀过滤（默认只要「包装」这一类）。
**⚠️ 但过滤必须报出计数与分布** —— 静默丢数据比丢掉更坏：
读的人会以为「这个词下就这么多家」，而实际上是我们悄悄扔掉了一半。
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from html import escape as _esc
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from app.services.collector import ai_shopkeeper as ask
from app.services.collector import archive as ar
from app.services.collector import offer_detail as od
from app.services.collector.offer_detail import DetailResult, Merchant, OfferDetail

# 默认只要落在这几个大类目前缀下的（对本行业包就是「包装」那一支）。
# 做成参数而不是写死 —— 换个行业就得换，写死会变成一处沉默的错。
DEFAULT_CATEGORY_PREFIXES: tuple[str, ...] = ("包装",)

# 轮次之间的间隔。**不是为了绕风控**（走的是官方接口，平台按 QPS 管），
# 而是不给对方添无谓的瞬时压力。要调速就调这个。
DEFAULT_ROUND_INTERVAL = 2.5

# ⚠️ **默认输出目录必须是绝对路径**（基于模块位置算，不看当前工作目录）。
#
# 这里踩过一次，和 `--user-data-dir` 那次是同一类坑：
# 原来写的是相对路径 `"backend/data/storage"`，
# 从项目根跑就对（`backend/data/storage`），从 `backend/` 里跑就变成
# `backend/backend/data/storage` —— **文件照样写成、不报错**，只是位置不对，
# 下次去读的人会找不到，而报告里那行"结果已写到 …"看着完全正常。
DEFAULT_OUT_DIR = Path(__file__).resolve().parents[3] / "data" / "storage"



@dataclass
class MergedOffer:
    """多轮合并后的一个商品。"""

    offer_id: str
    title: str
    price: str
    image: str
    stats: Mapping[str, Any]
    hit_rounds: int = 0
    """**被几轮抽中** —— 位置不可靠时的替代信号。

    ⚠️ 它不是排名，也不是"热度"：只能说"这个词下它稳定进入召回集"。
    报告里必须连同**总轮数**一起说，否则读者会把它当绝对量。
    """
    first_position: int | None = None
    """第一次被抽中时排在第几位。**仅供参考** —— 位置不稳定，别拿它排序。"""
    positions: list[int] = field(default_factory=list)
    """每一轮里它出现在第几位（用于事后检查位置到底有多不稳）。"""

    @property
    def category(self) -> str:
        return str(self.stats.get("categoryListName") or "")

    @property
    def category_leaf(self) -> str:
        return str(self.stats.get("categoryName") or "")

    @property
    def downstream_offer(self) -> str:
        """铺货数（**约数**，原样返回，不转数字）。"""
        return ask.parse_count(self.stats.get("downstreamOffer")).raw


@dataclass
class CollectResult:
    keyword: str
    rounds: int
    raw_total: int
    """所有轮次的原始条数之和（含重复）。"""
    unique_total: int
    """去重后的条数。"""
    kept: list[MergedOffer]
    dropped_by_category: int
    dropped_category_shapes: dict[str, int]
    """被滤掉的都是些什么类目 → 计数。

    **报出来是必须的**：否则读的人会以为"这个词下就这么多家"，
    而实际上是我们悄悄扔掉了一批。
    """
    rounds_failed: int = 0
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- 纯函数

def _segments(text: str) -> list[str]:
    return [s.strip() for s in (text or "").split(">") if s.strip()]


def _matches_prefix(category_list: str, prefixes: Sequence[str]) -> bool:
    """`categoryListName`（形如 `包装 > 食品包装 > 烘焙包装`）是否落在给定前缀下。

    **按 `>` 分段的整段前缀匹配**，不是裸 `startswith` ——
    裸比会让「包装袋」这种以「包装」开头的**别的类目**混进来，
    而混进来**只是让"有多少家"变多，看起来完全正常**。

    两种写法，逻辑统一：
        `"包装"`             → 比顶层段
        `"包装 > 食品包装"`   → 比二级路径前缀
    """
    cat_segs = _segments(category_list)
    if not cat_segs:
        return False
    for prefix in prefixes:
        prefix_segs = _segments(prefix)
        if prefix_segs and cat_segs[: len(prefix_segs)] == prefix_segs:
            return True
    return False


def prefixes_from_pack(slug: str) -> tuple[str, ...]:
    """从**行业包**读类目前缀 —— 那是这套白名单的权威来源。

    ★ **读不到就抛错，绝不静默退回"不过滤"。**
    静默退回的后果是噪音全混进来，而报告**看起来只是"结果更丰富"** ——
    没有人会去查"为什么这次多了 20 条"。

    （这条和 `require_confirmed()` 是同一个思路：**前置条件不满足时拒绝启动，
    而不是降级运行**。）
    """
    from app.services.collector.industry_pack import load_pack

    pack = load_pack(slug)
    prefixes = pack.category_prefixes.as_tuple()
    if not prefixes:
        raise ValueError(
            f"行业包「{slug}」里没有 `category_prefixes.include` —— "
            "采集需要它来过滤跨行业噪音。请先在行业包里补上，别用不过滤的方式跑。"
        )
    return prefixes


def merge_rounds(payloads: Sequence[Mapping[str, Any]]) -> tuple[list[MergedOffer], int]:
    """把多轮的 `model` 合并成去重后的列表。返回 `(列表, 原始条数)`。

    **纯函数**：不碰网络、不碰时钟，所以可以直接喂假数据测。
    """
    merged: dict[str, MergedOffer] = {}
    raw_total = 0

    for payload in payloads:
        data = payload.get("data") if isinstance(payload, Mapping) else None
        if not isinstance(data, Mapping):
            continue
        for position, (offer_id, item) in enumerate(data.items(), 1):
            raw_total += 1
            if not isinstance(item, Mapping):
                continue
            key = str(item.get("offerId") or offer_id)

            offer = merged.get(key)
            if offer is None:
                stats = item.get("stats") if isinstance(item.get("stats"), Mapping) else {}
                offer = MergedOffer(
                    offer_id=key,
                    title=str(item.get("title") or ""),
                    price=str(item.get("price") or ""),
                    image=str(item.get("image") or ""),
                    stats=stats,
                    first_position=position,
                )
                merged[key] = offer
            offer.hit_rounds += 1
            offer.positions.append(position)

    # 排序只为了**让报告稳定可读**（同一批数据跑两次顺序一致），
    # 不是"谁在前谁更重要" —— 那件事这个接口给不了。
    result = sorted(merged.values(), key=lambda o: (-o.hit_rounds, o.offer_id))
    return result, raw_total


def filter_by_category(
    offers: Sequence[MergedOffer],
    prefixes: Sequence[str] = DEFAULT_CATEGORY_PREFIXES,
) -> tuple[list[MergedOffer], int, dict[str, int]]:
    """按类目前缀过滤。返回 `(留下的, 滤掉几条, 被滤掉的类目分布)`。

    ⚠️ **前缀为空时不过滤**（返回全量）—— 而不是"全丢掉"。
    一个默认值选错就把整批数据丢光，是这里最容易犯的错。
    """
    if not prefixes:
        return list(offers), 0, {}

    kept: list[MergedOffer] = []
    dropped: dict[str, int] = {}
    for offer in offers:
        if _matches_prefix(offer.category, prefixes):
            kept.append(offer)
        else:
            # 记"长什么样"而不是"哪一条"，免得报告被一堆标题淹掉；
            # 类目分布才看得出该不该放宽前缀。
            shape = offer.category or "（没有类目信息）"
            dropped[shape] = dropped.get(shape, 0) + 1
    return kept, sum(dropped.values()), dropped


# ---------------------------------------------------------------- 编排

def collect_keyword(
    keyword: str,
    *,
    rounds: int = 3,
    ak: str,
    interval: float = DEFAULT_ROUND_INTERVAL,
    prefixes: Sequence[str] = DEFAULT_CATEGORY_PREFIXES,
    call: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_round: Callable[[int, int, int], None] | None = None,
) -> CollectResult:
    """一个关键词采 `rounds` 轮，合并去重，按类目过滤。

    `call` / `sleep` / `on_round` 都可注入 —— 测试里换成假的，
    就能在毫秒内验证「12 轮里出现 9 次」这种结论，不用真等半小时。

    **单轮失败不中断整体**：采集是长任务，一轮坏了就整批丢掉太浪费 ——
    已采到的那些仍然有价值。失败轮数记在 `rounds_failed` 里，
    **报告里要显示出来**（否则读者会以为"这就是全部"）。
    """
    if rounds < 1:
        raise ValueError("rounds 至少是 1")

    caller = call or ask.call
    payloads: list[Mapping[str, Any]] = []
    failed = 0
    notes: list[str] = []

    for index in range(rounds):
        try:
            result = caller(
                "/1688claw/skill/searchoffer",
                {"query": keyword, "channel": ""},
                ak=ak,
                timeout=30.0,
            )
            model = getattr(result, "model", None) or {}
            if isinstance(model, Mapping):
                payloads.append(model)
            else:
                failed += 1
        except Exception as error:  # noqa: BLE001  单轮失败不影响其余轮次
            failed += 1
            notes.append(f"第 {index + 1} 轮失败：{type(error).__name__}: {str(error)[:120]}")
        if on_round is not None:
            on_round(index + 1, rounds, failed)
        if index < rounds - 1 and interval > 0:
            sleep(interval)

    merged, raw_total = merge_rounds(payloads)
    kept, dropped, shapes = filter_by_category(merged, prefixes)

    if failed:
        notes.append(
            f"有 {failed} 轮没成功 —— 上面的条数**不含**这些轮，"
            "别把它当成这个词的全部结果"
        )
    if not prefixes:
        notes.append("没有给类目前缀，所以没过滤 —— 结果里会混进非同行的商品")

    return CollectResult(
        keyword=keyword,
        rounds=rounds,
        raw_total=raw_total,
        unique_total=len(merged),
        kept=kept,
        dropped_by_category=dropped,
        dropped_category_shapes=shapes,
        rounds_failed=failed,
        notes=notes,
    )


@dataclass
class CrossEntry:
    """一个商品 + 它在哪些词下被抽中 + **每个词里各命中几轮**。

    ★ **为什么不能只留一个 `hit_rounds`**（这是一次真实的坑）：
    合并时若沿用"第一次遇到它时"的那个 `hit_rounds`，跨词商品的命中轮数就
    **取决于词的处理顺序** —— 先跑「食品类包装盒」还是先跑「茶叶包装盒」，
    同一个商品会得出不同的数。而报告上它看起来**就是个确定值**，
    没有任何地方会提示"这个数跟跑的顺序有关"。

    所以按词分开存；展示时：
    * 只出现在 1 个词下 → 直接给「x/y 轮命中」（含义明确）；
    * 出现在多个词下 → 给逐词的命中，**不合成一个数**（合成出来的是假的）。
    """

    offer: MergedOffer
    hits_by_word: dict[str, int] = field(default_factory=dict)
    """词 → 该词里命中了几轮。dict 保持插入顺序 = 词库顺序。"""
    rounds_by_word: dict[str, int] = field(default_factory=dict)
    """词 → 该词一共跑了几轮（分母）。**存下来是为了不靠猜** ——
    统一 `--rounds` 时各词相同，但采集失败轮会记在 `rounds_failed` 上，
    分母仍取计划轮数。"""

    @property
    def words(self) -> list[str]:
        return list(self.hits_by_word)

    @property
    def word_count(self) -> int:
        """在几个关键词下被抽中。**跨词的核心信号**，且与词序无关。"""
        return len(self.hits_by_word)

    def hits_label(self) -> str:
        """给人看的「出现」一栏。

        * 1 个词：`3 轮中 2 次`
        * 多个词：`2 个词`（逐词命中放 `hits_detail()`，不塞进单元格）
        """
        if self.word_count == 1:
            word, hits = next(iter(self.hits_by_word.items()))
            total = self.rounds_by_word.get(word, 0)
            return f"{total} 轮中 {hits} 次"
        return f"{self.word_count} 个词"

    def hits_detail(self) -> str:
        """逐词命中，形如 `食品类包装盒 2/3、茶叶包装盒 1/3`。"""
        return "、".join(
            f"{w} {self.hits_by_word[w]}/{self.rounds_by_word.get(w, 0)}"
            for w in self.hits_by_word
        )


@dataclass
class BatchResult:
    """一批关键词的结果。

    **为什么要有"跨词"这一层**：单个词内部的 `hit_rounds` 已经能说明
    「它在这个词下稳定进入召回集」；而**一个商品在多个不同的词下都被抽中**
    说明的事情更强 —— 它在**这整个行业**里是核心的，而不是恰好匹配某一个词。

    （这和 `hit_rounds` 是同一个思路往下推一层：词内靠重复，跨词靠覆盖。）
    """

    rows: list[CollectResult]
    cross_word: list[CrossEntry]
    """每个商品 + 它出现在哪些关键词下，按「出现词数」从多到少排。"""

    words: list[str] = field(default_factory=list)
    merged_dropped_shapes: dict[str, int] = field(default_factory=dict)
    """所有词合并后，**被滤掉的那些类目各有多少条**。

    ★ 这一栏是拿来**验过滤本身对不对**的：只有看见"滤掉的是什么"，
    才能判断是"滤掉了噪音"还是"滤掉了正主"。
    （实测就靠它发现：「化妆品类包装盒」滤掉的绝大多数是**化妆收纳盒** ——
    那是桌面收纳用品、不是包装盒，所以滤得对；但这也说明**那个词效率很差**。）
    """

    details: dict[str, OfferDetail] = field(default_factory=dict)
    """**详情层（L2）的补充**，按商品号索引。可选 —— 没有它报告照样出得来，
    只是「店铺 / 成立年份 / 经营模式」那几栏会空着。

    为什么不另开一个对象装它：**它描述的正是"同一批商品"**，
    而且渲染一份报告同时需要两层。分成两个对象之后，`--render-only` 就得记得带两个文件 ——
    而"忘了带"的后果是**报告悄悄少几栏**，不报错。
    """
    reference_year: int | None = None
    """算「经营多少年」用的参考年。**落盘存下来**，不靠渲染时读系统时钟 ——
    否则同一份数据今天导和明年导，年限会自己变，而差异只有一个数字。"""
    detail_note: str = ""
    """详情层留下的提示（如"N 件没拿到详情"）。**报告里要显示出来** ——
    悄声少几件，读的人只会以为"这家没数据"。"""

    @property
    def detail_coverage(self) -> float | None:
        """详情层覆盖了几成。"""
        if not self.cross_word:
            return None
        return len(self.details) / len(self.cross_word)

    def detail_of(self, offer_id: str) -> OfferDetail | None:
        return self.details.get(str(offer_id))

    @property
    def kept_ratio(self) -> float | None:
        """整体产出率 = 过滤后 / 去重后。**衡量"这批词捞到多少是同行"**。"""
        total_unique = sum(r.unique_total for r in self.rows)
        if not total_unique:
            return None
        return sum(len(r.kept) for r in self.rows) / total_unique

    @property
    def total_raw(self) -> int:
        return sum(r.raw_total for r in self.rows)

    @property
    def total_kept_unique(self) -> int:
        return len(self.cross_word)

    @property
    def total_dropped(self) -> int:
        return sum(r.dropped_by_category for r in self.rows)

    @property
    def failed_rounds(self) -> int:
        return sum(r.rounds_failed for r in self.rows)


def batch_from_rows(rows: Sequence[CollectResult]) -> BatchResult:
    """把若干个词的 `CollectResult` 汇总成 `BatchResult`。

    **抽出来是为了两条路共用**：`collect_batch()`（真采）与单关键词路径
    （`save()` / `render_batch_html()` 只拿到一个 `CollectResult`）。
    两条路各写一遍汇总，迟早会分叉，而分叉出来的是"报告里少了一栏"这种
    **不报错的错**。

    纯函数：不联网、不碰时钟、不写盘。
    """
    order: dict[str, CrossEntry] = {}
    for row in rows:
        for offer in row.kept:
            entry = order.get(offer.offer_id)
            if entry is None:
                entry = CrossEntry(offer=offer)
                order[offer.offer_id] = entry
            # ★ 按词累加，而不是"首次遇到就定下来" —— 后者会让命中轮数
            #   取决于词的处理顺序（见 `CrossEntry` 的说明）。
            entry.hits_by_word[row.keyword] = offer.hit_rounds
            entry.rounds_by_word[row.keyword] = row.rounds

    cross = sorted(order.values(), key=lambda e: (-e.word_count, e.offer.offer_id))
    merged_shapes: dict[str, int] = {}
    for row in rows:
        for shape, count in row.dropped_category_shapes.items():
            merged_shapes[shape] = merged_shapes.get(shape, 0) + count
    return BatchResult(
        rows=list(rows), cross_word=cross, words=[r.keyword for r in rows],
        merged_dropped_shapes=merged_shapes,
    )


def attach_details(
    batch: BatchResult,
    result: DetailResult,
    *,
    reference_year: int,
) -> BatchResult:
    """把详情层结果挂到批次上。**原地改并返回同一个对象**（调用处通常紧接着就渲染）。

    `reference_year` 必须显式给 —— 它是"经营多少年"的参照点，
    读系统时钟会让同一份数据明年导出的年限和现在不一样（而只差一个数字）。
    """
    batch.details = dict(result.details)
    batch.reference_year = int(reference_year)
    if result.missing:
        batch.detail_note = (
            f"详情层有 {len(result.missing)} 件没拿到（不是「这家没有」，是我们没拿到）"
        )
    return batch


def collect_batch(
    words: Sequence[str],
    *,
    rounds: int = 3,
    ak: str,
    interval: float = DEFAULT_ROUND_INTERVAL,
    prefixes: Sequence[str] = DEFAULT_CATEGORY_PREFIXES,
    call: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_word: Callable[[str, int, int], None] | None = None,
    on_round: Callable[[str, int, int], None] | None = None,
) -> BatchResult:
    """多个关键词各采 `rounds` 轮，并**跨词合并**。

    `on_word` 每跑完一个词回调一次；`on_round` 每跑完**一轮**回调一次。

    ★ 为什么两个都要：拿它做"给人看的进度"时，**按词太粗** ——
    一个词要跑 3 轮、轮间隔 2.5 秒，5 个词的进度会一次跳 20%。
    而采集是长任务，"进度长时间不动"会让人以为它卡住了、然后去重启
    （重启的后果是并发跑两份、配额翻倍、档案里 `seen_batches` 虚增）。
    """
    rows: list[CollectResult] = []

    for index, word in enumerate(words):
        row = collect_keyword(
            word, rounds=rounds, ak=ak, interval=interval,
            prefixes=prefixes, call=call, sleep=sleep,
            on_round=(None if on_round is None
                      else (lambda done, total, failed, _w=word: on_round(_w, done, total))),
        )
        rows.append(row)
        if on_word is not None:
            on_word(word, index + 1, len(words))

    return batch_from_rows(rows)


def render_batch(batch: BatchResult, *, limit: int = 20) -> str:
    """给上面看的一页汇总。

    **数字旁边永远跟着口径**：每个词都写清"去重了多少、过滤掉多少"，
    否则「一共 96 条」会被读成「这个行业有 96 家」—— 那是两件事。
    """
    lines: list[str] = []
    add = lines.append

    add("=" * 78)
    add(f"同行信息表　关键词 {len(batch.words)} 个　每个词 {batch.rows[0].rounds if batch.rows else 0} 轮")
    add("=" * 78)
    add("")
    add(f"{'关键词':<18}{'轮次':<8}{'原始':<7}{'去重':<7}{'过滤后':<8}{'产出率':<8}被滤掉")
    add("-" * 82)
    for row in batch.rows:
        ok = f"{row.rounds - row.rounds_failed}/{row.rounds}"
        # ★ 产出率 = 过滤后 / 去重后 —— **它衡量"这个词捞到多少是同行"**。
        # 低的词（实测「化妆品类包装盒」只有 12%）不是"采不到"，
        # 是**这个词在平台上主要被搜来买别的东西**（那次是化妆收纳盒）。
        ratio = (len(row.kept) / row.unique_total) if row.unique_total else None
        add(
            f"{row.keyword[:16]:<18}{ok:<8}{row.raw_total:<7}"
            f"{row.unique_total:<7}{len(row.kept):<8}"
            f"{(f'{ratio:.0%}' if ratio is not None else '-'):<8}{row.dropped_by_category}"
        )
    add("-" * 82)
    overall = batch.kept_ratio
    add(
        f"{'合计':<18}{'':<8}{batch.total_raw:<7}{'':<7}"
        f"{sum(len(r.kept) for r in batch.rows):<8}"
        f"{(f'{overall:.0%}' if overall is not None else '-'):<8}{batch.total_dropped}"
    )
    add("")
    add(f"**跨词合并后共 {batch.total_kept_unique} 个不同商品**"
        f"（同一商品在多个词下出现只算一次）")
    add("**产出率 = 过滤后 / 去重后**：低不代表采不到，而是**这个词在平台上被搜来买别的东西**。")
    if batch.failed_rounds:
        add(f"⚠️ 有 {batch.failed_rounds} 轮没成功 —— 上面的条数**不含**这些轮。")
    add("")

    if batch.merged_dropped_shapes:
        add("=== 被滤掉的都是些什么（合并全部词）===")
        add("**这一栏是用来验过滤本身对不对的** —— 看见「滤掉的是什么」，"
            "才能判断是滤掉了噪音、还是滤掉了正主。")
        add("")
        for shape, count in sorted(batch.merged_dropped_shapes.items(), key=lambda kv: -kv[1])[:12]:
            add(f"  {count:>4} 条  {shape}")
        add("")

    multi = [e for e in batch.cross_word if e.word_count >= 2]
    add(f"=== 出现在 2 个以上关键词下的商品（{len(multi)} 个）===")
    add("**这是比单词内「出现次数」更硬的信号** —— 说明它在这整个行业里是核心的，"
        "不是恰好匹配某一个词。")
    add("")
    if multi:
        add(f"{'#':<4}{'词数':<6}{'标题':<32}{'价格':<9}{'30天销量':<10}{'铺货':<6}类目")
        add("-" * 116)
        for i, entry in enumerate(multi[:limit], 1):
            offer = entry.offer
            add(
                f"{i:<4}{entry.word_count:<6}{offer.title[:30]:<32}{offer.price:<9}"
                f"{ask.parse_count(offer.stats.get('last30DaysSales')).raw:<10}"
                f"{offer.downstream_offer:<6}{offer.category[:24]}"
            )
        add("")
        add("（上面这些商品合起来涉及的关键词：" +
            "、".join(sorted({w for e in multi[:limit] for w in e.words}))[:160] + "…）")
    else:
        add("（一个都没有 —— 说明各词之间的召回重叠很小）")
    return "\n".join(lines)


# ================================================================ HTML 导出
#
# 这一节存在的**唯一理由**：S-1 的门槛原文是「**非技术的人打开就能看、能直接用**」。
# 终端里那张对齐表格和那个 JSON，是给写代码的人看的 —— 拿去汇报看不了。
#
# 三条硬约束：
#   ① **自包含**：不引任何外部资源（无 CDN、无外部字体、无远程图片、无外链脚本）。
#      双击就能开，断网也能开。远程图片**故意不放** —— 主图是外链资源，
#      一旦引进来，这份文件就变成"半联网才能看"，而且脱离环境后只剩一堆破图。
#   ② **口径跟着数字走**：每个会被人误读的数，旁边必须有一句它是什么意思。
#      这份文件离开我之后，读它的人不会被我在旁边纠正。
#   ③ **缺的东西要写出来，而且要写清"为什么缺、下次能不能自动拿到"**：
#      第 7 节按「接口两层 / 页面路（要人过一次滑块）/ 这份报告里没有」分档列出每一栏。
#      只写"没有"是不够的 —— 读的人会把"这次没采到"当成"这家没有"，
#      或者反过来，把"要人过门"当成"永远拿不到"（1.14 补的就是这一条）。

# 商品详情页地址。**这是按 offerId 拼出来的，不是接口给的** ——
# 所以页脚必须如实说明，不能让读的人以为它是采回来的。
DETAIL_URL_TEMPLATE = "https://detail.1688.com/offer/{offer_id}.html"

# 价格分档（元）。**只用于"这一批货都什么价位"的分布**，不是任何平台标准。
PRICE_BUCKETS: tuple[tuple[float, float | None, str], ...] = (
    (0.0, 1.0, "不到 1 元"),
    (1.0, 3.0, "1 – 3 元"),
    (3.0, 5.0, "3 – 5 元"),
    (5.0, 10.0, "5 – 10 元"),
    (10.0, 20.0, "10 – 20 元"),
    (20.0, None, "20 元以上"),
)

_BATCH_HTML_CSS = """
  :root {
    --ink: #1F2328; --ink-soft: #5B6470; --ink-faint: #98A1AD;
    --line: #E3E6EA; --line-soft: #F0F1F3;
    --ok: #0F6E56; --ok-bg: #E1F5EE;
    --run: #185FA5; --run-bg: #E6F1FB;
    --warn: #8A5A00; --warn-bg: #FBF3E2;
    --stop: #A32D2D; --stop-bg: #FCEBEB;
    --bg: #F5F6F8;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 32px 28px 64px; background: var(--bg); color: var(--ink);
    font: 14px/1.65 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
  }
  .wrap { max-width: 1500px; margin: 0 auto; }
  h1 { margin: 0 0 6px; font-size: 25px; font-weight: 600; letter-spacing: .3px; }
  .lede { color: var(--ink-soft); font-size: 14px; margin: 0 0 4px; }
  .stamp { color: var(--ink-faint); font-size: 12.5px; margin: 0 0 22px; }
  h2 { font-size: 17px; font-weight: 600; margin: 34px 0 4px; }
  h2 .tag {
    font-size: 12px; font-weight: 400; color: var(--ink-faint);
    margin-left: 8px; letter-spacing: 0;
  }
  .h2note { color: var(--ink-soft); font-size: 13px; margin: 0 0 12px; }
  .card {
    background: #fff; border: 1px solid var(--line); border-radius: 14px;
    padding: 18px 20px; margin: 0 0 6px;
  }

  /* --- 必须先知道的三件事 --- */
  .rules { display: grid; gap: 10px; margin: 0 0 8px; }
  .rule {
    display: flex; gap: 11px; align-items: flex-start;
    background: var(--warn-bg); border: 1px solid #EEDFBE; border-radius: 12px;
    padding: 12px 15px; color: #4A3600; font-size: 13.5px;
  }
  .rule b { font-weight: 600; }
  .rule .n {
    flex: 0 0 20px; height: 20px; width: 20px; border-radius: 50%;
    background: var(--warn); color: #fff; font-size: 12px; line-height: 20px;
    text-align: center; margin-top: 1px;
  }
  .rule.ok { background: var(--ok-bg); border-color: #BFE6D8; color: #0B4C3C; }
  .rule.ok .n { background: var(--ok); }

  /* --- 概览数字 --- */
  .kpis { display: flex; flex-wrap: wrap; gap: 12px; margin: 0 0 6px; }
  .kpi {
    flex: 1 1 150px; background: #fff; border: 1px solid var(--line);
    border-radius: 14px; padding: 14px 16px 13px;
  }
  .kpi .v { font-size: 26px; font-weight: 600; line-height: 1.15; }
  .kpi .k { font-size: 12.5px; color: var(--ink-soft); margin-top: 3px; }
  .kpi .h { font-size: 11.5px; color: var(--ink-faint); margin-top: 5px; line-height: 1.45; }
  .kpi.hi .v { color: var(--ok); }
  .kpi.dim .v { color: var(--ink-soft); }

  /* --- 表格 --- */
  .scroll { overflow-x: auto; background: #fff; border: 1px solid var(--line); border-radius: 14px; }
  table { border-collapse: separate; border-spacing: 0; width: 100%; font-size: 13px; }
  th, td { padding: 8px 8px; text-align: left; vertical-align: top; }
  thead th {
    position: sticky; top: 0; z-index: 2; background: #FAFBFC;
    border-bottom: 1px solid var(--line); font-weight: 600; color: var(--ink-soft);
    font-size: 12.5px; white-space: nowrap;
  }
  tbody td { border-bottom: 1px solid var(--line-soft); }
  tbody tr:last-child td { border-bottom: 0; }
  tbody tr:hover td { background: #FAFBFC; }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .rank { color: var(--ink-faint); font-variant-numeric: tabular-nums; }
  .title-cell { min-width: 250px; max-width: 360px; }
  .title-cell a { color: var(--run); text-decoration: none; font-weight: 500; }
  .title-cell a:hover { text-decoration: underline; }
  .shop { min-width: 172px; max-width: 240px; }
  .shop b { font-weight: 600; font-size: 12.5px; }
  .kind { min-width: 132px; }
  .sub.warn { color: var(--warn); font-weight: 500; }
  .cat { color: var(--ink-soft); font-size: 12px; }
  .id { color: var(--ink-faint); font-size: 11.5px; font-variant-numeric: tabular-nums; }
  .url { font: 11.5px/1.5 ui-monospace, Consolas, monospace; color: var(--ink-faint); word-break: break-all; max-width: 210px; }
  .none { color: var(--ink-faint); }
  .pill {
    display: inline-block; border-radius: 999px; padding: 2px 9px;
    font-size: 11.5px; font-weight: 600; white-space: nowrap;
  }
  .pill.multi { background: var(--ok-bg); color: var(--ok); }
  .pill.single { background: var(--line-soft); color: var(--ink-soft); }
  .sub { display: block; font-size: 11px; color: var(--ink-faint); font-weight: 400; }
  tfoot td { border-top: 1px solid var(--line); font-weight: 600; background: #FAFBFC; }

  /* --- 条形分布 --- */
  .bars { display: grid; gap: 7px; }
  .bar-row { display: flex; align-items: center; gap: 10px; font-size: 13px; }
  .bar-row .lab { flex: 0 0 240px; color: var(--ink); }
  .bar-row .track { flex: 1 1 auto; background: var(--line-soft); border-radius: 4px; height: 15px; overflow: hidden; }
  .bar-row .fill { height: 100%; background: var(--run); border-radius: 4px; }
  .bar-row.dropped .fill { background: #B9C0C9; }
  .bar-row .cnt { flex: 0 0 62px; text-align: right; color: var(--ink-soft); font-variant-numeric: tabular-nums; }

  /* --- 缺栏说明 --- */
  ul.gaps { margin: 6px 0 0; padding-left: 20px; }
  ul.gaps li { margin: 5px 0; color: var(--ink-soft); }
  ul.gaps b { color: var(--ink); font-weight: 600; }
  ul.have { margin: 6px 0 0; padding-left: 20px; }
  ul.have li { margin: 5px 0; color: var(--ink-soft); }
  ul.have b { color: var(--ink); font-weight: 600; }

  .foot {
    margin-top: 30px; padding-top: 16px; border-top: 1px solid var(--line);
    color: var(--ink-faint); font-size: 12.5px; line-height: 1.75;
  }
  .foot b { color: var(--ink-soft); font-weight: 600; }
  .toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 0 0 10px; }
  .toolbar input[type=search] {
    flex: 0 1 280px; padding: 8px 12px; border: 1px solid var(--line);
    border-radius: 9px; font: 13px inherit; color: var(--ink); background: #fff;
  }
  .toolbar label { font-size: 13px; color: var(--ink-soft); display: flex; gap: 6px; align-items: center; }
  .toolbar .count { font-size: 12.5px; color: var(--ink-faint); }
  .empty-hint { display: none; padding: 14px; color: var(--ink-faint); font-size: 13px; }

  @media print {
    body { background: #fff; padding: 0; }
    .toolbar { display: none; }
    .card, .scroll, .kpi { border-color: #CCC; }
    thead th { position: static; }
    a { color: #000; text-decoration: none; }
  }
"""

_BATCH_HTML_JS = """
(function () {
  var box = document.getElementById('q');
  var only = document.getElementById('only-multi');
  var rows = Array.prototype.slice.call(document.querySelectorAll('#offers tbody tr'));
  var counter = document.getElementById('shown');
  var hint = document.getElementById('no-match');
  if (!box || !rows.length) { return; }

  function apply() {
    var q = (box.value || '').trim().toLowerCase();
    var multi = only && only.checked;
    var shown = 0;
    rows.forEach(function (tr) {
      var okText = !q || (tr.getAttribute('data-search') || '').indexOf(q) >= 0;
      var okMulti = !multi || tr.getAttribute('data-multi') === '1';
      var on = okText && okMulti;
      tr.style.display = on ? '' : 'none';
      if (on) { shown += 1; }
    });
    if (counter) { counter.textContent = '显示 ' + shown + ' / ' + rows.length + ' 条'; }
    if (hint) { hint.style.display = shown ? 'none' : 'block'; }
  }

  box.addEventListener('input', apply);
  if (only) { only.addEventListener('change', apply); }
  apply();
})();
"""


# ---------------------------------------------------------------- 小工具

def offer_url(offer_id: str) -> str:
    """按 offerId 拼出商品页地址。

    ⚠️ **这是拼的，不是接口给的** —— 所以它能不能打开，本模块**不声称**。
    页脚必须把这句说出来。
    """
    return DETAIL_URL_TEMPLATE.format(offer_id=offer_id)


def _price_number(raw: Any) -> float | None:
    """把价格读成数字；读不出来返回 `None`（**不猜、不填 0**）。

    填 0 会让价格分布里混进一批假零点，而那些零点看起来完全正常 ——
    这条与 `ai_shopkeeper.parse_count` 是同一个理由。
    """
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _fmt_price(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.2f}".rstrip("0").rstrip(".") if value % 1 else f"{value:.2f}"


def _fmt_ratio(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def price_summary(offers: Sequence[Any]) -> dict[str, Any]:
    """这一批商品的价格分布。**只统计能读成数字的**，读不出的报个数。

    `min/median/max` 都标着"本批 N 条"的口径 —— 它是**这批样品**的分布，
    不是"这个行业的价格带"（样本量不够，那是 S-2 之后才谈的事）。
    """
    values = sorted(v for v in (_price_number(o.price) for o in offers) if v is not None)
    missing = len(offers) - len(values)
    buckets: list[dict[str, Any]] = []
    for low, high, label in PRICE_BUCKETS:
        count = sum(1 for v in values if v >= low and (high is None or v < high))
        buckets.append({"label": label, "count": count})
    if not values:
        return {"n": 0, "missing": missing, "min": None, "median": None,
                "max": None, "buckets": buckets}
    middle = len(values) // 2
    median = (
        values[middle] if len(values) % 2
        else (values[middle - 1] + values[middle]) / 2
    )
    return {"n": len(values), "missing": missing, "min": values[0],
            "median": median, "max": values[-1], "buckets": buckets}


def _hits_cell(entry: CrossEntry) -> str:
    """「出现」这一栏。

    ★ 跨词商品**不给单一的命中轮数** —— 它有多个不同的值，
    合成一个数是假的（见 `CrossEntry`）。
    """
    if entry.word_count == 1:
        return (f'<span class="pill single">{_esc(entry.hits_label())}</span>'
                f'<span class="sub">{_esc(entry.hits_detail())}</span>')
    return (f'<span class="pill multi">{entry.word_count} 个词</span>'
            f'<span class="sub">{_esc(entry.hits_detail())}</span>')


def _bars(rows: Sequence[tuple[str, int]], *, dropped: bool = False) -> str:
    peak = max((c for _, c in rows), default=0) or 1
    cls = "bar-row dropped" if dropped else "bar-row"
    out = ['<div class="bars">']
    for label, count in rows:
        width = max(2.0, count / peak * 100.0) if count else 0.0
        out.append(
            f'<div class="{cls}"><span class="lab">{_esc(label)}</span>'
            f'<span class="track"><i class="fill" style="width:{width:.1f}%"></i></span>'
            f'<span class="cnt">{count} 条</span></div>'
        )
    out.append("</div>")
    return "".join(out)


# ---------------------------------------------------------------- 主体

def render_batch_html(
    batch: BatchResult,
    *,
    generated_at: str | None = None,
    pack_name: str = "",
    source_file: str = "",
    account: str = "",
    limit: int | None = None,
) -> str:
    """把一批采集结果渲染成**一页自包含 HTML**。

    `generated_at` 可注入 —— 测试里给固定值，输出就完全可复现
    （报告类产物"同输入两次逐字一致"是本项目的既有口径）。
    """
    stamp = generated_at or time.strftime("%Y-%m-%d %H:%M:%S")
    offers = [e.offer for e in batch.cross_word]
    rows = batch.cross_word if limit is None else batch.cross_word[:limit]
    overall = batch.kept_ratio
    rounds_done = sum(r.rounds - r.rounds_failed for r in batch.rows)
    rounds_planned = sum(r.rounds for r in batch.rows)
    kept_sum = sum(len(r.kept) for r in batch.rows)
    multi_count = sum(1 for e in batch.cross_word if e.word_count >= 2)
    price = price_summary(offers)

    # ---- 概览数字
    kpis = [
        ("hi", f"{len(batch.words)}", "采集的关键词",
         f"每个词 {batch.rows[0].rounds if batch.rows else 0} 轮"
         + (f"（实际完成 {rounds_done}/{rounds_planned} 轮）" if rounds_done != rounds_planned else "")),
        ("", f"{batch.total_raw:,}", "接口原始返回条数",
         "多轮累加、含重复 —— 不是商品数"),
        ("", f"{sum(r.unique_total for r in batch.rows):,}", "去掉重复后的条数",
         "每个词内部去重后相加，跨词仍会重复"),
        ("hi", f"{batch.total_kept_unique:,}", "跨词合并后的同行商品",
         "同一个商品出现在几个词下，只算一次"),
        ("", f"{(f'{overall:.0%}' if overall is not None else '—')}", "产出率",
         f"过滤后 ÷ 去重后。这次滤掉 {batch.total_dropped:,} 条"),
        ("dim", f"{multi_count}", "出现在 2 个以上词下的商品",
         "比单词内命中更硬的信号（跨词都稳定进召回）"),
    ]
    kpi_html = "".join(
        f'<div class="kpi {tone}"><div class="v">{_esc(value)}</div>'
        f'<div class="k">{_esc(label)}</div>'
        f'<div class="h">{_esc(hint)}</div></div>'
        for tone, value, label, hint in kpis
    )

    # ---- 逐词明细
    per_word = []
    for row in batch.rows:
        ratio = (len(row.kept) / row.unique_total) if row.unique_total else None
        per_word.append(
            "<tr>"
            f'<td>{_esc(row.keyword)}</td>'
            f'<td class="num">{row.rounds - row.rounds_failed}<span class="sub">共 {row.rounds} 轮</span></td>'
            f'<td class="num">{row.raw_total}</td>'
            f'<td class="num">{row.unique_total}</td>'
            f'<td class="num"><b>{len(row.kept)}</b></td>'
            f'<td class="num">{"—" if ratio is None else f"{ratio:.0%}"}</td>'
            f'<td class="num none">{row.dropped_by_category}</td>'
            "</tr>"
        )
    overall_ratio = f"{overall:.0%}" if overall is not None else "—"

    # ---- 同行清单
    ref_year = batch.reference_year
    body = []
    price_mismatch = 0
    for index, entry in enumerate(rows, 1):
        offer = entry.offer
        url = offer_url(offer.offer_id)
        title = _esc(offer.title) or '<span class="none">（无标题）</span>'
        good = ask.read_ratio(offer.stats, "goodRates")
        rep = ask.read_ratio(offer.stats, "repurchaseRate")
        sold30 = ask.parse_count(offer.stats.get("last30DaysSales"))
        sold_all = ask.parse_count(offer.stats.get("totalSales"))
        listed = str(offer.stats.get("earliestListingTime") or "")
        detail = batch.detail_of(offer.offer_id)

        # 详情页价与列表页价**实测会不一样**（4/25 件）—— 只在与列表价不同的时候
        # 多显示一行。两个价都摆出来、并说清它们是两个地方给的价，
        # 比"只显示一个、读者以为它们是同一个数"要好。
        list_price = _price_number(offer.price)
        detail_price_html = ""
        if detail is not None and detail.price is not None:
            if list_price is None or abs(detail.price - list_price) > 0.005:
                price_mismatch += 1
                detail_price_html = (
                    f'<span class="sub warn">详情页 ¥{_esc(_fmt_price(detail.price))}</span>'
                )

        merchant = detail.merchant if detail is not None else None
        if detail is None:
            shop_html = '<span class="none">（没拿到详情）</span>'
            kind_html = '<span class="none">—</span>'
        else:
            shop_name = detail.shop_name or "（详情里没给商家名）"
            facts = []
            if merchant and merchant.founded_year:
                years = merchant.years_until(ref_year) if ref_year else None
                facts.append(
                    f"{merchant.founded_year} 年成立" + (f" · 约 {years} 年" if years else "")
                )
            elif merchant is not None:
                facts.append("成立年份未提供")
            if merchant and merchant.city:
                facts.append(merchant.city)
            shop_html = (
                f'<b>{_esc(shop_name)}</b>'
                + (f'<span class="sub">{_esc(" · ".join(facts))}</span>' if facts else "")
            )
            kind = []
            if merchant:
                if merchant.business_mode:
                    kind.append(merchant.business_mode)
                if merchant.factory_type:
                    kind.append(merchant.factory_type)
            strength = merchant.is_strength if merchant else ""
            strength_html = (
                f'<span class="pill {"multi" if strength == "是" else "single"}">'
                f'实力商家{"是" if strength == "是" else "否"}</span>'
                if strength else '<span class="none">实力商家未标</span>'
            )
            kind_html = (
                (f'<span class="sub" style="margin:0 0 3px">{_esc(" · ".join(kind))}</span>'
                 if kind else "")
                + strength_html
            )

        search_key = " ".join([
            offer.title, offer.category, offer.price, entry.hits_detail(),
            (detail.shop_name if detail else ""),
            (merchant.city if merchant else ""),
        ]).lower()
        body.append(
            f'<tr data-multi="{1 if entry.word_count >= 2 else 0}" '
            f'data-search="{_esc(search_key)}">'
            f'<td class="rank">{index}</td>'
            f'<td>{_hits_cell(entry)}</td>'
            f'<td class="title-cell"><a href="{_esc(url)}" target="_blank" rel="noopener">{title}</a>'
            f'<span class="id">商品号 {_esc(offer.offer_id)}</span></td>'
            f'<td class="num">{_esc(_fmt_price(list_price))}{detail_price_html}</td>'
            f'<td class="num">{_esc(sold30.raw or "—")}</td>'
            f'<td class="num">{_esc(sold_all.raw or "—")}</td>'
            f'<td class="num">{_esc(_fmt_ratio(good))}</td>'
            f'<td class="num">{_esc(_fmt_ratio(rep))}</td>'
            f'<td class="num">{_esc(offer.downstream_offer or "—")}</td>'
            f'<td class="shop">{shop_html}</td>'
            f'<td class="kind">{kind_html}</td>'
            f'<td class="cat">{_esc(offer.category or "—")}</td>'
            f'<td class="num cat">{_esc(listed[:10] or "—")}</td>'
            "</tr>"
        )

    # ---- 商家画像（详情层才有的那几栏，做个计数）
    #
    # ★ **只画"有区分度"的分布。** 实测这批 25 家**全部**是「生产加工」——
    #   把它画成一根柱子，占了一屏、信息量为零（读者会以为"图在说明什么"）。
    #   所以"全是同一个值"的字段只用一句话交代，图留给真正分得开的那两个：
    #   城市（产业带在哪）与工厂类型（谁标了、谁没标）。
    shops = [batch.detail_of(e.offer.offer_id) for e in batch.cross_word]
    real = [d for d in shops if d is not None and d.merchant is not None]
    with_year = [d for d in real if d.merchant.founded_year]  # type: ignore[union-attr]

    def _count_rows(values: list[str]) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for value in values:
            key = value or "（未标）"
            counts[key] = counts.get(key, 0) + 1
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))

    city_rows = _count_rows([d.merchant.city for d in real])[:8]  # type: ignore[union-attr]
    factory_rows = _count_rows([d.merchant.factory_type for d in real])  # type: ignore[union-attr]
    mode_rows = _count_rows([d.merchant.business_mode for d in real])  # type: ignore[union-attr]
    mode_text = (
        "、".join(f"{label} {count} 家" for label, count in mode_rows)
        if mode_rows else "（没返回）"
    )
    strength_yes = sum(1 for d in real if d.merchant and d.merchant.is_strength == "是")
    factory_known = sum(1 for d in real if d.merchant and d.merchant.factory_type)
    known_years = [
        d.merchant.years_until(ref_year) for d in with_year
        if ref_year and d.merchant and d.merchant.years_until(ref_year) is not None
    ]
    if known_years:
        ordered = sorted(known_years)
        span_text = (
            f"最短 {ordered[0]} 年、最长 {ordered[-1]} 年、"
            f"中位 {ordered[len(ordered) // 2]} 年"
        )
    else:
        span_text = "（成立年份都没有，或没有参考年）"
    # 同一家公司占了几个坑 —— 直接说明"这 N 个商品背后其实只有 M 家店"，
    # 否则"25 个商品"会被当成"25 个对手"。
    company_counts: dict[str, int] = {}
    for item in real:
        name = item.shop_name or "（无店铺名）"
        company_counts[name] = company_counts.get(name, 0) + 1
    repeat = sorted(
        ((k, v) for k, v in company_counts.items() if v > 1),
        key=lambda kv: (-kv[1], kv[0]),
    )
    shop_count = len(company_counts)

    # ---- 被滤掉的类目
    dropped_rows = sorted(batch.merged_dropped_shapes.items(), key=lambda kv: -kv[1])[:14]
    dropped_html = (
        _bars(dropped_rows, dropped=True) if dropped_rows
        else '<p class="h2note">这次没有滤掉任何东西。</p>'
    )

    # ---- 价格分布
    if price["n"]:
        price_line = (
            f'本批 <b>{price["n"]}</b> 个商品能读出价格：'
            f'最低 <b>¥{_fmt_price(price["min"])}</b>　'
            f'中位 <b>¥{_fmt_price(price["median"])}</b>　'
            f'最高 <b>¥{_fmt_price(price["max"])}</b>'
            + (f'（另有 {price["missing"]} 条没给价）' if price["missing"] else "")
        )
        price_bars = _bars([(b["label"], b["count"]) for b in price["buckets"]])
    else:
        price_line = "这一批没有可读的价格。"
        price_bars = ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>同行信息表 · {_esc(pack_name or "包装印刷")}　{_esc(stamp[:10])}</title>
<style>{_BATCH_HTML_CSS}</style>
</head>
<body>
<div class="wrap">

  <h1>同行信息表 · {_esc(pack_name or "包装印刷")}</h1>
  <p class="lede">这是从 1688 官方数据接口按关键词采回来的<b>同行在售商品</b>，
  按「被多少个关键词抽中」排序 —— 不是按销量、也不是按搜索排名。</p>
  <p class="stamp">采集时间 {_esc(stamp)}
    {"　·　采集账号 " + _esc(account) if account else ""}
    {"　·　数据文件 " + _esc(source_file) if source_file else ""}</p>

  <div class="rules">
    <div class="rule"><span class="n">1</span><span>
      <b>「出现」不是「排名」。</b>实测同一个词连搜两次，20 条里只有第 1 位相同 ——
      这个接口给的是<b>推荐/召回</b>，每轮从大池子里抽 20 条，不是固定榜单。
      所以能看的是「<b>被反复抽中</b>」（稳定进入召回集），
      <b>不能</b>把它当"排在前面 = 卖得好"。
    </span></div>
    <div class="rule"><span class="n">2</span><span>
      <b>带「+」的数字是「至少」。</b>平台给的是约数：<code>200+</code> 表示 200 以上、
      <code>&lt;10</code> 表示不到 10。表里<b>照原样显示</b>，没有换算成精确值 ——
      换算会让整批数字整体偏低，而且看起来完全正常。
    </span></div>
    <div class="rule"><span class="n">3</span><span>
      <b>产出率低 ≠ 采不到。</b>有些词在平台上<b>主要被搜来买别的东西</b>，
      返回的大量结果不是同行（这次被滤掉的都列在下面第 5 节，可以自己核）。
      这是<b>词选得好不好</b>的问题，不是采集能力的问题。
    </span></div>
    <div class="rule ok"><span class="n">✓</span><span>
      <b>每一栏都能说清从哪来。</b>价格、成交、好评、复购、铺货数、类目、上架时间，
      全部来自接口返回体；唯一的例外是「链接」—— 它按商品号拼出来，见页脚说明。
    </span></div>
  </div>

  <h2>1. 这次采了多少<span class="tag">先看规模，再看内容</span></h2>
  <p class="h2note">同一批数据里，四个数字说的是四件不同的事 ——
  它们不能互相替代，所以分开列。</p>
  <div class="kpis">{kpi_html}</div>

  <h2>2. 每个关键词的表现<span class="tag">哪几个词好用，一眼能看出来</span></h2>
  <p class="h2note">「原始」是多轮累加（含重复）；「去重」是每个词内部去掉重复；
  「过滤后」是按类目白名单筛过一次的；<b>产出率 = 过滤后 ÷ 去重后</b>。</p>
  <div class="scroll">
    <table>
      <thead><tr>
        <th>关键词</th><th class="num">成功轮次</th><th class="num">原始条数</th>
        <th class="num">去重后</th><th class="num">过滤后（同行）</th>
        <th class="num">产出率</th><th class="num">被滤掉</th>
      </tr></thead>
      <tbody>{"".join(per_word)}</tbody>
      <tfoot><tr>
        <td>合计</td>
        <td class="num">{rounds_done}<span class="sub">共 {rounds_planned} 轮</span></td>
        <td class="num">{batch.total_raw}</td>
        <td class="num">{sum(r.unique_total for r in batch.rows)}</td>
        <td class="num">{kept_sum}<span class="sub">跨词合并后 {batch.total_kept_unique}</span></td>
        <td class="num">{overall_ratio}</td>
        <td class="num">{batch.total_dropped}</td>
      </tr></tfoot>
    </table>
  </div>

  <h2>3. 同行商品清单<span class="tag">共 {len(batch.cross_word)} 个，
    {"其中 " + str(multi_count) + " 个被多个词同时抽中" if multi_count else "都是只被一个词抽中的"}</span></h2>
  <p class="h2note">「出现」一栏：绿色 = 在多个关键词下都被抽中（信号更强）；
  灰色 = 只在一个词下出现。<b>点标题会打开该商品的 1688 页面</b> ——
  要在<b>你自己已登录的浏览器</b>里看，未登录的窗口会跳到验证页。
  「单价」是<b>列表页</b>给的价；如果该商品的<b>详情页</b>价不一样，会在下面多出一行
  <span class="sub warn" style="display:inline">详情页 ¥…</span>（这次有 {price_mismatch} 件不一样）。</p>
  <div class="toolbar">
    <input type="search" id="q" placeholder="搜标题 / 店铺 / 类目 / 价格…" autocomplete="off">
    <label><input type="checkbox" id="only-multi"> 只看多词抽中的</label>
    <span class="count" id="shown"></span>
  </div>
  <div class="scroll">
    <table id="offers">
      <thead><tr>
        <th class="num">#</th><th>出现</th><th>商品标题</th><th class="num">单价<br>(元)</th>
        <th class="num">近 30 天<br>成交</th><th class="num">累计<br>成交</th>
        <th class="num">好评率</th><th class="num">复购率</th>
        <th class="num">铺货<br>商家数</th><th>店铺</th><th>类型 / 实力</th>
        <th>类目</th><th class="num">商品上架<br>时间</th>
      </tr></thead>
      <tbody>{"".join(body)}</tbody>
    </table>
    <p class="empty-hint" id="no-match">没有匹配的商品，换个词试试。</p>
  </div>
  <p class="h2note" style="margin-top:8px">
    「成交」两栏照平台原样显示（含 <code>+</code> 与 <code>&lt;</code>）。
    「铺货商家数」= 有多少下游商家在铺这个货，<b>是商品维度的数，不是店铺销量</b>。
    「商品上架时间」是<b>这个商品</b>首次上架的时间，<b>不是店铺开了几年</b> —— 两者别混。
    「店铺」用<b>公司全名</b>（比店铺简称更容易核实到工商）。
  </p>

  <h2>4. 同行都是些什么厂<span class="tag">来自详情层（L2），{len(real)}/{len(batch.cross_word)} 件有商家信息</span></h2>
  <p class="h2note">这一节回答"对手是谁"。<b>数据只覆盖本批 {len(real)} 家</b>，
  不是行业普查 —— 样本不足 30 条不下行业结论。</p>
  <div class="card">
    <p class="h2note" style="margin:0 0 10px">
      <b>{len(batch.cross_word)} 个商品背后是 {shop_count} 家店</b>
      {"（其中 " + "、".join(f"{name} 占了 {n} 个" for name, n in repeat) + "）" if repeat else ""}。<br>
      <b>经营模式：</b>{mode_text}。
      {"（都一样，就没有单独画图 —— 单值的分布图等于没画。）" if len(mode_rows) == 1 else ""}<br>
      <b>实力商家：</b>{strength_yes} 家标了「是」，{len(real) - strength_yes} 家「否」。<br>
      <b>经营年限：</b>{span_text}（按<b>公司成立年份</b>推算，截至 {ref_year or "—"} 年）。
    </p>
    <p class="h2note" style="margin:0 0 6px"><b>注册城市</b>（产业带在哪）：</p>
    {_bars(city_rows) if city_rows else '<p class="h2note">没返回城市。</p>'}
    <p class="h2note" style="margin:14px 0 6px"><b>工厂类型</b>（商家自己标的：
    {factory_known}/{len(real)} 家标了，<b>没标的不等于没有工厂</b>）：</p>
    {_bars(factory_rows) if factory_rows else '<p class="h2note">没返回工厂类型。</p>'}
    <p class="h2note" style="margin:10px 0 0">
      ⚠️ 口径：「公司成立年份」是<b>公司</b>成立，<b>不等于店铺开通时间</b>
      —— 公司可以先成立、后开店。
      「工厂类型」实测取值有 `实力工厂` / `普通工厂` / `实力潜力` 等，
      <b>所以这里一律显示原文、不转成"是/否"</b>（转了就认不出没见过的值，
      会把它们悄悄变成一个错的意思）。
    </p>
  </div>

  <h2>5. 价格分布<span class="tag">这批样品都在什么价位</span></h2>
  <p class="h2note">{price_line}</p>
  <div class="card">{price_bars}
    <p class="h2note" style="margin:10px 0 0">
      这是<b>本批 {price["n"]} 个商品</b>的分布，不是这个行业的价格带 ——
      样本量还不足以谈"行业价格带"（要 30 条以上才够出结论）。
      这里的价格是<b>列表页单价</b>。
      {"实测有 " + str(price_mismatch) + " 件商品的<b>详情页价与列表页价不一样</b>（表格里标出来了）—— 所以别把两层价格混着比。" if price_mismatch else ""}
      另外<b>阶梯价（不同的量不同价）接口这两层都没有</b> —— 它不是没有，
      而是在<b>第三条路（页面路）</b>上，见第 7 节。
    </p>
  </div>

  <h2>6. 被滤掉的是什么<span class="tag">用来核对「过滤有没有滤错」</span></h2>
  <p class="h2note">采集接口是"选品找货"语义，会掺进并非同行的商品
  （搜「食品类包装盒」会返回一次性餐盒、保鲜盒）。
  所以按类目白名单滤了一遍 —— <b>下面是滤掉的东西长什么样</b>。
  看这一节是为了判断：滤掉的是噪音，还是把同行也一起滤掉了。</p>
  <div class="card">{dropped_html}</div>

  <h2>7. 每一栏是从哪来的<span class="tag">顺手回答「下次能不能自动拿到」</span></h2>
  <p class="h2note">这份报告里的每一个数，都来自 <b>1688 官方接口的两层</b>：
  <b>L1</b>（按关键词搜商品）＋ <b>L2</b>（按商品号取详情）。两层的返回体完全不同。
  而平台对同一批商品，还有<b>第三条路 —— 用本机已登录的浏览器读商品详情页</b>：
  它能拿到接口两层都没有的几栏，代价是<b>平台会先给一次滑块验证，要人手动拖一下</b>
  （只拖那一次；过门之后实测<b>连着自动读 50 件、一次都没被拦</b>）。
  所以下面按三档写清楚：<b>哪栏现在就能自动拿到、哪栏要人过一次门、哪栏这份报告里没有</b>。</p>
  <div class="card">
    <table>
      <thead><tr><th>栏目</th><th>从哪来</th><th>现在自动能拿到吗</th><th>要人过门吗</th></tr></thead>
      <tbody>
        <tr><td>标题 / 列表页单价 / 近 30 天成交 / 累计成交 / 好评率 / 复购率 /
          铺货商家数 / 类目路径 / 上架时间 / 被几个关键词抽中</td>
          <td>接口 L1</td><td><b>能</b></td><td>不用</td></tr>
        <tr><td>店铺（公司全名与简称）/ 公司成立年份（→ 经营约多少年）/ 注册城市 /
          经营模式 / 是否实力商家 / 工厂类型 / SKU 规格（含尺寸）/ 详情页单价</td>
          <td>接口 L2</td><td><b>能</b></td><td>不用</td></tr>
        <tr><td>起订量（起批量）</td><td>页面路</td><td>要补录</td><td><b>要，过一次滑块</b></td></tr>
        <tr><td>阶梯价（不同数量不同价）</td><td>页面路</td><td>要补录</td><td><b>要</b></td></tr>
        <tr><td>混批（是否支持混批 / 混批量）</td><td>页面路</td><td>要补录</td><td><b>要</b></td></tr>
        <tr><td>主图数 / 详情图数 / 详情内容</td><td>页面路</td><td>要补录</td><td><b>要</b></td></tr>
        <tr><td>发货时效 / 发货地 / 起发量</td><td>页面路</td><td>要补录</td><td><b>要</b></td></tr>
      </tbody>
    </table>
    <p class="h2note" style="margin:14px 0 8px"><b>三件必须知道的事：</b></p>
    <ul class="gaps">
      <li><b>这份报告里没有「要补录」那几栏</b> —— 不是空的，也不是「这家没有」，
        而是<b>这份报告只渲染接口两层</b>。补录的结果落在<b>档案库</b>（<code>page_*</code> 那几列），
        不在这份 HTML 里。</li>
      <li><b>「要人过门」不等于「要人一直盯着」</b>：人只做一次拖滑块这个动作，
        之后同一台机器能连着自动读（实测一次约 7.5 分钟读 50 件）。
        <b>不拖那一下，一条都读不到</b> —— 不带浏览器直接请求，拿到的是平台的风控页，不是商品页。</li>
      <li><b>补录在服务商自己的机器上做、用服务商自己的账号</b>：
        ⚠️ <b>不许拿客户店铺的账号去读竞品</b> —— 风控后果会落在客户账号上。
        补录命令（只读，遇验证码立刻停下等人、不重试、不自动关标签页）：
        <code>python -m app.services.collector.detail_page --budget 25</code></li>
    </ul>
    <p class="h2note" style="margin:12px 0 0">
      ⚠️ 还有一个特别容易混的坑：L2 的 SKU 值里会带 <code>;10套</code> 这种尾巴，
      那是<b>包装规格，不是起订量</b>，<b>不能拿来当起订量用</b>（两者长得很像，混起来不容易发现）。
      同理，现在表格里的「单价」只是<b>一个价</b>（列表页价），
      <b>不代表「买多少都是这个价」</b> —— 是不是阶梯价，
      要看档案库 <code>page_</code> 那几列有没有补录到。
    </p>
  </div>

  <div class="foot">
    <p><b>怎么用这份表。</b>先看第 2 节挑出"好用的词"（产出率高的）；
    再用第 3 节的搜索框按店铺、类目或价位筛 —— 勾上"只看多词抽中的"，
    剩下的就是这个行业里最核心的在售商品，值得先看它们的标题怎么写、卖多少钱。
    第 4 节看对手是谁（厂还是贸易商、开了多久），第 5 节看价位分布，
    第 6 节确认这次采集有没有采偏，第 7 节查「某栏为什么没有、下次能不能自动拿到」。</p>
    <p><b>数据来源。</b>1688 官方数据接口（<code>/1688claw/skill/searchoffer</code>），
    采集账号：{_esc(account or "（未记录）")}。
    本文件<b>不含任何外部资源</b>（无 CDN、无外部字体、无远程图片），双击即可打开，断网也能看。</p>
    <p><b>「链接」这一栏要注意。</b>它是由商品号拼出来的
    （<code>detail.1688.com/offer/&lt;商品号&gt;.html</code>），
    <b>不是接口返回的字段</b>。实测：这个格式是对的（直接请求返回 200，不是 404），
    但<b>未登录的直接请求拿到的是风控验证页、不是商品页</b> ——
    所以点开时请用<b>你自己已经登录的浏览器</b>，别用没登录的窗口或抓取工具。
    （服务器上的 IP 打不开 1688 前台，这一点在这次实测里也再次确认了。）</p>
    <p><b>结论门槛。</b>本批共 {batch.total_kept_unique} 个商品，
    其中出现在 2 个以上词下的有 {multi_count} 个。
    <b>样本不足 30 条时不出行业结论</b> —— 这张表是"采集到了什么"的如实清单，
    不是"这个行业该怎么打"的结论。</p>
    <p><b>详情层（L2）覆盖。</b>
    {"本批 " + str(len(batch.cross_word)) + " 个商品里，" + str(len(batch.details)) + " 个拿到了详情（" + f"{(batch.detail_coverage or 0):.0%}" + "）。"
     if batch.details else "这一版<b>没有接详情层</b> —— 所以「店铺 / 成立年份 / 经营模式」几栏是空的，不是这些同行没有店铺。"}
    {("<b>" + _esc(batch.detail_note) + "</b>") if batch.detail_note else ""}
    详情层来自官方同一个通道的另一个端点（按商品号取详情），
    <b>不经过买家前台、也不碰客户账号</b>。</p>
    <p><b>「链接」不再单列一栏。</b>点标题即可打开；地址形状是
    <code>detail.1688.com/offer/&lt;商品号&gt;.html</code>（商品号就在标题下面）。
    {"<br>实测有 " + str(price_mismatch) + " 件商品的<b>详情页价与列表页价不一致</b>："
     "这是平台在两层展示的价本来就不一样，不是算错 —— 但因此<b>别把两层价格混着比</b>。" if price_mismatch else ""}</p>
    <p style="margin-top:10px">由 `api_collect.render_batch_html()` 生成 ·
    同一批数据重复渲染结果逐字一致。</p>
  </div>
</div>
<script>{_BATCH_HTML_JS}</script>
</body>
</html>
"""

def render(result: CollectResult, *, limit: int = 20) -> str:
    """给人看的一页报告。

    **样本量与轮次必须出现在标题里** —— 「12 轮里出现 9 次」和「出现 9 次」
    是两个完全不同的断言，省略总轮数就是在暗示它是个绝对量。
    """
    lines: list[str] = []
    add = lines.append

    add(f"关键词：{result.keyword}")
    add(
        f"采集：{result.rounds} 轮（失败 {result.rounds_failed}）"
        f"　原始 {result.raw_total} 条　去重后 {result.unique_total} 条"
        f"　类目过滤后 {len(result.kept)} 条"
    )
    add(
        f"类目过滤：滤掉 {result.dropped_by_category} 条"
        + (f"（{'、'.join(f'{k}×{v}' for k, v in list(result.dropped_category_shapes.items())[:6])}）"
           if result.dropped_category_shapes else "")
    )
    add("")
    add(
        f"{'#':<4}{'出现':<6}{'标题':<32}{'价格':<9}{'30天销量':<10}"
        f"{'好评':<8}{'复购':<8}{'铺货':<6}类目"
    )
    add("-" * 122)

    for i, offer in enumerate(result.kept[:limit], 1):
        good = ask.read_ratio(offer.stats, "goodRates")
        rep = ask.read_ratio(offer.stats, "repurchaseRate")
        title = offer.title[:30]
        add(
            f"{i:<4}{f'{offer.hit_rounds}/{result.rounds}':<6}{title:<32}{offer.price:<9}"
            f"{ask.parse_count(offer.stats.get('last30DaysSales')).raw:<10}"
            f"{(f'{good:.1%}' if good is not None else '-'):<8}"
            f"{(f'{rep:.1%}' if rep is not None else '-'):<8}"
            f"{offer.downstream_offer:<6}{offer.category[:22]}"
        )

    add("")
    add("**「出现」= 被几轮抽中 / 总轮数。** 这是替代「排名」的指标 ——")
    add("位置实测不稳定（同词两次只有第 1 位相同），所以只能看「被反复抽中」这个稳定性。")
    if result.notes:
        add("")
        for note in result.notes:
            add(f"⚠️ {note}")
    return "\n".join(lines)


def save(
    result: CollectResult,
    out_dir: str | Path,
    *,
    html: bool = True,
    pack_name: str = "",
    account: str = "",
) -> Path:
    """落盘。返回 **JSON 的路径**（证据）；默认同时写一份 HTML（给人看的）。

    **为什么两个都要**：JSON 是证据链（谁都能拿它对回原始返回体），
    HTML 是**交付物** —— S-1 的门槛是"非技术的人打开就能看"，
    而 JSON 和终端表格都做不到这一点。
    """
    # `resolve()` 把相对路径**当场固定**成绝对路径 —— 后面再改 cwd 也不影响。
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe = "".join(c for c in result.keyword if c not in r'\/:*?"<>|')[:24] or "keyword"

    payload = {
        "keyword": result.keyword,
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "rounds": result.rounds,
        "rounds_failed": result.rounds_failed,
        "raw_total": result.raw_total,
        "unique_total": result.unique_total,
        "dropped_by_category": result.dropped_by_category,
        "dropped_category_shapes": result.dropped_category_shapes,
        "notes": result.notes,
        "offers": [
            {
                "offerId": o.offer_id,
                "title": o.title,
                "price": o.price,
                "image": o.image,
                "hit_rounds": o.hit_rounds,
                "first_position": o.first_position,
                "positions": o.positions,
                "stats": dict(o.stats),
            }
            for o in result.kept
        ],
    }
    path = out / f"api-collect-{safe}-{stamp}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if html:
        page = render_batch_html(
            batch_from_rows([result]),
            pack_name=pack_name, account=account, source_file=path.name,
        )
        (out / f"api-collect-{safe}-{stamp}.html").write_text(page, encoding="utf-8")
    return path


def batch_payload(batch: BatchResult) -> dict[str, Any]:
    """把 `BatchResult` 变成落盘的 dict。

    ★ **抽出来的目的只有一个：只能有一份写法。**
    "补详情层后重写 JSON"与"采集完写 JSON"如果各写一份，
    迟早会分叉 —— 而分叉的表现是**某一份少了一栏**，不报错，只在某天被发现。
    """
    return {
        "kind": "batch",
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "words": batch.words,
        "rounds": batch.rows[0].rounds if batch.rows else 0,
        "per_word": [
            {
                "keyword": r.keyword, "raw_total": r.raw_total,
                "unique_total": r.unique_total, "kept": len(r.kept),
                "dropped_by_category": r.dropped_by_category,
                "rounds": r.rounds, "rounds_failed": r.rounds_failed,
            }
            for r in batch.rows
        ],
        "merged_dropped_shapes": batch.merged_dropped_shapes,
        "reference_year": batch.reference_year,
        "detail_note": batch.detail_note,
        # ★ 详情层跟着**同一份** JSON 走 —— 一份证据对应一份报告。
        #   分开存的话，`--render-only` 得记得带两个文件，而"忘了带"
        #   只会让报告悄悄少几栏，不报错。
        "details": {
            offer_id: {
                "title": d.title,
                "price_text": d.price_text,
                "price": d.price,
                "category_levels": d.category_levels,
                "sku": d.sku,
                "merchant": (
                    None if d.merchant is None else {
                        "name": d.merchant.name,
                        "company": d.merchant.company,
                        "city": d.merchant.city,
                        "business_mode": d.merchant.business_mode,
                        "factory_type": d.merchant.factory_type,
                        "address": d.merchant.address,
                        "is_strength": d.merchant.is_strength,
                        "founded_year": d.merchant.founded_year,
                    }
                ),
                # 原文也存 —— 报告里任何一句断言都要能顺着它回到出处。
                "raw_sections": d.raw_sections,
            }
            for offer_id, d in batch.details.items()
        },
        "cross_word": [
            {
                "offerId": e.offer.offer_id, "title": e.offer.title,
                "price": e.offer.price, "image": e.offer.image,
                "words": e.words, "word_count": e.word_count,
                "hits_by_word": e.hits_by_word,
                "rounds_by_word": e.rounds_by_word,
                "stats": dict(e.offer.stats),
            }
            for e in batch.cross_word
        ],
    }


def save_batch(
    batch: BatchResult,
    out_dir: str | Path,
    *,
    pack_name: str = "",
    account: str = "",
    html: bool = True,
) -> tuple[Path, Path | None]:
    """批量落盘：JSON（证据）+ HTML（交付物）。返回 `(JSON 路径, HTML 路径)`。

    ★ **JSON 里也要把 `image` 与逐词命中带上** —— 落盘时少写一个字段，
    下游就永远拿不到了；而"少了一栏"这种事不会报错，只会在某天被发现。
    """
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    json_path = out / f"api-collect-batch-{stamp}.json"
    html_path = out / f"api-collect-batch-{stamp}.html"

    json_path.write_text(
        json.dumps(batch_payload(batch), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if not html:
        return json_path, None
    page = render_batch_html(
        batch, pack_name=pack_name, account=account, source_file=json_path.name,
    )
    html_path.write_text(page, encoding="utf-8")
    return json_path, html_path


def add_details_to_file(
    path: str | Path,
    *,
    ak: str,
    pack_name: str = "",
    account: str = "",
    chunk: int | None = None,
    call: Any = None,
    sleep: Any = None,
    on_chunk: Any = None,
) -> tuple[Path, Path, DetailResult]:
    """给**已落盘的**批次补详情层（L2），就地更新 JSON 并重导 HTML。

    **为什么要有这条路**：L1（多轮搜商品）与 L2（按商品号取详情）的成本差很多 ——
    L1 要跑多轮、吃配额；L2 只要按号取一次。所以"**先采 L1、之后再补 L2**"
    是很自然的顺序，不该逼着人把 L1 重采一遍；
    而重采 L1 还会因为**召回不稳定**换出一批不同的商品，两份报告反而对不上。

    覆盖写回**同一个 JSON 路径**（时间戳不变）—— 补的是同一批数据的补充层，
    不是另一次采集。HTML 与它同名同目录，一起更新。
    """
    from app.services.collector.offer_detail import (
        DEFAULT_CHUNK,
        fetch_details,
    )

    file = Path(path).expanduser().resolve()
    batch = load_batch(file)
    ids = [e.offer.offer_id for e in batch.cross_word]
    if not ids:
        raise BatchFileError(f"{file.name} 里没有商品，没什么可补的")

    result = fetch_details(
        ids, ak=ak, chunk=chunk or DEFAULT_CHUNK,
        call=call, sleep=sleep, on_chunk=on_chunk,
    )
    attach_details(batch, result, reference_year=_now_year())

    file.write_text(
        json.dumps(batch_payload(batch), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    html_path = file.with_suffix(".html")
    html_path.write_text(
        render_batch_html(
            batch, pack_name=pack_name, account=account, source_file=file.name,
        ),
        encoding="utf-8",
    )
    return file, html_path, result


class BatchFileError(RuntimeError):
    """落盘的批次文件读不出来 / 格式不是这一版。**不许降级成"能读多少读多少"**。"""


def load_batch(path: str | Path) -> BatchResult:
    """从 `save_batch()` 写出的 JSON 重建 `BatchResult` —— 为了**不重采也能重导一份**。

    采一次要跑十几分钟并吃配额，而"给总监再导一份 HTML""换个标题重导"
    这类需求不该逼着人重采一遍（重采还会因为**召回不稳定**换出一批不同的商品，
    于是两份报告的"一共几个商品"对不上，反而更难解释）。

    ★ 读不出来 / 是旧格式 → **抛错**，绝不"能读多少读多少"。
    旧格式里没有 `hits_by_word`，硬读出来会让跨词商品的逐词命中变成**编的数**
    —— 而那看起来跟真的完全一样。
    """
    file = Path(path).expanduser().resolve()
    if not file.is_file():
        raise BatchFileError(f"没有这个文件：{file}")
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise BatchFileError(f"{file.name} 不是合法 JSON：{error}") from error
    if data.get("kind") != "batch":
        raise BatchFileError(
            f"{file.name} 不是批量结果（kind={data.get('kind')!r}）—— "
            "单词结果与批量结果不是同一种东西，别混着重导。"
        )

    free_words = data.get("words") or []
    rows: dict[str, CollectResult] = {}
    for item in data.get("per_word") or []:
        rows[item["keyword"]] = CollectResult(
            keyword=item["keyword"],
            rounds=int(item["rounds"]),
            raw_total=int(item["raw_total"]),
            unique_total=int(item["unique_total"]),
            kept=[],
            dropped_by_category=int(item["dropped_by_category"]),
            # 逐词的类目分布没有单独存（只有全批合并的那份），
            # 所以这里留空、由下面的 merged_dropped_shapes 顶上 —— 不是漏存。
            dropped_category_shapes={},
            rounds_failed=int(item.get("rounds_failed", 0)),
        )
    missing = [w for w in free_words if w not in rows]
    if missing:
        raise BatchFileError(
            f"{file.name} 里 `words` 有这些词，但 `per_word` 里没有：{'、'.join(missing)}"
        )

    entries: list[CrossEntry] = []
    for item in data.get("cross_word") or []:
        if "hits_by_word" not in item:
            raise BatchFileError(
                f"{file.name} 是**旧格式**（`cross_word` 里没有 `hits_by_word`）："
                "跨词商品的逐词命中读不回来。重跑一次采集，别拿它当完整数据重导。"
            )
        hits = {w: int(v) for w, v in item["hits_by_word"].items()}
        rounds_by = {w: int(v) for w, v in (item.get("rounds_by_word") or {}).items()}
        stats = item.get("stats") or {}
        canonical: MergedOffer | None = None
        for word, hit in hits.items():
            # ★ 每个词给**各自一个** `MergedOffer`：同一个商品在不同词里的
            #   命中轮数不一样，共用一个实例会让两处显示同一个数 —— 那是假的。
            offer = MergedOffer(
                offer_id=str(item["offerId"]), title=item.get("title", ""),
                price=item.get("price", ""), image=item.get("image", ""),
                stats=stats, hit_rounds=hit,
            )
            if word not in rows:
                raise BatchFileError(f"{file.name} 里出现了不在 `words` 中的词：{word}")
            rows[word].kept.append(offer)
            if canonical is None:
                canonical = offer
        if canonical is None:
            raise BatchFileError(f"{file.name} 里有个商品一个词都没有：{item.get('offerId')}")
        entries.append(CrossEntry(
            offer=canonical, hits_by_word=hits, rounds_by_word=rounds_by,
        ))

    entries.sort(key=lambda e: (-e.word_count, e.offer.offer_id))

    details: dict[str, OfferDetail] = {}
    for offer_id, node in (data.get("details") or {}).items():
        merchant_raw = node.get("merchant")
        merchant = None
        if isinstance(merchant_raw, Mapping):
            merchant = Merchant(
                name=merchant_raw.get("name", ""),
                company=merchant_raw.get("company", ""),
                city=merchant_raw.get("city", ""),
                business_mode=merchant_raw.get("business_mode", ""),
                factory_type=merchant_raw.get("factory_type", ""),
                address=merchant_raw.get("address", ""),
                is_strength=merchant_raw.get("is_strength", ""),
                founded_year=merchant_raw.get("founded_year"),
            )
        details[str(offer_id)] = OfferDetail(
            offer_id=str(offer_id),
            title=node.get("title", ""),
            price_text=node.get("price_text", ""),
            price=node.get("price"),
            category_levels=list(node.get("category_levels") or []),
            sku=dict(node.get("sku") or {}),
            merchant=merchant,
            raw_sections=dict(node.get("raw_sections") or {}),
        )

    return BatchResult(
        rows=[rows[w] for w in free_words],
        cross_word=entries,
        words=list(free_words),
        merged_dropped_shapes=dict(data.get("merged_dropped_shapes") or {}),
        details=details,
        reference_year=data.get("reference_year"),
        detail_note=data.get("detail_note", ""),
    )


def render_batch_file(
    path: str | Path,
    *,
    pack_name: str = "",
    account: str = "",
    out: str | Path | None = None,
) -> Path:
    """把一份已落盘的批次 JSON **重新渲染**成 HTML。返回 HTML 路径。

    默认写在 JSON 旁边、同名换后缀；已经存在就覆盖 ——
    这一条的目的就是"同一批数据重新导一份"，不覆盖就永远看不出新旧的差别。
    """
    file = Path(path).expanduser().resolve()
    batch = load_batch(file)
    html_path = (
        Path(out).expanduser().resolve() if out is not None
        else file.with_suffix(".html")
    )
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(
        render_batch_html(
            batch, pack_name=pack_name, account=account, source_file=file.name,
        ),
        encoding="utf-8",
    )
    return html_path


# ---------------------------------------------------------------- 增量刷新（1.10）

DEFAULT_DETAIL_BUDGET = 12
"""一次刷新默认取几条详情。

★ **有上限这件事本身就是 1.10 的答案**：成本 = `budget × 单件开销`，
**与档案里累计了多少条无关**。跑够多次会把所有条轮一遍（最久没看的先刷）。

为什么默认 12：详情接口一次能给 25 件、分块是 8 件。12 条 = 2 块，
约 4~8 秒（含块间间隔）—— 短到可以顺手跑一次，长到足够把队列推进。
"""


@dataclass
class ArchiveRefreshReceipt:
    """一次"刷新档案详情"的回执。**每个数都要能说清口径**。"""

    plan: ar.RefreshPlan
    stats: ar.DetailRefreshStats | None = None
    detail: od.DetailResult | None = None

    @property
    def fetched(self) -> int:
        return self.stats.arrived if self.stats else 0


def refresh_archive_details(
    *,
    industry: str,
    ak: str,
    budget: int = DEFAULT_DETAIL_BUDGET,
    archive_path: str | Path | None = None,
    chunk: int | None = None,
    on_chunk: Callable[[int, int, int], None] | None = None,
    conn: Any | None = None,
    fetch: Callable[..., Any] | None = None,
) -> ArchiveRefreshReceipt:
    """按队列刷新档案里最该重看的 `budget` 条详情，写回档案。

    ★ 与"补详情"（`--add-details`）的区别：
      `--add-details` 是**给某一批**补上当时没取的详情（批次驱动）；
      这一条是**给档案里最久没看的那些**重新取一遍（时间驱动）。
      前者服务于"这一批报告要完整"，后者服务于"档案别放旧了"。

    ★ 为什么不做"只抓变了的那部分"的字面实现：那需要一个能判"平台侧没变"的信号，
      而唯一便宜的候选（`latestUpdateTime`）**实测会抖**（同一商品相隔几秒搜索两次，
      出现过时间戳倒退）。拿它当"跳过"的判据，漏掉变更时**是静默的** ——
      于是改成"**信号决定先看哪条，预算决定看多少条**"：
      信号不准的代价只是顺序略有偏差，**不会有哪条永远轮不到**。
    """
    from app.services.collector import archive as _ar
    from app.services.collector import offer_detail as _od

    owns = conn is None
    if owns:
        target = (Path(archive_path).expanduser().resolve() if archive_path
                  else DEFAULT_OUT_DIR / _ar.ARCHIVE_FILENAME)
        conn = _ar.open_archive(target)
    try:
        candidates = _ar.detail_candidates(conn, industry=industry)
        plan = _ar.plan_detail_refresh(candidates, budget=budget)
        if not plan.selected:
            return ArchiveRefreshReceipt(plan=plan)
        result = (fetch or _od.fetch_details)(
            plan.selected, ak=ak,
            chunk=chunk or _od.DEFAULT_CHUNK,
            on_chunk=on_chunk,
        )
        # ★ 只把**真的拿到了**的写回并记「看过」——
        #   `apply_detail_refresh` 只处理 `result.details` 里有的键，
        #   没拿到的那几条**保持原样**（于是它们在队列里的位置不后退）。
        stats = _ar.apply_detail_refresh(conn, result.details, industry=industry)
        return ArchiveRefreshReceipt(plan=plan, stats=stats, detail=result)
    finally:
        if owns:
            conn.close()


def render_refresh(receipt: ArchiveRefreshReceipt, *, limit: int = 12) -> str:
    """终端里给人看的刷新回执（真正的交付物是页面与报告）。"""
    plan, lines = receipt.plan, []
    add = lines.append
    add(f"档案里 {plan.total} 条，其中 {plan.ever_fetched} 条**看过**详情"
        f"（{plan.coverage_when_done}）")
    if plan.oldest_fetched_at:
        add(f"★ 最旧的一条是 **{plan.oldest_fetched_at}** 看的"
            f"（最新 {plan.newest_fetched_at}）—— 这个数才说明**档案有多旧**")
    add("")
    if not plan.selected:
        add("这次没有可刷新的（档案是空的）—— 先跑一次采集。")
        return "\n".join(lines)
    add(f"这次取 {len(plan.selected)} 条："
        f"平台说更新过 {plan.urgent_changed}　·　从没取过 {plan.never_fetched}　·　"
        f"最久没看 {plan.stalest}")
    add(f"轮不到 {plan.deferred} 条 —— **数据没坏，只是还没轮到**，"
        f"下次会先取最久没看的那些。")
    if receipt.stats:
        add("")
        add("结果：" + receipt.stats.summary())
    if receipt.detail and receipt.detail.missing:
        add(f"⚠️ 有 {len(receipt.detail.missing)} 条**没拿到**详情 —— "
            f"它们会**留在队列原位**（不会被当成「看过了」推到队尾）。")
    for note in plan.notes:
        # 「轮不到多少条」上面已经说了 —— 这里再印一遍只会淹掉别的提醒
        if note.startswith("这次轮不到"):
            continue
        add(f"· {note}")
    add("")
    add("★ 口径：「平台说更新过」只是**排序依据**，不是「确认它变了」。"
        "实测同一个商品相隔几秒搜两次，这个时间戳出现过倒退 —— "
        "所以它不准时的代价是多看几条（安全方向），**不会让哪条永远轮不到**。")
    return "\n".join(lines)

def _now_year() -> int:
    """当前年份。**只允许在落盘/CLI 这一层调用**，绝不在渲染层读时钟 ——
    渲染层一读时钟，"同一批数据两次渲染逐字一致"就保不住了，
    而差异只有一个数字，极难发现。"""
    return int(time.strftime("%Y"))


def _pack_labels(slug: str) -> tuple[str, str]:
    """从行业包取**给人看**的两个标签：`(行业名, 采集账号)`。

    ★ 报告标题要用行业包里的 `display_name`（「纸包装印刷定制…」），
    **不能用 slug**（`paper-box`）—— slug 是给程序当标识用的，
    出现在客户/总监看的标题上就是没做完。

    ⚠️ 这里读不到行业包时**不抛错**，退回 slug。理由很具体：
    这两个标签是**纯装饰**，而调用它的地方是在采集**已经跑完之后** ——
    为了一句标题不好看，把刚跑完的十几分钟整批作废，代价明显不对。
    （换一个位置就不成立了：`prefixes_from_pack()` 读不到前缀必须抛错，
    因为那影响的是**采什么**，不是好不好看。两处的取舍不一样，别混。）
    """
    try:
        from app.services.collector.industry_pack import load_pack

        pack = load_pack(slug)
        return pack.display_name or slug, pack.account or ""
    except Exception:  # noqa: BLE001  纯标签，读不到就退回 slug
        return slug, ""


def _main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="按关键词采集同行商品（多轮 + 合并去重 + 类目过滤）"
    )
    parser.add_argument("keyword", nargs="?", default="",
                        help="单个关键词；用 --batch 时可不给")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--interval", type=float, default=DEFAULT_ROUND_INTERVAL)
    parser.add_argument("--pack", default="paper-box",
                        help="行业包 slug —— 类目前缀从它读（权威来源）")
    parser.add_argument("--prefixes", default="",
                        help="手动覆盖前缀，逗号分隔；给 ! 表示明确不过滤（会警告）")
    parser.add_argument("--batch", action="store_true",
                        help="批量：跑行业包里 tier ≤ --tier 的全部词")
    parser.add_argument("--tier", type=int, default=1, help="配合 --batch，跑哪一档（默认 1）")
    parser.add_argument("--limit", type=int, default=20, help="报告里显示前几条")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--no-html", action="store_true",
                        help="只落 JSON，不生成给人看的 HTML")
    parser.add_argument("--no-details", action="store_true",
                        help="跳过详情层（L2）—— 那几栏会空着")
    parser.add_argument("--render-only", default="",
                        help="不采集，把已落盘的批次 JSON 重新渲染一份 HTML")
    parser.add_argument("--add-details", default="",
                        help="不采集，给已落盘的批次补详情层（L2）并重导 HTML")
    parser.add_argument("--refresh-details", action="store_true",
                        help="不采集，按新鲜度刷新档案里最久没看的 N 条详情（1.10 增量）")
    parser.add_argument("--detail-budget", type=int, default=DEFAULT_DETAIL_BUDGET,
                        help=f"--refresh-details 一次取几条（默认 {DEFAULT_DETAIL_BUDGET}）")
    parser.add_argument("--db", default="", help="档案库路径（配合 --refresh-details）")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    # 「重导」是一条独立的路：不联网、不读 AK、不吃配额。
    # 采一次要十几分钟，而"再导一份给谁看"不该逼着人重采。
    if args.render_only:
        pack_name, account = _pack_labels(args.pack)
        try:
            html_path = render_batch_file(
                args.render_only, pack_name=pack_name, account=account,
            )
        except BatchFileError as error:
            print(f"❌ 重导失败：{error}")
            return 3
        print(f"已重新渲染：{html_path}")
        return 0

    # 「刷新档案详情」（1.10 增量）是第四条路：**也不跑 L1**。
    # 它服务的问题不是"这一批要完整"，而是"档案放久了会旧" ——
    # 每次只取最久没看的一小撮，于是成本与档案累计条数无关。
    if args.refresh_details:
        from app.services.collector.ai_shopkeeper import read_ak_from_env

        db_path = (Path(args.db).expanduser().resolve() if args.db
                   else DEFAULT_OUT_DIR / ar.ARCHIVE_FILENAME)
        pack_name, _ = _pack_labels(args.pack)
        print(f"行业     : {pack_name}（{args.pack}）")
        print(f"档案库   : {db_path}")
        print(f"这次上限 : {args.detail_budget} 条")
        print()
        if args.dry_run:
            conn = ar.open_archive(db_path)
            try:
                plan = ar.plan_detail_refresh(
                    ar.detail_candidates(conn, industry=args.pack),
                    budget=args.detail_budget,
                )
            finally:
                conn.close()
            print(render_refresh(ArchiveRefreshReceipt(plan=plan)))
            print()
            print("（--dry-run：只是清单，没有真的去取）")
            return 0

        ak = read_ak_from_env()
        if not ak:
            print("❌ .env 里没有 ALI_1688_AK")
            return 2
        receipt = refresh_archive_details(
            industry=args.pack, ak=ak, budget=args.detail_budget, archive_path=db_path,
            on_chunk=lambda done, total, got: print(
                f"  第 {done}/{total} 批完成（已拿到 {got} 件）", flush=True
            ),
        )
        print()
        print(render_refresh(receipt))
        return 0

    # 「补详情层」是第三条路：**只调 L2**，不重跑 L1 的多轮搜索。
    # L1（搜商品，多轮吃配额）与 L2（按商品号取详情，一次就行）成本差很多，
    # 所以"先采 L1、之后再补 L2"是自然的顺序。
    if args.add_details:
        from app.services.collector.ai_shopkeeper import read_ak_from_env
        from app.services.collector.offer_detail import render_details

        pack_name, account = _pack_labels(args.pack)
        ak = read_ak_from_env()
        if not ak:
            print("❌ .env 里没有 ALI_1688_AK")
            return 2
        try:
            json_path, html_path, result = add_details_to_file(
                args.add_details, ak=ak, pack_name=pack_name, account=account,
                on_chunk=lambda done, total, got: print(
                    f"  第 {done}/{total} 批完成（已拿到 {got} 件）", flush=True
                ),
            )
        except BatchFileError as error:
            print(f"❌ 补详情失败：{error}")
            return 3
        print()
        print(render_details(result, reference_year=_now_year(), limit=args.limit))
        print()
        print(f"证据（JSON）已更新 {json_path}")
        print(f"给人看的 HTML：{html_path}")
        return 0

    # 前缀的来源，**按"谁的约束更强"排序**：
    #   ① `--prefixes !`       → 明确表示不过滤（人显式要求的，照做但会警告）
    #   ② `--prefixes a,b`     → 人给的前缀
    #   ③ 否则                 → 从行业包读（**权威来源**，读不到就抛错）
    if args.prefixes.strip() == "!":
        prefixes: tuple[str, ...] = ()
    elif args.prefixes.strip():
        prefixes = tuple(p.strip() for p in args.prefixes.split(",") if p.strip())
    else:
        prefixes = prefixes_from_pack(args.pack)

    # ★ 报告标题用**行业名的中文**，不用 slug ——
    #   `paper-box` 是给程序看的标识，出现在给客户看的标题上就是没做完。
    pack_name, account = _pack_labels(args.pack)

    if args.batch:
        from app.services.collector.industry_pack import load_pack

        pack = load_pack(args.pack)
        words = [w.word for w in pack.words_at(args.tier)]
        if not words:
            print(f"❌ 行业包「{args.pack}」里 tier ≤ {args.tier} 没有词")
            return 2
    elif args.keyword:
        words = [args.keyword]
    else:
        print("❌ 要么给一个关键词，要么用 --batch")
        return 2

    if args.dry_run:
        print("将要做的事：")
        print(f"  行业     : {pack_name or args.pack}")
        print(f"  关键词   : {len(words)} 个 —— {'、'.join(words)}")
        print(f"  轮次     : {args.rounds} 轮，间隔 {args.interval}s")
        source = ("明确不过滤" if not prefixes else
                  ("命令行 --prefixes" if args.prefixes.strip() else f"行业包 {args.pack}"))
        print(f"  类目过滤 : {prefixes or '（不过滤）'}")
        print(f"  前缀来源 : {source}")
        print(f"  落盘到   : {args.out}")
        est = len(words) * args.rounds * args.interval
        print(f"  预计耗时 : ≥ {est:.0f} 秒（只算轮次间隔，不含请求本身）")
        return 0

    from app.services.collector.ai_shopkeeper import read_ak_from_env

    ak = read_ak_from_env()
    if not ak:
        print("❌ .env 里没有 ALI_1688_AK")
        return 2

    def progress(done: int, total: int, failed: int) -> None:
        print(f"  第 {done}/{total} 轮完成（失败 {failed}）", flush=True)

    if len(words) == 1:
        result = collect_keyword(
            words[0], rounds=args.rounds, ak=ak,
            interval=args.interval, prefixes=prefixes, on_round=progress,
        )
        print()
        print(render(result, limit=args.limit))
        path = save(result, args.out, html=not args.no_html,
                    pack_name=pack_name, account=account)
        print()
        print(f"结果已写到 {path}")
        if not args.no_html:
            print(f"给人看的 HTML：{path.with_suffix('.html')}")
        return 0

    def word_done(word: str, done: int, total: int) -> None:
        print(f"  [{done}/{total}] 已跑完「{word}」", flush=True)

    batch = collect_batch(
        words, rounds=args.rounds, ak=ak,
        interval=args.interval, prefixes=prefixes, on_word=word_done,
    )
    print()
    print(render_batch(batch, limit=args.limit))

    # ---- 详情层（L2）：把"店铺 / 成立年份 / 经营模式"那几栏补上
    if not args.no_details:
        from app.services.collector.offer_detail import (
            DEFAULT_CHUNK as DEFAULT_DETAIL_CHUNK,
            fetch_details,
            render_details,
        )

        ids = [e.offer.offer_id for e in batch.cross_word]
        reference_year = _now_year()
        print()
        print(f"→ 正在取详情层（{len(ids)} 件，每批 {DEFAULT_DETAIL_CHUNK} 件）…")
        detail_result = fetch_details(
            ids, ak=ak, chunk=DEFAULT_DETAIL_CHUNK,
            on_chunk=lambda done, total, got: print(
                f"  第 {done}/{total} 批完成（已拿到 {got} 件）", flush=True
            ),
        )
        attach_details(batch, detail_result, reference_year=reference_year)
        print()
        print(render_details(detail_result, reference_year=reference_year,
                             limit=args.limit))

    json_path, html_path = save_batch(
        batch, args.out, pack_name=pack_name, account=account,
        html=not args.no_html,
    )
    print()
    print(f"证据（JSON）已写到 {json_path}")
    if html_path:
        print(f"给人看的 HTML：{html_path}")
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(_main(sys.argv))
