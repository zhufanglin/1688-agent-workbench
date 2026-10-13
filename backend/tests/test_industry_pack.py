"""行业包：加载 + 展开。

这一层的判据不是"跑得通"，而是**可复现** —— 同一输入两次展开必须逐字一致。
一旦这里不确定，下游所有"前排 27/30 标了工艺"这类统计结论都会跟着漂。

另外两条回归测试值得单独看，它们各对应一次**实际动手才发现**的错误：
  * `test_no_cross_category_combinations` —— v1 的笛卡尔积
  * `test_every_word_binds_to_an_existing_category` —— 词绑错类目
"""
from __future__ import annotations

import json

import pytest

from app.services.collector.industry_pack import (
    CONCLUSION_MIN_SAMPLES,
    PACKS_DIR,
    IndustryPackError,
    expand_to_search_plan,
    load_pack,
    render_plan,
)


def test_pack_loads_with_values_traced_to_real_sources():
    pack = load_pack("paper-box")
    assert pack.slug == "paper-box"
    # 类目路径必须是从平台上真实读到的
    assert any(c.path == "包装 > 纸类包装容器 > 纸盒" for c in pack.collect_categories)
    # 属性名必须与属性模板里的写法逐字一致，否则填属性时会报"这张表单上没有它"
    assert [a.name for a in pack.attribute_focus][0] == "工艺"
    # 词必须带出处 —— 没有出处的词不许进包
    assert all(k.source for k in pack.keywords.items)


def test_pack_json_is_parseable_and_free_of_raw_quotes_in_prose():
    """行业包是中文长文本写的，最容易犯的错是正文里混入未转义的双引号 —— 整包直接作废。"""
    for path in PACKS_DIR.glob("*.json"):
        json.loads(path.read_text(encoding="utf-8"))


def test_missing_pack_raises_instead_of_returning_empty():
    # 读不到就报错。静默返回空对象会变成"跑了但没采到"，那比报错难查得多。
    with pytest.raises(IndustryPackError):
        load_pack("no-such-industry")


def test_every_word_binds_to_an_existing_category(tmp_path, monkeypatch):
    """词绑到不存在的类目 → 加载就该失败。

    这类错误会让**闭环判断**和**结果归档**同时错，而这两件事都不会自己报错 ——
    只会安静地给出错误分类。所以在加载时拦住。
    """
    import app.services.collector.industry_pack as module

    bad = json.loads((PACKS_DIR / "paper-box.json").read_text(encoding="utf-8"))
    bad["keywords"]["items"][0]["expected_category"] = "并不存在的类目"
    monkeypatch.setattr(module, "PACKS_DIR", tmp_path)
    (tmp_path / "bad.json").write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(IndustryPackError) as info:
        load_pack("bad")
    assert "并不存在的类目" in str(info.value)


def test_expand_is_deterministic():
    first = expand_to_search_plan("paper-box")
    second = expand_to_search_plan("paper-box")
    assert first.model_dump() == second.model_dump()
    assert render_plan(first) == render_plan(second)


def test_no_cross_category_combinations():
    """v1 的回归测试：一个词只能是一个目标，不能跟别的类目配成组合。

    v1 做成「全局词 × 每个类目」的笛卡尔积，实跑产出了
    「用【纸箱】去搜【文旅礼品包装纸盒】」—— 采回来全是噪音，还白吃配额。
    """
    pack = load_pack("paper-box")
    expected = {k.word: k.expected_category for k in pack.keywords.items}
    plan = expand_to_search_plan("paper-box", tier=3)
    for target in plan.targets:
        assert target.category_leaf == expected[target.word], (
            f"{target.word} 被配到了「{target.category_leaf}」，"
            f"而它的预期类目是「{expected[target.word]}」—— 这是跨类目乱配"
        )
    assert len({t.word for t in plan.targets}) == len(plan.targets), "一个词不该出现两次"


def test_default_plan_covers_both_closing_categories_within_quota():
    """首跑应该横向铺开、盖住两个能闭环的类目，且总量在上限内、还留余量。"""
    plan = expand_to_search_plan("paper-box")
    assert {t.category_leaf for t in plan.targets} == {"纸盒", "文旅礼品包装纸盒"}
    assert all(t.closes_loop for t in plan.targets)
    assert plan.total_samples == 50
    assert not any("超过单次上限" in w for w in plan.warnings)


def test_default_plan_is_marked_not_conclusion_ready():
    """首跑每词 10 条 —— 必须自己承认这批数据出不了结论，不能让人拿去算覆盖率。"""
    plan = expand_to_search_plan("paper-box")
    assert not plan.conclusion_ready
    assert any("不可用于出结论" in w for w in plan.warnings)
    assert any("不可用于出结论" in render_plan(plan) or "仅供验证" in render_plan(plan)
               for _ in [0])


def test_conclusion_ready_when_samples_reach_the_threshold():
    plan = expand_to_search_plan(
        "paper-box", samples_per_target=CONCLUSION_MIN_SAMPLES, max_total_samples=999
    )
    assert plan.conclusion_ready
    assert not any("不可用于出结论" in w for w in plan.warnings)


