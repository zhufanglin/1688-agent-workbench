"""L1 列表层采集：归一化（纯函数）+ 落盘。

**只测能在单测里验的那部分。** 选择器、点击、键盘这些要真页面，单测里不碰 ——
写一个假装能测的测试比不写更坏，因为它会给人"这块验过了"的错觉。

这一层的判据是两条：
  * **缺字段不许编值**（读不到就是 None，并且要计数）
  * **两种"丢"必须分开记**：整条丢弃 vs 字段缺失
"""
from __future__ import annotations

import gzip
import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.services.collector.search_list import (
    SEARCH_BOX_FINDER,
    SEARCH_CONFIRMED,
    CollectorNotReady,
    offer_id_of,
    parse_cards,
    parse_moq,
    parse_price,
    parse_years,
    require_confirmed,
)
from app.services.collector.store import BatchStore, new_batch_id, save_batch


# ---- 价格：认不出来就留空，绝不用 0 顶替 -----------------------------------

@pytest.mark.parametrize("text,low,high", [
    ("¥2.80 - 3.50", "2.80", "3.50"),
    ("￥2.8起批", "2.8", "2.8"),
    ("2.80~3.50", "2.80", "3.50"),
    ("1,200.00 元", "1200.00", "1200.00"),
])
def test_price_parses_range_and_singles(text, low, high):
    parsed_low, parsed_high, ok = parse_price(text)
    assert ok
    assert parsed_low == Decimal(low) and parsed_high == Decimal(high)


@pytest.mark.parametrize("text", [None, "", "面议", "价格电议"])
def test_price_failure_stays_empty(text):
    """认不出来就是空的。**填 0 会让下游价格带统计里混进一个假零点。**"""
    low, high, ok = parse_price(text)
    assert (low, high, ok) == (None, None, False)


def test_price_keeps_the_raw_text_verbatim():
    """原始文本必须原样留着 —— 解析规则改了之后要能重新解析历史数据。"""
    result = parse_cards(
        [{"position": 1, "title": "彩盒", "price": "¥2.80 - 3.50",
          "url": "https://detail.1688.com/offer/123456.html"}],
        batch_id="b1", keyword="食品类包装盒", category_leaf="纸盒", collected_at="T",
    )
    assert result.cards[0].price_text == "¥2.80 - 3.50"
    assert result.cards[0].price_low == Decimal("2.80")


def test_platform_normalisation_is_compared_in_decimal():
    """平台会把 2.80 归一成 2.8 —— 比对必须走十进制，不能比字符串。"""
    low, _, _ = parse_price("2.8")
    assert low == Decimal("2.80")


# ---- 起订量 / 店铺年限 / 商品号 --------------------------------------------

@pytest.mark.parametrize("text,expected", [("≥1000个", 1000), ("500 起订", 500), ("1,000", 1000)])
def test_moq_parses(text, expected):
    value, ok = parse_moq(text)
    assert ok and value == expected


@pytest.mark.parametrize("text", [None, "", "起订量面议"])
def test_moq_failure_stays_empty(text):
    assert parse_moq(text) == (None, False)


def test_years_only_from_explicit_year_text():
    assert parse_years("义乌市某某包装厂 12年") == 12
    assert parse_years("诚信通 3 年") == 3
    assert parse_years("义乌市某某包装厂") is None


@pytest.mark.parametrize("url,expected", [
    ("https://detail.1688.com/offer/123456789.html", "123456789"),
    ("https://detail.1688.com/selloffer/987.html?x=1", "987"),
    ("https://www.1688.com/", None),
])
def test_offer_id_extraction(url, expected):
    assert offer_id_of(url) == expected


# ---- 卡片归一 --------------------------------------------------------------

FULL_CARD = {
    "position": 1,
    "title": "食品包装盒定制 白卡纸彩盒",
    "price": "¥2.80 - 3.50",
    "moq": "≥1000个",
    "sold": "成交 128 笔",
    "shop": "义乌市某某包装厂 12年",
    "image": "https://cbu01.alicdn.com/img/x.jpg",
    "url": "https://detail.1688.com/offer/123456789.html",
}


def test_full_card_parses_without_missing_fields():
    result = parse_cards([FULL_CARD], batch_id="b1", keyword="食品类包装盒",
                         category_leaf="纸盒", collected_at="2026-09-16T00:00:00Z")
    assert result.ok
    card = result.cards[0]
    assert card.offer_id == "123456789"
    assert card.position == 1
    assert card.missing == [] and card.unparsed == []
    assert result.missing_counts == {}


def test_missing_fields_are_recorded_not_invented():
    """关键：缺字段要**记下来**，因为下游按字段算覆盖率时用的正是这个分母。"""
    raw = dict(FULL_CARD)
    raw.pop("sold")
    raw["price"] = "面议"
    result = parse_cards([raw], batch_id="b1", keyword="食品类包装盒",
                         category_leaf="纸盒", collected_at="T")
    card = result.cards[0]
    assert card.sold_text is None
    assert card.price_low is None, "读不出价格就不填，不许用 0 顶替"
    assert "sold" in card.missing and "price" in card.unparsed
    assert result.missing_counts == {"sold": 1}


