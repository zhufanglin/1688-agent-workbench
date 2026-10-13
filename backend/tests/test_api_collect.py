"""`api_collect` 的测试。

**全部用假数据、假调用、假时钟** —— 不碰网络。所以「12 轮里出现 9 次」
这种结论可以在毫秒内验证，不用真等半小时。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services.collector import api_collect as ac


# ---------------------------------------------------------------- 造数据

def _payload(round_specs: list[list[tuple[str, str, str]]]) -> list[dict]:
    """按「第几轮 → [(offerId, 类目, 标题)]」造出多轮的 `model`。

    `data` 是 `{offerId: {...}}` 的形式（**真实返回就是这个形状**，不是数组）。
    """
    payloads = []
    for spec in round_specs:
        data = {}
        for offer_id, category, title in spec:
            data[offer_id] = {
                "offerId": offer_id,
                "title": title,
                "price": "9.90",
                "image": "https://x/y.jpg",
                "stats": {
                    "categoryListName": category,
                    "categoryName": category.split(">")[-1].strip(),
                    "goodRates": 100.0,
                    "repurchaseRate": "0.25",
                    "last30DaysSales": "200+",
                    "downstreamOffer": "7",
                },
            }
        payloads.append({"data": data})
    return payloads


CAT_PACK = "包装 > 食品包装 > 烘焙包装"
CAT_TEA = "包装 > 礼品包装 > 茶叶包装"
CAT_PLASTIC = "日用餐厨饮具 > 餐具 > 一次性餐盒"


# ---------------------------------------------------------------- 类目前缀

@pytest.mark.parametrize(
    "category,expected",
    [
        (CAT_PACK, True),
        (CAT_TEA, True),
        ("包装 > 纸类包装容器 > 纸盒", True),
        (CAT_PLASTIC, False),
        ("食品酒水 > 茶叶 > 红茶", False),      # 搜「茶叶礼盒」返回的就是这类
        ("", False),
    ],
)
def test_prefix_matches_by_whole_segment(category, expected):
    assert ac._matches_prefix(category, ("包装",)) is expected


def test_prefix_does_not_match_a_different_top_category_that_starts_the_same():
    """★ **整段比，不是裸 `startswith`。**

    「包装袋」以「包装」开头 —— 如果裸比字符串，它会被当成我们要的那一支混进来。
    按 `>` 切出顶层段再比，它就不匹配了。

    这条之所以重要：**混进来的不会报错，只会让"这个关键词下有多少家"变多**，
    而多出来的那部分是别的行业 —— 报告读起来完全正常。
    """
    assert ac._matches_prefix("包装袋 > 塑料袋 > 手提袋", ("包装",)) is False


def test_offers_without_category_are_dropped_but_counted():
    """没有类目信息的**不能当"匹配"放行**（放行等于默认它属于我们这一行）。"""
    offer = ac.MergedOffer(offer_id="1", title="x", price="1", image="", stats={})
    kept, dropped, shapes = ac.filter_by_category([offer], ("包装",))
    assert kept == []
    assert dropped == 1
    assert "（没有类目信息）" in shapes


def test_empty_prefixes_means_no_filter_not_drop_everything():
    """★ 前缀为空 ⇒ **不过滤**，而不是「全丢掉」。

    一个默认值选错就把整批数据丢光，是这里最容易犯的错 ——
    而且丢光之后报告会显示"这个词下没有同行"，**看起来像个结论**。
    """
    offers = [
        ac.MergedOffer(offer_id="1", title="a", price="1", image="", stats={"categoryListName": CAT_PACK}),
        ac.MergedOffer(offer_id="2", title="b", price="1", image="", stats={"categoryListName": CAT_PLASTIC}),
    ]
    kept, dropped, shapes = ac.filter_by_category(offers, ())
    assert len(kept) == 2
    assert dropped == 0
    assert shapes == {}


# ---------------------------------------------------------------- 合并去重

def test_merge_counts_how_many_rounds_each_offer_appeared_in():
    """★ `hit_rounds` —— 位置不可靠时的替代信号。"""
    payloads = _payload([
        [("111", CAT_PACK, "A"), ("222", CAT_PACK, "B")],
        [("222", CAT_PACK, "B"), ("333", CAT_PACK, "C")],
        [("222", CAT_PACK, "B"), ("111", CAT_PACK, "A")],
    ])
    merged, raw_total = ac.merge_rounds(payloads)
    by_id = {o.offer_id: o for o in merged}

    assert raw_total == 6, "原始条数是所有轮次之和（含重复）"
    assert len(merged) == 3, "去重后只剩 3 个"
    assert by_id["222"].hit_rounds == 3
    assert by_id["111"].hit_rounds == 2
    assert by_id["333"].hit_rounds == 1


def test_merge_records_positions_so_instability_stays_visible():
    """把每轮的位次都留着 —— 事后能看出"位置到底有多不稳"。

    如果只留一个 `first_position`，那些数字会看起来很确定。
    """
    payloads = _payload([
        [("111", CAT_PACK, "A"), ("222", CAT_PACK, "B")],
        [("222", CAT_PACK, "B"), ("111", CAT_PACK, "A")],
    ])
    by_id = {o.offer_id: o for o in ac.merge_rounds(payloads)[0]}
    assert by_id["111"].positions == [1, 2]
    assert by_id["222"].positions == [2, 1]
    assert by_id["111"].first_position == 1


def test_merge_output_order_is_stable_for_the_same_input():
    """同一批数据跑两次，**输出顺序必须一致** —— 否则报告没法比对。"""
    payloads = _payload([[("111", CAT_PACK, "A"), ("222", CAT_PACK, "B")]])
    assert [o.offer_id for o in ac.merge_rounds(payloads)[0]] == \
           [o.offer_id for o in ac.merge_rounds(payloads)[0]]


def test_merge_tolerates_empty_and_malformed_payloads():
    """坏轮次**不能让整批崩掉** —— 缺一轮就丢全部，代价太大。"""
    merged, raw = ac.merge_rounds([{}, {"data": None}, {"data": "不是字典"}, {"data": {}}])
    assert merged == []
    assert raw == 0


# ---------------------------------------------------------------- 编排

def _fake_call(payloads):
    """假调用：按顺序吐出预置的 payload。多轮顺序 = 列表顺序。"""
    seq = list(payloads)

    def call(path, body, *, ak, timeout, **kw):
        assert path == "/1688claw/skill/searchoffer"
        if not seq:
            raise RuntimeError("没有更多预置数据了")
        return SimpleNamespace(model=seq.pop(0))

    return call


def test_collect_keyword_end_to_end_with_fake_call():
    payloads = _payload([
        [("111", CAT_PACK, "A"), ("999", CAT_PLASTIC, "塑料盒")],
        [("111", CAT_PACK, "A"), ("222", CAT_TEA, "茶叶盒")],
    ])
    result = ac.collect_keyword(
        "食品包装盒", rounds=2, ak="fake", interval=0,
        call=_fake_call(payloads), sleep=lambda _s: None,
    )
    assert result.raw_total == 4
    assert result.unique_total == 3
    assert len(result.kept) == 2, "塑料盒那条要被滤掉"
    assert result.dropped_by_category == 1
    assert any("一次性餐盒" in k or "一次性餐盒" in k for k in result.dropped_category_shapes)


def test_one_failed_round_does_not_throw_away_the_others():
    """★ 单轮失败不中断整体 —— 采集是长任务，一轮坏了就整批丢掉太浪费。

    但**必须计数并报出来**，否则读的人会把"这批"当成"全部"。
    """
    seq = [
        SimpleNamespace(model=_payload([[("111", CAT_PACK, "A")]])[0]),
        RuntimeError("模拟网络抖动"),
        SimpleNamespace(model=_payload([[("222", CAT_PACK, "B")]])[0]),
    ]

    def call(path, body, *, ak, timeout, **kw):
        item = seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    result = ac.collect_keyword(
        "kw", rounds=3, ak="fake", interval=0, call=call, sleep=lambda _s: None,
    )
    assert result.rounds_failed == 1
    assert len(result.kept) == 2, "另外两轮的结果要留着"
    assert any("不含" in n for n in result.notes), "必须提醒：条数不含失败的那几轮"


def test_all_rounds_failed_reports_zero_without_crashing():
    def call(*a, **kw):
        raise RuntimeError("全挂了")

    result = ac.collect_keyword(
        "kw", rounds=2, ak="fake", interval=0, call=call, sleep=lambda _s: None,
    )
    assert result.kept == []
    assert result.rounds_failed == 2
    assert result.raw_total == 0


def test_rounds_must_be_positive():
    with pytest.raises(ValueError):
        ac.collect_keyword("kw", rounds=0, ak="fake", call=lambda *a, **k: None)


def test_interval_is_used_between_rounds_but_not_after_the_last_one():
    """轮次间隔只出现在**轮与轮之间** —— 别在最后一轮之后再白等一次。"""
    slept: list[float] = []
    payloads = _payload([[("111", CAT_PACK, "A")]] * 3)
    ac.collect_keyword(
        "kw", rounds=3, ak="fake", interval=2.5,
        call=_fake_call(payloads), sleep=slept.append,
    )
    assert slept == [2.5, 2.5], f"应只 sleep 2 次，实际 {slept}"


# ---------------------------------------------------------------- 报告

def test_render_states_total_rounds_next_to_hit_counts():
    """★ 报告里必须写「出现 n/N」——**省略总轮数就是在暗示它是绝对量**。

    「出现 9 次」和「12 轮里出现 9 次」是两个完全不同的断言。
    """
    payloads = _payload([
        [("111", CAT_PACK, "某商品")],
        [("111", CAT_PACK, "某商品")],
        [("111", CAT_PACK, "某商品")],
    ])
    result = ac.collect_keyword(
        "kw", rounds=3, ak="fake", interval=0,
        call=_fake_call(payloads), sleep=lambda _s: None,
    )
    text = ac.render(result)
    assert "3/3" in text
    assert "3 轮" in text
    assert "位置实测不稳定" in text, "要提醒读者别把它当排名"


def test_render_reports_what_was_filtered_out():
    """滤掉多少、滤掉了些什么，都要写出来 —— **静默丢数据比丢掉更坏**。"""
    payloads = _payload([[
        ("111", CAT_PACK, "A"),
        ("999", CAT_PLASTIC, "塑料盒"),
        ("998", CAT_PLASTIC, "不锈钢饭盒"),
    ]])
    result = ac.collect_keyword(
        "kw", rounds=1, ak="fake", interval=0,
        call=_fake_call(payloads), sleep=lambda _s: None,
    )
    text = ac.render(result)
    assert "滤掉 2 条" in text
    assert "一次性餐盒" in text


def test_render_warns_when_no_prefix_given():
    payloads = _payload([[("111", CAT_PACK, "A")]])
    result = ac.collect_keyword(
        "kw", rounds=1, ak="fake", interval=0, prefixes=(),
        call=_fake_call(payloads), sleep=lambda _s: None,
    )
    assert any("会混进非同行的商品" in n for n in result.notes)


# ---------------------------------------------------------------- 输出路径

def test_default_out_dir_is_absolute():
    """★ **默认输出目录必须是绝对路径。**

    这里踩过一次，和 `--user-data-dir` 那次同一类：原默认值写的是相对路径
    `"backend/data/storage"`，从项目根跑对、从 `backend/` 里跑就变成
    `backend/backend/data/storage` —— **文件照样写成、不报错**，只是位置不对，
    下次去读的人找不到，而报告里那行"结果已写到 …"看着完全正常。
    """
    assert ac.DEFAULT_OUT_DIR.is_absolute(), "默认输出目录不能是相对路径"
    assert ac.DEFAULT_OUT_DIR.name == "storage"


def test_save_resolves_relative_paths(tmp_path, monkeypatch):
    """调用方给相对路径时，也在**当时**就固定成绝对路径。"""
    result = ac.CollectResult(
        keyword="kw", rounds=1, raw_total=0, unique_total=0,
        kept=[], dropped_by_category=0, dropped_category_shapes={},
    )
    monkeypatch.chdir(tmp_path)
    written = ac.save(result, "rel/out")
    assert written.is_absolute()
    assert written.exists()


# ---------------------------------------------------------------- 路径前缀

@pytest.mark.parametrize(
    "category,prefixes,expected",
    [
        # 路径前缀（二级）—— 这是现在的默认用法
        ("包装 > 食品包装 > 烘焙包装", ("包装 > 食品包装",), True),
        ("包装 > 纸类包装容器 > 纸盒", ("包装 > 纸类包装容器",), True),
        # ★ 这一条是加路径前缀的**理由**：同一顶层、不同二级，要能分开
        ("包装 > 塑料包装 > 塑料盒", ("包装 > 食品包装",), False),
        ("包装 > 塑料包装 > 塑料盒", ("包装",), True),
        # 多个前缀任选其一
        ("包装 > 礼品包装 > 茶叶包装", ("包装 > 食品包装", "包装 > 礼品包装"), True),
        ("日用餐厨饮具 > 餐具 > 一次性餐盒", ("包装 > 食品包装",), False),
        # 前缀比类目路径还长 → 不匹配（别越界认亲）
        ("包装", ("包装 > 食品包装",), False),
        ("", ("包装",), False),
    ],
)
def test_path_prefix_matching(category, prefixes, expected):
    assert ac._matches_prefix(category, prefixes) is expected


def test_prefixes_from_pack_reads_the_authoritative_source():
    """前缀从**行业包**读 —— 那是权威来源，不是代码里的默认值。"""
    prefixes = ac.prefixes_from_pack("paper-box")
    assert prefixes, "行业包里应该有前缀"
    assert any(p.startswith("包装 > ") for p in prefixes), "应该是二级路径前缀"
    assert "包装 > 食品包装" in prefixes
    assert "包装 > 塑料包装" not in prefixes, "塑料不是纸包装同行"


def test_prefixes_from_pack_raises_instead_of_silently_not_filtering(monkeypatch):
    """★ **读不到前缀就抛错，绝不静默退回"不过滤"。**

    静默退回的后果是噪音全混进来，而报告**看起来只是"结果更丰富"** ——
    没人会去查"为什么这次多了 20 条"。所以宁可拒绝启动。
    """
    from app.services.collector import industry_pack as ip

    class _Empty:
        class category_prefixes:  # noqa: N801
            @staticmethod
            def as_tuple():
                return ()

    monkeypatch.setattr(ip, "load_pack", lambda slug: _Empty())
    with pytest.raises(ValueError, match="category_prefixes"):
        ac.prefixes_from_pack("whatever")


# ---------------------------------------------------------------- 跨词合并的口径

def _two_word_batch(word_order=("食品包装盒", "茶叶包装盒")):
    """造一个两词的批量：111 在两个词下都出现，222/333 各只在一个词下。

    词 A 两轮：111 两轮都在、222 只第一轮在。
    词 B 两轮：111 只第二轮在、333 两轮都在。
    """
    plans = {
        "食品包装盒": [
            [("111", CAT_PACK, "A"), ("222", CAT_TEA, "茶叶盒")],
            [("111", CAT_PACK, "A")],
        ],
        "茶叶包装盒": [
            [("333", CAT_TEA, "茶盒")],
            [("333", CAT_TEA, "茶盒"), ("111", CAT_PACK, "A")],
        ],
    }
    rows = [
        ac.collect_keyword(
            w, rounds=2, ak="fake", interval=0,
            call=_fake_call(_payload(plans[w])), sleep=lambda _s: None,
        )
        for w in word_order
    ]
    return ac.batch_from_rows(rows)


def _render(batch, **kw):
    return ac.render_batch_html(batch, generated_at="2026-09-17 17:30:00", **kw)


def test_cross_entry_keeps_hits_per_word_not_a_single_number():
    """★ **跨词商品的命中轮数必须逐词存，不能合成一个数。**

    踩过的坑：合并时沿用"第一次遇到它"的那个 `hit_rounds`，
    于是跨词商品的命中轮数**取决于词的处理顺序** —— 先跑哪个词结论就不同，
    而报告上它看起来是个确定值，没有任何地方会提示这件事。

    111 在两个词下的命中是 2/2 和 1/2：**必须都能看见**。
    """
    batch = _two_word_batch()
    entry = next(e for e in batch.cross_word if e.offer.offer_id == "111")
    assert entry.word_count == 2
    assert entry.hits_by_word == {"食品包装盒": 2, "茶叶包装盒": 1}
    assert entry.rounds_by_word == {"食品包装盒": 2, "茶叶包装盒": 2}
    assert "食品包装盒 2/2" in entry.hits_detail()
    assert "茶叶包装盒 1/2" in entry.hits_detail()


def test_cross_entry_is_order_independent():
    """换一个词序，同一个商品的逐词命中**必须一模一样**（字典相等）。"""
    forward = _two_word_batch(("食品包装盒", "茶叶包装盒"))
    backward = _two_word_batch(("茶叶包装盒", "食品包装盒"))

    def snapshot(batch):
        return {
            e.offer.offer_id: (e.word_count, dict(e.hits_by_word), dict(e.rounds_by_word))
            for e in batch.cross_word
        }

    assert snapshot(forward) == snapshot(backward)


def test_cross_entries_sort_by_word_count_then_id():
    batch = _two_word_batch()
    assert [e.offer.offer_id for e in batch.cross_word] == ["111", "222", "333"]


def test_single_word_entry_reports_hits_with_its_denominator():
    batch = _two_word_batch()
    entry = next(e for e in batch.cross_word if e.offer.offer_id == "222")
    assert entry.word_count == 1
    assert entry.hits_label() == "2 轮中 1 次", "单词商品要连分母一起说"


# ---------------------------------------------------------------- 价格分布

def test_price_summary_ignores_unparseable_values_without_inventing_zeros():
    """读不出价格就**不算进去、并报出来** —— 绝不能填 0。

    填 0 会让分布里混进一批假零点，而那些零点看起来完全正常。
    """
    offers = [
        SimpleNamespace(price="1.00"),
        SimpleNamespace(price="9.90"),
        SimpleNamespace(price=""),
        SimpleNamespace(price="面议"),
        SimpleNamespace(price=None),
    ]
    summary = ac.price_summary(offers)
    assert summary["n"] == 2
    assert summary["missing"] == 3
    assert summary["min"] == 1.0
    assert summary["median"] == 5.45, "偶数个取中间两个的平均"
    assert summary["max"] == 9.9
    assert sum(b["count"] for b in summary["buckets"]) == 2


# ---------------------------------------------------------------- HTML 导出

def test_html_is_self_contained_with_no_external_resources():
    """★ **自包含 = 双击就能开、断网也能开。**

    所以文件里不能有任何"要去外面取"的东西：外链样式、外链脚本、
    远程图片、`@import`、CSS 里的 `url(http…)`。
    全都要在文件内部。唯一的例外是**商品链接** ——
    那是给人点的 `<a href>`，不是加载资源。
    """
    html = _render(_two_word_batch())
    for forbidden in (
        "<link", "<script src", "<img", "@import", "url(http", 'src="http',
        "fonts.googleapis", "fonts.gstatic", "cdn.",
    ):
        assert forbidden not in html, f"自包含 HTML 里不该出现 {forbidden!r}"


def test_html_puts_rounds_and_sample_size_in_the_header():
    """★ 样本量与轮次必须出现 —— 否则「43 个商品」会被读成「行业里就 43 家」。"""
    html = _render(_two_word_batch())
    assert "共 4 轮" in html, "要写出总轮数"
    assert "接口原始返回条数" in html
    assert "跨词合并后的同行商品" in html
    assert "产出率" in html


def test_html_states_that_hits_are_not_a_ranking():
    """★ 「出现」不是「排名」—— 这条必须在最前面，不能被藏在脚注里。"""
    html = _render(_two_word_batch())
    assert "不是「排名」" in html
    assert "被反复抽中" in html


def test_html_shows_what_was_filtered_out():
    """滤掉了什么必须看得见 —— 否则读的人会以为"这个词下就这么多家"。"""
    html = _render(_two_word_batch())
    assert "被滤掉的是什么" in html
    assert "一次性餐盒" in html, "被滤掉的类目名字要出现"


def test_html_lists_the_columns_it_does_not_have_yet():
    """★ 拿不到的栏要**显式说明**，不能只是表格里少几栏。

    少了「起订量」「阶梯价」而没有说明，读的人会理解成
    "这批货没有起订量""买多少都是这个价" —— 那是错的。

    1.14 起口径升级为「**每栏来自哪条路 + 要不要人过门**」：
    只说"没有"还不够 —— 起订量/阶梯价这几栏**其实拿得到**，
    走的是页面路，代价是**人要过一次滑块**。不说这一层，
    读的人会把"要人过门"当成"永远拿不到"。
    """
    html = _render(_two_word_batch())
    assert "起订量" in html
    assert "阶梯价" in html
    assert "发货时效" in html
    # 这两条是**"不许拿相近的字段顶上"**的护栏，必须写在页面上
    assert "包装规格，不是起订量" in html, "SKU 值里的「;10套」不能被当成起订量"
    assert "不代表" in html and "都是这个价" in html
    # 1.14：三档口径必须都在页面上（从哪来 / 能不能自动拿 / 要不要人过门）
    assert "从哪来" in html
    assert "要人过门吗" in html
    assert "页面路" in html
    assert "过一次滑块" in html, "「要人过门」这件事必须写在页面上，否则会被读成永远拿不到"
    # 补录命令要给出，否则读的人不知道怎么补
    assert "app.services.collector.detail_page" in html


def test_html_now_states_where_the_shop_and_years_come_from():
    """L2 补上了「店铺 / 成立年份」，于是它从"还没有"挪到了"已经有"。

    ★ 但**换了一条口径**：`公司成立年份` 是**公司**成立，不等于店铺开通时间。
    所以那句提醒不能删，只能改。
    """
    html = _render(_two_word_batch())
    assert "接口 L2" in html
    assert "公司成立年份" in html
    assert "不等于店铺开通时间" in html


def test_html_says_missing_details_are_ours_not_theirs():
    """★ 没有详情 ≠ 这家没有店铺。

    覆盖不全时（比如没接详情层、或某几件没拿到），页面必须说清是**我们没采到**，
    否则读的人会把空白理解成"这些同行没有公司信息"。
    """
    html = _render(_two_word_batch())   # 这个批次没有挂详情层
    assert "没有接详情层" in html
    assert "不是这些同行没有店铺" in html


def test_html_declares_that_links_are_constructed_not_returned():
    """「链接」是拼出来的，不是接口给的 —— 必须如实说。

    ★ 而且要写**实测到哪一步**：格式对（请求返回 200）、但未登录拿到的是风控页。
    含糊地说"应该能打开"或者不说，都会让读的人拿没登录的窗口去点，
    然后以为"这些链接都坏了"。
    """
    html = _render(_two_word_batch())
    assert "detail.1688.com/offer/" in html
    assert "不是接口返回的字段" in html
    assert "风控验证页" in html, "要说清未登录点开会看到什么"
    assert "已经登录的浏览器" in html, "要给出可执行的正确做法"


def test_html_escapes_titles_and_categories():
    """标题/类目是外部数据，直接拼进 HTML 就是 XSS 与烂排版。"""
    payloads = _payload([[("777", CAT_PACK, '<script>alert("x")</script>')]])
    result = ac.collect_keyword(
        "kw", rounds=1, ak="fake", interval=0,
        call=_fake_call(payloads), sleep=lambda _s: None,
    )
    html = _render(ac.batch_from_rows([result]))
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html


def test_html_renders_empty_batch_without_crashing():
    """一条都没采到时也要出得来 —— 报错比出空表更坏（人会以为程序坏了）。"""
    result = ac.CollectResult(
        keyword="空词", rounds=2, raw_total=0, unique_total=0,
        kept=[], dropped_by_category=0, dropped_category_shapes={},
    )
    html = _render(ac.batch_from_rows([result]))
    assert "空词" in html
    assert "没有匹配的商品" in html


def test_html_is_byte_identical_for_the_same_input():
    """同一批数据渲染两次逐字一致 —— 报告类产物的既有口径。"""
    batch = _two_word_batch()
    assert _render(batch) == _render(batch)


def test_html_threads_account_and_pack_name():
    html = _render(_two_word_batch(), pack_name="包装印刷", account="demo-ak")
    assert "包装印刷" in html
    assert "demo-ak" in html


# ---------------------------------------------------------------- 落盘

def test_save_batch_writes_json_and_html_side_by_side(tmp_path):
    """★ 两个文件**同名不同后缀、放在一起** —— 拿 HTML 的人一转头就能找到证据。

    JSON 里也必须带 `image` 与逐词命中：落盘时少写一个字段，
    下游就永远拿不到了，而"少了一栏"不会报错。
    """
    batch = _two_word_batch()
    json_path, html_path = ac.save_batch(batch, tmp_path, pack_name="paper-box")
    assert json_path.exists() and json_path.suffix == ".json"
    assert html_path is not None and html_path.exists()
    assert json_path.stem == html_path.stem != "", "同名不同后缀"

    raw = json.loads(json_path.read_text(encoding="utf-8"))
    assert raw["kind"] == "batch"
    assert raw["per_word"][0]["rounds"] == 2, "每词的计划轮数要留档"
    entry = raw["cross_word"][0]
    assert entry["hits_by_word"] == {"食品包装盒": 2, "茶叶包装盒": 1}
    assert "image" in entry, "image 也要落盘，否则下游永远拿不到"


def test_save_batch_can_skip_html(tmp_path):
    json_path, html_path = ac.save_batch(_two_word_batch(), tmp_path, html=False)
    assert json_path.exists()
    assert html_path is None
    assert not list(tmp_path.glob("*.html"))


def test_save_still_returns_json_path_and_now_also_writes_html(tmp_path):
    """单关键词路径也要有 HTML —— 否则"能拿出去"这件事只对批量成立。"""
    payloads = _payload([[("111", CAT_PACK, "A")]])
    result = ac.collect_keyword(
        "kw", rounds=1, ak="fake", interval=0,
        call=_fake_call(payloads), sleep=lambda _s: None,
    )
    written = ac.save(result, tmp_path)
    assert written.suffix == ".json"
    assert written.with_suffix(".html").exists()


# ---------------------------------------------------------------- 不重采也能重导

def test_load_batch_round_trips_into_an_identical_report(tmp_path):
    """★ **存档必须够重导出同一份报告，逐字一致。**

    这是"重导一份给总监"能不能成立的分界线。差一个字都说明
    落盘时漏掉了渲染要用的东西 —— 而漏掉的东西不会报错，
    只会在下次重导时**悄悄少一栏**。
    """
    batch = _two_word_batch()
    json_path, _ = ac.save_batch(batch, tmp_path, pack_name="paper-box")
    rebuilt = ac.load_batch(json_path)
    assert _render(rebuilt) == _render(batch)


def test_load_batch_keeps_per_word_hits(tmp_path):
    """重导出来的跨词商品，逐词命中必须还在（不是被合成一个数）。"""
    json_path, _ = ac.save_batch(_two_word_batch(), tmp_path)
    rebuilt = ac.load_batch(json_path)
    entry = next(e for e in rebuilt.cross_word if e.offer.offer_id == "111")
    assert entry.hits_by_word == {"食品包装盒": 2, "茶叶包装盒": 1}


def test_load_batch_rejects_old_format_instead_of_inventing_hits(tmp_path):
    """★ 旧格式（没有 `hits_by_word`）**必须报错**，不能"能读多少读多少"。

    硬读出来会让跨词商品的逐词命中变成**编的数**，
    而那看起来跟真的完全一样 —— 没有人会去查。
    """
    path = tmp_path / "old.json"
    path.write_text(
        json.dumps(
            {
                "kind": "batch", "words": ["食品包装盒"],
                "per_word": [{
                    "keyword": "食品包装盒", "raw_total": 1, "unique_total": 1,
                    "kept": 1, "dropped_by_category": 0, "rounds": 3,
                    "rounds_failed": 0,
                }],
                "cross_word": [{
                    "offerId": "1", "title": "A", "price": "1",
                    "words": ["食品包装盒"], "hit_rounds": 2, "stats": {},
                }],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(ac.BatchFileError, match="旧格式"):
        ac.load_batch(path)


def test_load_batch_rejects_a_single_keyword_file(tmp_path):
    """单词结果与批量结果不是同一种东西，不能混着重导。"""
    path = tmp_path / "single.json"
    path.write_text(json.dumps({"keyword": "kw", "offers": []}), encoding="utf-8")
    with pytest.raises(ac.BatchFileError, match="不是批量结果"):
        ac.load_batch(path)


def test_load_batch_reports_a_missing_file(tmp_path):
    with pytest.raises(ac.BatchFileError, match="没有这个文件"):
        ac.load_batch(tmp_path / "nope.json")


def test_render_batch_file_writes_next_to_the_json_and_overwrites(tmp_path):
    """重导写在 JSON 旁边、同名换后缀，并且**覆盖** —— 就是要能反复重导。"""
    json_path, first = ac.save_batch(_two_word_batch(), tmp_path)
    first_mtime = first.stat().st_mtime_ns
    again = ac.render_batch_file(json_path, pack_name="包装印刷")
    assert again == json_path.with_suffix(".html")
    assert again.exists()
    assert again.stat().st_mtime_ns >= first_mtime
    assert "包装印刷" in again.read_text(encoding="utf-8")


def test_pack_labels_use_the_human_name_not_the_slug():
    """★ 报告标题要用行业名的中文，**不是 slug**。

    `paper-box` 出现在给总监看的标题上，就是"这件东西还没做完"的样子。
    """
    name, account = ac._pack_labels("paper-box")
    assert name and name != "paper-box"
    assert "包装" in name
    assert account, "行业包里记了采集账号，要带出来（溯源用）"


# ---------------------------------------------------------------- 详情层接进报告

def _with_details(batch, *, reference_year=2026, without_year_for=()):
    """给批次挂一份详情层（造数据，不碰网络）。"""
    from app.services.collector import offer_detail as od

    details = {}
    for entry in batch.cross_word:
        offer_id = entry.offer.offer_id
        founded = None if offer_id in without_year_for else 2016
        details[offer_id] = od.OfferDetail(
            offer_id=offer_id,
            title=entry.offer.title,
            price_text="9.9元",
            price=9.9,
            category_levels=["包装", "食品包装", "烘焙包装"],
            sku={"规格型号": "1500ML;10套"},
            merchant=od.Merchant(
                name="某简称", company=f"某某包装制品有限公司{offer_id}",
                city="温州", business_mode="生产加工", is_strength="是",
                factory_type="普通工厂", founded_year=founded,
            ),
        )
    batch.details = details
    batch.reference_year = reference_year
    return batch


def test_html_shows_shop_company_and_years_when_details_are_present():
    """L2 到位时，「店铺」用**公司全名**，并把成立年份与推算年限一起给出。"""
    batch = _with_details(_two_word_batch())
    html = _render(batch)
    assert "某某包装制品有限公司111" in html
    assert "2016 年成立" in html
    assert "约 10 年" in html, "2026 - 2016 = 10"
    assert "实力商家是" in html
    assert "生产加工" in html


def test_html_shows_the_year_but_no_span_when_founding_year_is_absent():
    """★ 缺成立年份时**只显示"未提供"，不推算年限**。

    拿别的东西顶（比如用商品上架时间倒推）会得出一个看起来完全正常的年限。
    这里让**所有**商品都缺年份 —— 否则别家的"约 10 年"会把断言带偏
    （这正是这版测试第一写法的毛病：断言全页文本，而不是断言那一行）。
    """
    batch = _with_details(_two_word_batch(), without_year_for=("111", "222", "333"))
    html = _render(batch)
    assert "成立年份未提供" in html
    assert "年成立" not in html
    assert "约 10 年" not in html


def test_html_marks_detail_price_when_it_differs_from_the_list_price():
    """★ L2 详情页价与 L1 列表页价**实测会不一样**（4/25 件）。

    两边一样时（L1 9.90 / 详情 9.9）不该标差异；真的不同才标出来。
    """
    from app.services.collector import offer_detail as od

    batch = _with_details(_two_word_batch())
    assert "这次有 0 件不一样" in _render(batch)
    assert "详情页 ¥12.5" not in _render(batch)

    batch.details["111"] = od.OfferDetail(
        offer_id="111", price=12.5,
        merchant=od.Merchant(company="某某有限公司"),
    )
    html = _render(batch)
    assert "详情页 ¥12.5" in html
    assert "这次有 1 件不一样" in html
    assert "<b>别把两层价格混着比</b>" in html


def test_html_profile_section_counts_from_the_details():
    """第 4 节「同行都是些什么厂」的计数只覆盖**有商家信息的那些**，并写明覆盖数。"""
    batch = _with_details(_two_word_batch())
    html = _render(batch)
    assert "同行都是些什么厂" in html
    assert "3/3 件有商家信息" in html, "覆盖数要写在标题里"
    assert "最短 10 年、最长 10 年" in html


def test_html_reports_detail_coverage_and_the_missing_note():
    """详情层没拿全时，**原因要写在页面上**（不是"这家没数据"）。"""
    batch = _with_details(_two_word_batch())
    batch.detail_note = "详情层有 2 件没拿到（不是「这家没有」，是我们没拿到）"
    html = _render(batch)
    assert "详情层有 2 件没拿到" in html


def test_detail_price_comparison_uses_the_reference_year_stored_on_the_batch():
    """★ 参考年**跟着批次走**，不由渲染时读系统时钟决定。

    否则同一份数据今天导和明年导，年限会自己变，而差异只有一个数字。
    """
    batch = _with_details(_two_word_batch(), reference_year=2030)
    assert "约 14 年" in _render(batch)
    batch.reference_year = 2026
    assert "约 10 年" in _render(batch)


def test_save_batch_round_trips_the_detail_layer(tmp_path):
    """★ 详情层也要能"不重采就重导" —— 否则补了的那几栏重导时会消失。"""
    batch = _with_details(_two_word_batch())
    json_path, _ = ac.save_batch(batch, tmp_path)
    rebuilt = ac.load_batch(json_path)
    assert _render(rebuilt) == _render(batch)
    assert rebuilt.reference_year == 2026
    detail = rebuilt.detail_of("111")
    assert detail is not None
    assert detail.merchant.company == "某某包装制品有限公司111"
    assert detail.sku == {"规格型号": "1500ML;10套"}


def test_old_batch_file_without_details_still_loads(tmp_path):
    """★ 早先落的批次没有 `details` 键 —— **不能因此读不出来**。

    读不出来的后果是"昨天的报告重导不了"，而人只会以为文件坏了。
    正确行为是：没有详情层就如实按"没有"渲染（页面会写明"没有接详情层"）。
    """
    batch = _two_word_batch()
    json_path, _ = ac.save_batch(batch, tmp_path)
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    del raw["details"]
    del raw["reference_year"]
    json_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    rebuilt = ac.load_batch(json_path)
    assert rebuilt.details == {}
    assert rebuilt.reference_year is None
    assert "没有接详情层" in _render(rebuilt)
