"""行业包：把"用户选的行业"展开成采集真正能用的检索入口。

**为什么需要这一层**
用户在登录/引导环节选的是「行业」，但"包装印刷"这四个字不能拿去搜 ——
平台搜索认的是**关键词**。所以行业与采集之间必须有这张映射表，
行业包就是那张表：词库 + 类目 + 属性重点。

**为什么这里一行 AI 都不能有**
展开结果必须可复现：同一输入跑两次要完全一致。一旦让模型参与，
「同一个包今天展开出 A、明天展开出 B」，下游所有"有多少条标了工艺"这类
统计结论都会跟着漂。这个模块是纯数据 + 纯逻辑。

**三次修订，三次都是被"实际跑一次 / 实际找一次"打出来的**

* v1：关键词做成「全局词 × 每个类目」的笛卡尔积 →
  产出「用【纸箱】去搜【文旅礼品包装纸盒】」，全是噪音还白吃配额。
  （教训：这种错测试抓不到 —— 测试只验证我写的逻辑，不会质疑"这两个东西该不该相乘"。）
* v2 → v3：范围写窄了。参数表里本店经营 4 大类 17 个产品词，
  而"纸类包装盒"只覆盖其中一类。
  （教训：范围要跟着商家的真实经营范围定，不能跟着第一印象定。）
* v3 定型：**一个词 = 一个检索目标，词自带预期类目。不乘，就不会有错误组合。**

**为什么首跑要横向铺开、而不是一个词打深**
首跑要回答的是"这些词能不能采、会不会撞风控"，而风控边界跟**总量**相关、跟单个词无关。
所以首跑每词只采少量，把词铺开；每词 10 条这个量**不足以出任何结论**，
`conclusion_ready` 会明确标出来（本项目既有口径：样本 < 30 不出结论）。

**上架类目和采集类目不是一回事（重要）**
`publishable_categories` 是平台「常用类目」—— 新建草稿**只认这些**。
只有与词库的预期类目重合的那些，才能形成「采集同行 → 出建议 → 写进草稿」的闭环。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

PACKS_DIR = Path(__file__).resolve().parent / "industry_packs"

# 首跑口径。真正的闸门在 1.2 的 collector/gate.py，这里只是展开时的预估。
DEFAULT_TIER = 1
DEFAULT_SAMPLES_PER_TARGET = 10
DEFAULT_MAX_TOTAL_SAMPLES = 60
# 到这个数才允许出结论（本项目既有口径）。低于它采回来的数据只能用于验证通路。
CONCLUSION_MIN_SAMPLES = 30


class IndustryPackError(RuntimeError):
    """行业包读不出来 / 内容不成立。**不要退化成空清单** —— 静默跑空比报错更坏。"""


class CollectCategory(BaseModel):
    path: str
    leaf: str
    in_common: bool = False
    confidence: str = "unconfirmed"
    note: str = ""


class KeywordItem(BaseModel):
    # ⚠️ `extra="forbid"`：**拼错字段名必须报错，不许静默忽略**。
    # 这里踩过一次：数据文件里加了新字段、模型却没定义，
    # 于是那个配置**一直被忽略而没有任何提示** —— 直到发现行为不对才回头查。
    model_config = ConfigDict(extra="forbid")

    word: str
    expected_category: str
    tier: int = 2
    source: str = ""
    moq: int | None = None
    corroborated_by: str = ""
    note: str = ""
    word_form_note: str = ""
    """这个词的**词形**为什么长这样（比如"纯产品词会返回成品，所以要带包装语义"）。"""
    verified_as_search_term: bool = False
    """这个词**是否被实际搜索验证过**。

    区分「从参数表推出来的词」和「真跑过一轮的词」—— 两者的可信度不一样，
    而报告里如果不区分，读的人会把推导词当成验证过的词。
    """


class KeywordLibrary(BaseModel):
    note: str = ""
    tier_meaning: str = ""
    items: list[KeywordItem] = Field(default_factory=list)
    still_pending: str = ""


class PublishableCategories(BaseModel):
    note: str = ""
    items: list[str] = Field(default_factory=list)
    closure: str = ""


class AttributeFocus(BaseModel):
    name: str
    options_count: int = 0
    basis: str


class VisualPatterns(BaseModel):
    note: str = ""
    items: list[dict] = Field(default_factory=list)


class CategoryPrefixes(BaseModel):
    """采集结果的**类目白名单**。

    ★ 是**路径前缀**（如 `包装 > 食品包装`），按 `>` 分段的**整段前缀**匹配 ——
    不是裸 `startswith`。裸比会让「包装袋」这种以「包装」开头的**别的类目**混进来。

    **为什么不能只过滤顶层**：实测发现搜「食品包装盒」留下的 10 条里
    **有 4 条是「包装 > 塑料包装 > 塑料盒」** —— 对纸包装厂不是同行。
    """

    model_config = ConfigDict(extra="forbid")

    note: str = ""
    include: list[str] = Field(default_factory=list)
    why_not_just_top_level: str = ""
    known_limit: str = ""
    """★ 这套过滤的**上限**在哪 —— 写出来，免得下游把它当成"只剩同行"的保证。"""
    source: str = ""

    def as_tuple(self) -> tuple[str, ...]:
        """给采集用。**空列表要能看出来是空的**，不要在这一层偷偷兜底。"""
        return tuple(p.strip() for p in self.include if p.strip())


class IndustryPack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    display_name: str
    version: int = 1
    built_on: str = ""
    account: str = ""
    slug_note: str = ""
    sources: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    collect_categories: list[CollectCategory] = Field(default_factory=list)
    excluded_categories: list[dict] = Field(default_factory=list)
    out_of_scope_products: list[dict] = Field(default_factory=list)
    publishable_categories: PublishableCategories = Field(default_factory=PublishableCategories)
    keywords: KeywordLibrary = Field(default_factory=KeywordLibrary)
    attribute_focus: list[AttributeFocus] = Field(default_factory=list)
    attribute_names_absent_from_platform: list[dict] = Field(default_factory=list)
    visual_patterns: VisualPatterns = Field(default_factory=VisualPatterns)
    category_prefixes: CategoryPrefixes = Field(default_factory=CategoryPrefixes)

    def category_of(self, leaf: str) -> CollectCategory | None:
        return next((c for c in self.collect_categories if c.leaf == leaf), None)

    def closes_loop(self, leaf: str) -> bool:
        return leaf in set(self.publishable_categories.items)

    def closed_loop_categories(self) -> list[CollectCategory]:
        """既能采、又能上架的类目 —— 只有这些能走完「采集 → 建议 → 写草稿」。"""
        return [c for c in self.collect_categories if self.closes_loop(c.leaf)]

    def only_collectable_categories(self) -> list[CollectCategory]:
        """能采但不能上架的类目。**要显式露出来** —— 采完发现用不上才是真的浪费。"""
        return [c for c in self.collect_categories if not self.closes_loop(c.leaf)]

    def words_at(self, tier: int) -> list[KeywordItem]:
        return [k for k in self.keywords.items if k.tier <= tier]


class SearchTarget(BaseModel):
    word: str
    category_path: str
    category_leaf: str
    samples: int
    closes_loop: bool
    tier: int


class SearchPlan(BaseModel):
    slug: str
    pack_version: int
    targets: list[SearchTarget] = Field(default_factory=list)
    total_samples: int = 0
    conclusion_ready: bool = False
    warnings: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)

    @property
    def usable(self) -> bool:
        """有可执行的检索目标才算能用。空清单不是"跑完了"，是"没跑"。"""
        return bool(self.targets)


def load_pack(slug: str) -> IndustryPack:
    """按 slug 读一个行业包。读不到 / 字段不合法 / 词绑到不存在的类目 → 抛错。

    最后那条校验很关键：词绑错类目会让**闭环判断**和**结果归档**同时错，
    而这两件事都不会自己报错 —— 只会安静地给出错误分类。所以在这里拦住。
    """
    path = PACKS_DIR / f"{slug}.json"
    if not path.is_file():
        raise IndustryPackError(
            f"没有「{slug}」这个行业包（找过 {path}）。"
            f"当前已有的包：{sorted(p.stem for p in PACKS_DIR.glob('*.json')) or '（一个都没有）'}"
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise IndustryPackError(f"「{slug}」行业包不是合法 JSON：{error}") from error
    try:
        pack = IndustryPack(**raw)
    except ValueError as error:
        raise IndustryPackError(f"「{slug}」行业包字段不合法：{error}") from error

    leaves = {c.leaf for c in pack.collect_categories}
    unknown = sorted({k.expected_category for k in pack.keywords.items} - leaves)
    if unknown:
        raise IndustryPackError(
            f"「{slug}」里有词绑到了 collect_categories 里不存在的类目：{'、'.join(unknown)}。"
            f"  已有的类目末级名：{'、'.join(sorted(leaves))}"
        )
    duplicated = {k.word for k in pack.keywords.items if [x.word for x in pack.keywords.items].count(k.word) > 1}
    if duplicated:
        raise IndustryPackError(f"「{slug}」里有重复的词：{'、'.join(sorted(duplicated))}")
    return pack


def expand_to_search_plan(
    slug: str,
    *,
    tier: int = DEFAULT_TIER,
    samples_per_target: int = DEFAULT_SAMPLES_PER_TARGET,
    max_total_samples: int = DEFAULT_MAX_TOTAL_SAMPLES,
    include_unconfirmed: bool = False,
    words: list[str] | None = None,
) -> SearchPlan:
    """展开成检索清单：**一个词 = 一个目标**。

    纯函数：不联网、不写盘、不读全局状态。同一输入两次调用结果完全一致。

    - `tier`：只取 tier ≤ 该值的词。首跑用 1（横向铺开，验证每个词都采得到）。
    - `words`：显式指定要跑哪些词（覆盖 tier 筛选）。
    - `include_unconfirmed`：默认只跑行业归属已确认的类目。
      未确认的类目不该占配额，但会被列进 `skipped` 并给出原因 —— 不然看着像漏了。
    """
    pack = load_pack(slug)
    warnings: list[str] = []

    if not pack.keywords.items:
        raise IndustryPackError(f"「{slug}」行业包里没有 keywords.items，展开不出任何检索目标")

    selected = (
        [k for k in pack.keywords.items if k.word in set(words)]
        if words
        else pack.words_at(tier)
    )
    if not selected:
        raise IndustryPackError(
            f"「{slug}」在 tier ≤ {tier} 里没有词"
            + (f"（指定词：{'、'.join(words)}）" if words else "")
        )

    targets: list[SearchTarget] = []
    skipped: list[str] = []
    for item in selected:
        category = pack.category_of(item.expected_category)
        if category is None:  # load_pack 已校验，这里是防御
            skipped.append(f"{item.word}（预期类目「{item.expected_category}」找不到）")
            continue
        if category.confidence != "verified" and not include_unconfirmed:
            skipped.append(f"{item.word}（类目「{category.leaf}」行业归属未确认）")
            continue
        targets.append(
            SearchTarget(
                word=item.word,
                category_path=category.path,
                category_leaf=category.leaf,
                samples=samples_per_target,
                closes_loop=pack.closes_loop(category.leaf),
                tier=item.tier,
            )
        )

    if not targets:
        raise IndustryPackError(
            f"「{slug}」展开后一个可执行目标都没有（跳过了：{'、'.join(skipped) or '无'}）。\n"
            f"  行业包不是空壳 —— 空清单会被当成「跑完了」，比报错更坏。"
        )

    total = samples_per_target * len(targets)
    if total > max_total_samples:
        warnings.append(
            f"这个组合会采 {total} 条，超过单次上限 {max_total_samples} 条。"
            f"分几次跑，别一次跑满 —— 限速策略决定了快不起来（见实施计划第六节）。"
        )
    conclusion_ready = samples_per_target >= CONCLUSION_MIN_SAMPLES
    if not conclusion_ready:
        warnings.append(
            f"每个目标只采 {samples_per_target} 条 —— 这批数据**只用于验证「采得到」与量风控边界**，"
            f"不可用于出结论（样本 < {CONCLUSION_MIN_SAMPLES} 不出结论，这是本项目既有口径）。"
        )
    if skipped:
        warnings.append("以下词这次不跑（不是漏了，是有原因）：" + "；".join(skipped))
    if not pack.keywords.still_pending:
        warnings.append("行业包里没写「仍需业务方补充的行话关键词」，确认一下是不是漏了。")

    return SearchPlan(
        slug=pack.slug,
        pack_version=pack.version,
        targets=targets,
        total_samples=total,
        conclusion_ready=conclusion_ready,
        warnings=warnings,
        skipped=skipped,
    )


def render_plan(plan: SearchPlan) -> str:
    """给人看的检索清单。非技术的人也要能读懂 —— 这份东西是要拿去确认的。"""
    lines = [
        f"行业包：{plan.slug}（v{plan.pack_version}）",
        f"检索目标：{len(plan.targets)} 个，合计 {plan.total_samples} 条"
        f"（{'可出结论' if plan.conclusion_ready else '仅供验证，不可出结论'}）",
        "",
    ]
    for index, target in enumerate(plan.targets, start=1):
        mark = "可闭环" if target.closes_loop else "仅采集"
        lines.append(
            f"{index:>3}. [{mark}][t{target.tier}] {target.word}"
            f"  @  {target.category_path}  （{target.samples} 条）"
        )
    if plan.warnings:
        lines.append("")
        lines.append("⚠️ 需要先看：")
        lines.extend(f"  - {w}" for w in plan.warnings)
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    slug = next((a for a in argv[1:] if not a.startswith("-")), "paper-box")
    tier = DEFAULT_TIER
    if "--tier" in argv:
        tier = int(argv[argv.index("--tier") + 1])
    samples = DEFAULT_SAMPLES_PER_TARGET
    if "--samples" in argv:
        samples = int(argv[argv.index("--samples") + 1])
    include_unconfirmed = "--include-unconfirmed" in argv

    try:
        pack = load_pack(slug)
    except IndustryPackError as error:
        print(f"读行业包失败：{error}", file=sys.stderr)
        return 1

    print(f"行业包：{pack.display_name}（{pack.slug} v{pack.version}，建于 {pack.built_on}）")
    print(f"账号：{pack.account}")
    print()
    print("涉及的类目：")
    for category in pack.collect_categories:
        tag = "可闭环" if pack.closes_loop(category.leaf) else "仅采集"
        print(f"  - [{tag}][{category.confidence}] {category.path}")
    print()
    print(f"上架可用（平台常用类目）：{'、'.join(pack.publishable_categories.items)}")
    print(f"词库：共 {len(pack.keywords.items)} 个词"
          f"（tier1 {len(pack.words_at(1))} / tier2 {len(pack.words_at(2)) - len(pack.words_at(1))}"
          f" / tier3 {len(pack.keywords.items) - len(pack.words_at(2))}）")
    print()
    try:
        plan = expand_to_search_plan(
            slug, tier=tier, samples_per_target=samples, include_unconfirmed=include_unconfirmed
        )
    except IndustryPackError as error:
        print(f"展开失败：{error}", file=sys.stderr)
        return 2
    print(render_plan(plan))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