def test_over_quota_is_warned_not_silently_allowed():
    plan = expand_to_search_plan("paper-box", samples_per_target=30, max_total_samples=10)
    assert any("超过单次上限" in w for w in plan.warnings)


def test_tier_narrows_and_widens_the_plan():
    """层级关系（tier1 ⊆ tier3）是**语义**；那两个数字是**规模快照**。

    ★ 快照故意保留硬编码 —— 它存在的意义就是「**词库一变就红**」，
    逼人停下来确认"这次扩词是不是有意的、配额还够不够"。
    （2026-09-17 从 15 → 18：补了 3 个「带包装语义」的词，见下面的 tier 重排测试。）
    """
    t1 = expand_to_search_plan("paper-box", tier=1)
    t3 = expand_to_search_plan("paper-box", tier=3)
    assert len(t1.targets) == 5
    assert len(t3.targets) == 18
    assert {t.word for t in t1.targets} <= {t.word for t in t3.targets}


def test_explicit_words_override_tier():
    plan = expand_to_search_plan("paper-box", words=["月饼礼盒"], tier=1)
    assert [t.word for t in plan.targets] == ["月饼礼盒"]


def test_unconfirmed_categories_are_skipped_with_a_reason():
    """未确认归属的类目不占配额，但必须**报出来** —— 不然看着像漏了。"""
    pack = load_pack("paper-box")
    unconfirmed_leaves = {c.leaf for c in pack.collect_categories if c.confidence != "verified"}
    confirmed_words = [
        k for k in pack.keywords.items if k.expected_category not in unconfirmed_leaves
    ]
    # 当前词库里没有词绑在未确认类目上 —— 这条断言在有人新增这种词时会失败，
    # 那是**故意的**：新增时得先确认行业归属，或者把 include_unconfirmed 的需求讲清楚。
    assert len(confirmed_words) == len(pack.keywords.items)
    plan = expand_to_search_plan("paper-box", tier=3)
    assert plan.usable


def test_loop_categories_are_separated_from_collect_only_ones():
    """采了却上不了架才是真的浪费 —— 这两类必须分得开、并且露得出来。"""
    pack = load_pack("paper-box")
    closed = {c.leaf for c in pack.closed_loop_categories()}
    only = {c.leaf for c in pack.only_collectable_categories()}
    assert closed == {"纸盒", "文旅礼品包装纸盒"}
    assert "宣传画册" in only, "画册类不在常用类目里，必须被标成只能采、不能上架"
    assert closed & only == set()
    plan = expand_to_search_plan("paper-box", tier=3)
    assert {t.category_leaf for t in plan.targets if t.closes_loop} == closed


def test_publishable_categories_match_platform_common_list():
    """上架入口 = 平台「常用类目」。改动这一条等于动上架范围，要显式改，别顺手改。"""
    pack = load_pack("paper-box")
    assert pack.publishable_categories.items == [
        "其他纸类包装容器",
        "纸盒",
        "文旅礼品包装纸盒",
        "纸袋",
        "其他礼品包装",
    ]


def test_keywords_are_all_traced_to_a_source_file():
    """词库的每个词都要有出处 —— 这条锁住「不许编词」。

    允许的三个来源，**证据强度从弱到强**：
      * **参数表** —— 商家自己的口径（最贴近他的生意，但是"分类"视角）
      * **图片目录** —— 他的素材命名（旁证）
      * **实测** —— 真在平台上跑过一轮（**证据最强**，因为它验的是平台行为）

    ★ 2026-09-17 加「实测」这一来源，**不是放宽、是补上一档更硬的**：
    实测表明「纯产品词会返回成品而非同行」，于是补了「茶叶包装盒」这类词形；
    它们的出处是**实测**，不是猜的。判据仍是"必须能指出处"，只是出处多了一类。
    """
    pack = load_pack("paper-box")
    allowed = ("参数表", "图片目录", "实测")
    for item in pack.keywords.items:
        assert item.source.startswith(allowed), f"{item.word} 的出处不明：{item.source}"


def test_keywords_mark_whether_they_were_actually_searched():
    """★ 区分「推出来的词」和「真跑过的词」—— 两者的可信度不一样。

    如果不区分，读的人会把推导词当成验证过的词，然后拿它的结果下结论。
    """
    pack = load_pack("paper-box")
    verified = {i.word for i in pack.keywords.items if i.verified_as_search_term}
    assert "食品包装盒" in verified, "这个真跑过（3 轮）"
    assert "酒包装盒" not in verified, "这个只是推出来的，还没跑过"


def test_first_run_plan_stays_at_five_words_after_the_tier_reshuffle():
    """tier 重排后**首跑规模不能悄悄变大** —— 加词最容易让配额翻倍而没人注意。

    （这条是补写的：把 3 个词塞进 tier1 之后，`total_samples` 从 50 变 80，
    是下面那条配额测试先红的。）
    """
    pack = load_pack("paper-box")
    assert len(pack.words_at(1)) == 5
    assert {w.word for w in pack.words_at(1)} == {
        "食品类包装盒", "化妆品类包装盒", "3C数码类包装盒", "食品包装盒", "茶叶包装盒",
    }