def test_card_without_a_usable_link_is_dropped_with_a_reason():
    """位置会因此断号 —— 所以要能解释出为什么少了一条。"""
    result = parse_cards(
        [FULL_CARD, {"position": 2, "title": "没有链接的卡片", "url": ""}],
        batch_id="b1", keyword="k", category_leaf="纸盒", collected_at="T",
    )
    assert len(result.cards) == 1
    assert len(result.dropped) == 1
    assert "链接" in result.dropped[0]["reason"]


def test_duplicate_offers_are_dropped_but_counted():
    """同一条商品在结果页里出现两次是常事，重复计数会让"前排 30 条"变成假的。"""
    twin = dict(FULL_CARD, position=2)
    result = parse_cards([FULL_CARD, twin], batch_id="b1", keyword="k",
                         category_leaf="纸盒", collected_at="T")
    assert len(result.cards) == 1
    assert any("重复" in item["reason"] for item in result.dropped)


def test_position_is_preserved_even_when_everything_else_is_missing():
    """位置是后面所有「前排 vs 后排」统计的关键变量，不能因为别的字段缺就丢。"""
    result = parse_cards(
        [{"position": 7, "url": "https://detail.1688.com/offer/1.html"}],
        batch_id="b1", keyword="k", category_leaf="纸盒", collected_at="T",
    )
    assert result.cards[0].position == 7
    assert set(result.missing_counts) == {"title", "price", "moq", "sold", "shop", "image"}


def test_parse_is_deterministic():
    a = parse_cards([FULL_CARD], batch_id="b1", keyword="k", category_leaf="纸盒", collected_at="T")
    b = parse_cards([FULL_CARD], batch_id="b1", keyword="k", category_leaf="纸盒", collected_at="T")
    assert a.model_dump() == b.model_dump()


def test_garbage_input_does_not_crash_the_parse():
    """页面改版时抽出来的东西可能是任何形状；这里不许抛，只许记。"""
    result = parse_cards([None, "字符串", 42, {}], batch_id="b1", keyword="k",
                         category_leaf="纸盒", collected_at="T")
    assert not result.ok
    assert len(result.dropped) == 4


# ---- 选择器未确认时不许跑 --------------------------------------------------

def test_collection_refuses_to_start_while_selectors_are_unconfirmed():
    """猜一个选择器去点，比不跑更坏 —— 它可能点到别的东西，而风控现场不可逆。"""
    if SEARCH_CONFIRMED and SEARCH_BOX_FINDER:
        pytest.skip("选择器已在真机上确认，这条守卫不再适用")
    with pytest.raises(CollectorNotReady) as info:
        require_confirmed()
    assert "真页面" in str(info.value)


# ---- 落盘 ------------------------------------------------------------------

def test_batch_writes_meta_cards_and_compressed_snapshots(tmp_path: Path):
    batch_id = new_batch_id("食品类包装盒")
    save_batch(
        tmp_path,
        batch_id=batch_id,
        meta={"keyword": "食品类包装盒", "cards_collected": 1},
        cards=[FULL_CARD],
        snapshots={1: "<html>第一条</html>"},
    )
    store = BatchStore(tmp_path, batch_id)
    assert store.read_meta()["keyword"] == "食品类包装盒"
    assert len(store.load_cards()) == 1

    snapshot = store.snapshots / "001.html.gz"
    assert snapshot.is_file()
    # 必须真的压缩过：服务器出网只有 3 Mbps，不压的话 50 条能到几十 MB
    assert gzip.decompress(snapshot.read_bytes()).decode("utf-8") == "<html>第一条</html>"
    assert snapshot.stat().st_size < len("<html>第一条</html>".encode()) + 40


def test_cards_are_appended_not_overwritten(tmp_path: Path):
    """采集是长任务，中途被风控打断是常态 —— 攒着写的话一打断就什么都没留下。"""
    store = BatchStore(tmp_path, "b1")
    store.append_cards([{"position": 1}])
    store.append_cards([{"position": 2}])
    assert [c["position"] for c in store.load_cards()] == [1, 2]


def test_batch_id_carries_keyword_and_time(tmp_path: Path):
    """目录名要看得出"什么时候采的什么" —— 元数据会丢，目录名不会。"""
    from datetime import datetime, timezone

    batch_id = new_batch_id("酒类礼盒", when=datetime(2026, 9, 16, 10, 30, tzinfo=timezone.utc))
    assert batch_id.startswith("20260916-103000")
    assert "酒类礼盒" in batch_id


def test_batch_id_strips_path_separators():
    """关键词里带 / 或 : 会把批次目录写到别的地方去。"""
    batch_id = new_batch_id("a/b:c*d")
    assert "/" not in batch_id and ":" not in batch_id and "*" not in batch_id


def test_missing_batch_meta_raises_instead_of_returning_empty(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        BatchStore(tmp_path, "nope").read_meta()


def test_load_cards_on_an_empty_batch_returns_empty_list(tmp_path: Path):
    assert BatchStore(tmp_path, "b1").load_cards() == []
