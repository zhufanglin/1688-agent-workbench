"""`offer_detail`（L2 详情层）的测试。

**夹具是真实返回体**（`tests/fixtures/offer-detail-samples.json`，2026-09-17 实测），
不是手编的样例 —— 这一层最容易犯的错就是"按想象的格式写解析器"，
而真实返回体里有表格、有中文小节名、有缺字段。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.collector import offer_detail as od

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "offer-detail-samples.json"

# 三个真实样本：全字段 / 带工厂类型 / **缺公司成立年份**
WITHOUT_YEAR = "962018710287"
FULL = "1032142920813"
WITH_FACTORY = "1046044041933"


@pytest.fixture(scope="module")
def samples() -> dict[str, dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["items"]


def _parse(samples: dict[str, dict], offer_id: str) -> od.OfferDetail:
    return od.parse_all_info(samples[offer_id]["all_info"], offer_id=offer_id)


# ---------------------------------------------------------------- 小节切分

def test_sections_are_split_on_line_started_hashes():
    text = "# A\n1\n# B\n2\n"
    assert od._split_sections(text) == {"A": "1", "B": "2"}


def test_hash_inside_a_value_does_not_split_a_section():
    """★ 属性值里会含 `#`（色号之类）。

    不锚定行首就会把一条属性值**腰斩**，而结果是"两段都还有内容" ——
    看起来完全正常，只是少了半句。
    """
    text = "# 商品SKU属性\n|属性名|属性值|\n|--|--|\n|颜色|深蓝#1F2A#33;10套|\n"
    parsed = od.parse_all_info(text)
    assert parsed.sku["颜色"] == "深蓝#1F2A#33;10套"


def test_table_header_and_separator_are_skipped():
    rows = od._parse_table("|属性名|属性值|\n|--|--|\n|商家名称|甲|\n")
    assert rows == [("商家名称", "甲")]


# ---------------------------------------------------------------- 真实夹具

def test_parses_real_fixture_end_to_end(samples):
    detail = _parse(samples, FULL)
    assert detail.offer_id == FULL
    assert "一次性餐盒" in detail.title
    assert detail.price_text == "3.2元"
    assert detail.price == 3.2
    assert detail.category_levels == ["包装", "食品包装", "烘焙包装"]
    assert detail.category_list_name == "包装 > 食品包装 > 烘焙包装"
    assert list(detail.sku) == ["规格型号"], "实测 SKU 属性只有规格型号这一项"


def test_shop_name_prefers_the_company_full_name(samples):
    """★ 报告里的「店铺」用**公司全名**，不用 `商家名称` 简称。

    简称（「温州忆北食品」）对不上工商，核不实"这是哪家公司"；
    全名（「温州市盒记食品有限公司」）才对得上。两个都留着，原文可查。
    """
    detail = _parse(samples, FULL)
    assert detail.merchant.name == "温州忆北食品"
    assert detail.merchant.company == "温州市盒记食品有限公司"
    assert detail.shop_name == "温州市盒记食品有限公司"


def test_merchant_fields_come_from_the_real_response(samples):
    detail = _parse(samples, WITH_FACTORY)
    merchant = detail.merchant
    assert merchant.city == "金华"
    assert merchant.business_mode == "生产加工"
    assert merchant.is_strength == "否"
    assert merchant.factory_type == "普通工厂"


def test_category_matches_l1_shape_so_the_two_layers_can_be_reconciled(samples):
    """L2 的类目要和 L1 的 `categoryListName` **同形状**，否则对不上账。

    实测 25/25 件两层的类目路径完全一致 —— 这是"按商品对上"最硬的一条。
    """
    assert _parse(samples, FULL).category_list_name == "包装 > 食品包装 > 烘焙包装"


# ---------------------------------------------------------------- 缺字段：不许猜

def test_missing_founding_year_stays_none_instead_of_being_guessed(samples):
    """★ 真实样本里就有一件**没有 `公司成立年份`**。

    读不到就留 `None` —— 不许拿别的东西顶（比如 `地址`、比如往年的默认值）。
    填一个"看起来像真的"年份，报告上完全看不出来是编的。
    """
    detail = _parse(samples, WITHOUT_YEAR)
    assert detail.merchant is not None, "商家信息小节是有的，只是少了这一项"
    assert detail.merchant.founded_year is None
    assert detail.merchant.years_until(2026) is None


def test_absent_merchant_section_is_none_not_an_empty_merchant():
    """★ 「整节缺失」与「小节在、某字段空」是两件事 —— 报告里要分开说。

    前者只能写"没有商家信息"，后者可以写"成立年份没给"。
    合成一个空对象就把这个区别丢掉了。
    """
    detail = od.parse_all_info("# 商品标题\n甲\n# 商品价格\n2元\n")
    assert detail.merchant is None
    assert detail.shop_name == ""
    assert detail.price == 2.0


def test_missing_price_is_none_not_zero():
    """价格读不出来填 0，会混进价格分布里变成一个**看起来正常的假零点**。"""
    detail = od.parse_all_info("# 商品价格\n面议\n")
    assert detail.price is None


def test_empty_and_garbage_text_does_not_crash():
    for text in ("", "   ", "没有小节的一坨文本", "# 商品标题\n"):
        detail = od.parse_all_info(text)
        assert detail.offer_id == ""
        assert detail.category_levels == []
        assert detail.merchant is None


# ---------------------------------------------------------------- 小解析器

@pytest.mark.parametrize(
    "raw,expected",
    [
        ("3.2元", 3.2), ("7.60元", 7.6), ("3.2", 3.2),
        ("￥12.00", 12.0), ("1,280元", 1280.0),
        ("面议", None), ("", None), (None, None), ("-", None),
    ],
)
def test_parse_price(raw, expected):
    assert od._parse_price(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2016", 2016), ("2016年成立", 2016), ("成立于 2017 年", 2017),
        ("--", None), ("", None), (None, None),
        # ★ 相对表述（"成立20年"）**不接** —— 那需要参考年，会引入时钟依赖，
        #   而报告要求"同一批数据两次渲染逐字一致"。
        ("成立20年", None), ("20", None), ("1998-03", 1998),
    ],
)
def test_parse_year(raw, expected):
    assert od._parse_year(raw) == expected


def test_years_until_needs_an_explicit_reference_year():
    """★ 参考年显式传参，不读系统时钟。

    读时钟的话，同一份数据今天导和明天导**结果会不一样**，
    而差异只有一个数字 —— 极难发现。这条和 `generated_at` 可注入是同一个理由。
    """
    merchant = od.Merchant(founded_year=2016)
    assert merchant.years_until(2026) == 10
    assert merchant.years_until(2016) == 0
    assert merchant.years_until(2015) is None, "还没成立不能算出负数年"


def test_years_until_is_none_without_a_year():
    assert od.Merchant().years_until(2026) is None


# ---------------------------------------------------------------- 抓取编排

def _response(biz: dict) -> SimpleNamespace:
    return SimpleNamespace(model={"bizData": biz})


def test_fetch_parses_each_item_and_reports_coverage(samples):
    def call(code, params, *, ak, timeout, **kw):
        assert code == "offer_detail"
        return _response({
            i: {"all_info": samples[i]["all_info"]} for i in params["item_id"]
        })

    result = od.fetch_details([FULL, WITH_FACTORY, WITHOUT_YEAR], ak="fake",
                              interval=0, call=call, sleep=lambda _s: None)
    assert len(result.details) == 3
    assert result.missing == []
    assert result.coverage == 1.0
    assert result.details[FULL].price == 3.2


def test_fetch_chunks_and_reports_progress():
    seen: list[int] = []

    def call(code, params, *, ak, timeout, **kw):
        seen.append(len(params["item_id"]))
        return _response({i: {"all_info": f"# 商品标题\n{i}\n"} for i in params["item_id"]})

    result = od.fetch_details([str(i) for i in range(20)], ak="fake", chunk=8,
                              interval=0, call=call, sleep=lambda _s: None,
                              on_chunk=lambda done, total, got: seen.append(-done))
    assert seen[:3] == [8, -1, 8], "按 8 切块，并在每块后回调进度"
    assert len(result.details) == 20


def test_one_bad_chunk_does_not_throw_away_the_others():
    """★ 单块失败不中断整体 —— 与 `collect_keyword` 同一个取舍：
    已经拿到的那些仍然有价值，但**失败必须计数并报出来**。"""
    state = {"n": 0}

    def call(code, params, *, ak, timeout, **kw):
        state["n"] += 1
        if state["n"] == 2:
            raise RuntimeError("模拟网络抖动")
        return _response({i: {"all_info": f"# 商品标题\n{i}\n"} for i in params["item_id"]})

    result = od.fetch_details([str(i) for i in range(24)], ak="fake", chunk=8,
                              interval=0, call=call, sleep=lambda _s: None)
    assert result.failed_chunks == 1
    assert len(result.details) == 16
    assert len(result.missing) == 8
    assert any("没拿到详情" in n for n in result.notes)


def test_missing_items_are_listed_not_silently_dropped():
    """★ 请求了但没返回，**必须列出来**。

    悄悄少几件，报告上只显示"这家没数据"——
    读的人会以为"这家没有公司"，而实际是我们没拿到。
    """
    def call(code, params, *, ak, timeout, **kw):
        return _response({params["item_id"][0]: {"all_info": "# 商品标题\n甲\n"}})

    result = od.fetch_details(["1", "2", "3"], ak="fake", interval=0,
                              call=call, sleep=lambda _s: None)
    assert result.missing == ["2", "3"]
    assert result.coverage == pytest.approx(1 / 3)


def test_response_without_bizdata_counts_as_a_failed_chunk():
    def call(code, params, *, ak, timeout, **kw):
        return SimpleNamespace(model={"something": "else"})

    result = od.fetch_details(["1"], ak="fake", interval=0, call=call, sleep=lambda _s: None)
    assert result.failed_chunks == 1
    assert result.details == {}
    assert any("bizData" in n for n in result.notes)


def test_blank_all_info_is_skipped_and_counted_as_missing():
    def call(code, params, *, ak, timeout, **kw):
        return _response({"1": {"all_info": "   "}, "2": {"all_info": "# 商品标题\n乙\n"}})

    result = od.fetch_details(["1", "2"], ak="fake", interval=0, call=call, sleep=lambda _s: None)
    assert list(result.details) == ["2"]
    assert result.missing == ["1"]


def test_empty_item_ids_is_rejected():
    with pytest.raises(ValueError):
        od.fetch_details([], ak="fake")


def test_chunk_size_must_be_positive():
    with pytest.raises(ValueError):
        od.fetch_details(["1"], ak="fake", chunk=0)


def test_interval_is_used_between_chunks_but_not_after_the_last():
    """17 件按 8 切 → 3 块 → **只该睡 2 次**（最后一块之后不再白等）。"""
    slept: list[float] = []

    def call(code, params, *, ak, timeout, **kw):
        return _response({i: {"all_info": "# 商品标题\n甲\n"} for i in params["item_id"]})

    od.fetch_details([str(i) for i in range(17)], ak="fake", chunk=8, interval=1.5,
                     call=call, sleep=slept.append)
    assert slept == [1.5, 1.5]


def test_explicit_none_sleep_falls_back_to_the_real_one(monkeypatch):
    """★ 调用方显式传 `sleep=None` **不能把默认值顶掉**。

    踩过一次：`add_details_to_file(sleep=None)` 一路传进来，这里拿到 None，
    于是**第一块成功之后**跑到第二块才 `TypeError: 'NoneType' object is not callable` ——
    看起来像网络问题，其实是参数被顶掉了。
    """
    calls: list[float] = []
    monkeypatch.setattr(od.time, "sleep", lambda s: calls.append(s))

    def call(code, params, *, ak, timeout, **kw):
        return _response({i: {"all_info": "# 商品标题\n甲\n"} for i in params["item_id"]})

    result = od.fetch_details([str(i) for i in range(17)], ak="fake", chunk=8,
                              interval=0.01, call=call, sleep=None)
    assert len(result.details) == 17
    assert calls == [0.01, 0.01]


def test_explicit_none_call_falls_back_to_the_real_one(monkeypatch):
    """同上：`call=None` 要退回真实实现（这里换成假的，验证"确实用了默认那个"）。"""
    used: list[str] = []

    def fake_workflow(code, params, *, ak, timeout, **kw):
        used.append(code)
        return _response({i: {"all_info": "# 商品标题\n甲\n"} for i in params["item_id"]})

    monkeypatch.setattr(od.ask, "workflow", fake_workflow)
    result = od.fetch_details(["1"], ak="fake", interval=0, call=None, sleep=lambda _s: None)
    assert used == ["offer_detail"]
    assert "1" in result.details


def test_render_details_states_the_reference_year_and_the_meaning_of_the_column():
    detail = od.parse_all_info("# 商家信息\n|属性名|属性值|\n|--|--|\n|公司成立年份|2016|\n",
                               offer_id="1")
    result = od.DetailResult(details={"1": detail}, requested=["1"])
    text = od.render_details(result, reference_year=2026)
    assert "截至 2026 年" in text
    assert "公司" in text and "不是店铺开通" in text
