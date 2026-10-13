"""`archive`（竞品档案表 + 数据字典）的测试。

这一层的产出是**字段契约**，所以测试的重点不是"能不能存"，而是
**契约与实现会不会分叉**、以及**哪些东西不该进变更指纹**。
那两类错都不会报错，只会在很久以后表现为"统计结果不对"。
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest

from app.services.collector import api_collect as ac
from app.services.collector import archive as ar
from app.services.collector import offer_detail as od

CAT_PACK = "包装 > 食品包装 > 烘焙包装"


# ---------------------------------------------------------------- 造数据

def _payload(round_specs: list[list[tuple[str, str, str]]]) -> list[dict]:
    payloads = []
    for spec in round_specs:
        data = {}
        for offer_id, category, title in spec:
            data[offer_id] = {
                "offerId": offer_id,
                "title": title,
                "price": "3.20",
                "image": "https://cbu01.alicdn.com/x.jpg",
                "stats": {
                    "categoryListName": category,
                    "categoryName": category.split(">")[-1].strip(),
                    "goodRates": 100.0,
                    "repurchaseRate": "0.34615384615384615",
                    "collectionRate24h": "1.0",
                    "last30DaysSales": "200+",
                    "totalSales": "900+",
                    "totalOrder": "200+",
                    "downstreamOffer": "9",
                    "remarkCnt": 133,
                    "earliestListingTime": "2026-03-13 16:35:10",
                    "latestUpdateTime": "2026-09-11 22:22:13",
                },
            }
        payloads.append({"data": data})
    return payloads


def _fake_call(payloads):
    seq = list(payloads)

    def call(path, body, *, ak, timeout, **kw):
        return SimpleNamespace(model=seq.pop(0))

    return call


def _batch(*, with_details: bool = True):
    """一个两词批次（可选挂 L2 详情）。"""
    row_a = ac.collect_keyword(
        "食品包装盒", rounds=2, ak="fake", interval=0,
        call=_fake_call(_payload([[("111", CAT_PACK, "纸盒A")], [("111", CAT_PACK, "纸盒A")]])),
        sleep=lambda _s: None,
    )
    row_b = ac.collect_keyword(
        "茶叶包装盒", rounds=1, ak="fake", interval=0,
        call=_fake_call(_payload([[("222", CAT_PACK, "茶盒B")]])),
        sleep=lambda _s: None,
    )
    batch = ac.batch_from_rows([row_a, row_b])
    if with_details:
        batch.details = {
            "111": od.OfferDetail(
                offer_id="111", title="纸盒A", price_text="3.2元", price=3.2,
                category_levels=["包装", "食品包装", "烘焙包装"],
                sku={"规格型号": "1500ML;10套"},
                merchant=od.Merchant(
                    name="简称甲", company="某某包装制品有限公司", city="温州",
                    business_mode="生产加工", is_strength="是",
                    factory_type="普通工厂", founded_year=2016,
                ),
                raw_sections={"商品ID": "111", "商家信息": "|属性名|属性值|"},
            ),
        }
        batch.reference_year = 2026
    return batch


def _conn(tmp_path) -> sqlite3.Connection:
    return ar.open_archive(tmp_path / "a.sqlite3")


# ---------------------------------------------------------------- 契约 vs 表

def test_ddl_columns_match_the_contract_exactly(tmp_path):
    """★★ **表里的列必须与 `FIELDS` 一一对应**（名字、顺序都算）。

    这是本模块最重要的一条护栏：加了列却没写进 `FIELDS`（或反过来）
    会让**数据字典与真实表结构分叉** —— 而分叉不报错，
    只会在别人照字典写 SQL 时才发现"No such column"。
    """
    conn = _conn(tmp_path)
    live = [r["name"] for r in conn.execute(f"PRAGMA table_info({ar.TABLE})")]
    assert live == [f.name for f in ar.FIELDS]
    conn.close()


def test_not_null_in_the_contract_is_not_null_in_the_table(tmp_path):
    """契约里 `nullable=False` 的，表里必须是 NOT NULL —— 可空性不能只说在文档上。"""
    conn = _conn(tmp_path)
    live = {r["name"]: r for r in conn.execute(f"PRAGMA table_info({ar.TABLE})")}
    for spec in ar.FIELDS:
        actual = bool(live[spec.name]["notnull"])
        assert actual == (not spec.nullable), f"{spec.name} 的可空性与契约不一致"
    conn.close()


def test_primary_key_is_industry_plus_offer_id(tmp_path):
    """★ 主键是 `(industry, offer_id)`：同一商品被两个行业包采到要各存一行。"""
    conn = _conn(tmp_path)
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    ar.upsert(conn, rows, batch_id="b1")
    other = ar.rows_from_batch(_batch(), industry="other-pack")
    stats = ar.upsert(conn, other, batch_id="b1", seen_at="2026-09-17T19:00:00")
    assert stats.inserted == len(other), "换了行业包应当是新增，不是覆盖"
    total = conn.execute(f"SELECT COUNT(*) AS n FROM {ar.TABLE}").fetchone()["n"]
    assert total == len(rows) + len(other)
    conn.close()


def test_open_archive_is_idempotent(tmp_path):
    path = tmp_path / "a.sqlite3"
    first = ar.open_archive(path)
    first.close()
    second = ar.open_archive(path)  # 再开一次不该炸
    second.close()


def test_field_spec_lookup_rejects_unknown_names():
    with pytest.raises(KeyError):
        ar.field_spec("nope")


# ---------------------------------------------------------------- 数据字典

def test_dictionary_covers_every_field_and_every_exclusion_reason():
    """★ 字典由 `FIELDS` 生成 —— 所以它必须覆盖**所有**字段与**所有**排除理由。

    排除理由尤其容易漏：漏一条，读的人就会以为"这个字段是忘了放进哈希"。
    """
    text = ar.render_dictionary(generated_at="2026-09-17")
    for spec in ar.FIELDS:
        assert f"`{spec.name}`" in text, f"字典里没有 {spec.name}"
    for spec in ar.FIELDS:
        if not spec.in_change_hash and spec.exclude_reason:
            assert spec.exclude_reason in text, f"{spec.name} 的排除理由没进字典"
    assert "不要手改本文件" in text, "字典必须写明它是由代码生成的"


def test_dictionary_lists_the_change_hash_whitelist():
    text = ar.render_dictionary(generated_at="2026-09-17")
    for name in ar.CHANGE_HASH_FIELDS:
        assert f"`{name}`" in text
    assert "content_hash" in text


def test_dictionary_is_deterministic_with_a_fixed_date():
    assert (ar.render_dictionary(generated_at="2026-09-17")
            == ar.render_dictionary(generated_at="2026-09-17"))


def test_whitelist_covers_the_things_a_seller_would_notice():
    """白名单要包含**商家真的改了才算变**的那些（价格、标题、属性、店铺）。"""
    for name in ("price_list", "price_detail", "title", "sku_json",
                 "shop_company", "good_rate", "sales_30d_raw"):
        assert name in ar.CHANGE_HASH_FIELDS, f"{name} 应该参与变更判断"


def test_metadata_is_excluded_from_the_whitelist():
    """★ 元数据绝不能进白名单。

    `last_seen_at` / `seen_batches` 每次采集都会变 —— 进了哈希，
    **每一行每次都被判成「变了」**，1.10 的增量采集彻底失效，
    而它看起来还在正常工作（只是每次都全量重跑）。
    """
    for name in ("last_seen_at", "first_seen_at", "last_batch_id",
                 "seen_batches", "content_hash", "field_hashes", "raw_json"):
        assert name not in ar.CHANGE_HASH_FIELDS, f"{name} 不该参与变更判断"


def test_collection_attributes_are_excluded_from_the_whitelist():
    """★ 采集属性（出现在哪些词下、命中几轮）**不是商品属性**。

    换个词表它就会变，而商品本身没变 —— 进哈希会让增量采集天天误报。
    """
    for name in ("source_keywords", "hit_rounds_by_word", "word_count"):
        assert name not in ar.CHANGE_HASH_FIELDS


# ---------------------------------------------------------------- 归一化

def test_rows_require_an_industry():
    with pytest.raises(ValueError, match="industry"):
        ar.rows_from_batch(_batch(), industry="  ")


def test_count_is_stored_as_raw_value_and_bound(tmp_path):
    """★★ 计数必须**三件一起存**。

    只存数值，下游会把 `200+` 当 200 算均值 —— 结论整体偏低，
    **而它看起来完全正常**。
    """
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    row = next(r for r in rows if r["offer_id"] == "111")
    assert row["sales_30d_raw"] == "200+"
    assert row["sales_30d_value"] == 200.0
    assert row["sales_30d_bound"] == "at_least"
    assert row["sales_total_bound"] == "at_least"


def test_missing_count_is_unknown_not_zero():
    """`-`（平台没给）→ `unknown` / `None`，**不是 0**。填 0 会混进一批假零点。"""
    payloads = _payload([[("333", CAT_PACK, "无铺货数")]])
    payloads[0]["data"]["333"]["stats"]["downstreamOffer"] = "-"
    payloads[0]["data"]["333"]["stats"]["collectionRate24h"] = None
    row_batch = ac.batch_from_rows([ac.collect_keyword(
        "kw", rounds=1, ak="fake", interval=0,
        call=_fake_call(payloads), sleep=lambda _s: None,
    )])
    row = ar.rows_from_batch(row_batch, industry="paper-box")[0]
    assert row["downstream_offers_raw"] == "-"
    assert row["downstream_offers_value"] is None
    assert row["collect_rate_24h"] is None


def test_rates_are_normalized_to_zero_one_despite_different_source_units():
    """★★ 两个「率」的原始量纲不一样，落库前必须统一到 0-1。

    `goodRates` 是 **0-100 的百分数**（`100.0`）；
    `repurchaseRate` 是**字符串形式的 0-1 小数**（`'0.346…'`）。
    同一个动作（除以 100）用在复购率上就会把 34.6% 变成 0.346%——
    而那个数看起来也像个小比率，不报错。
    """
    row = ar.rows_from_batch(_batch(), industry="paper-box")[0]
    assert row["good_rate"] == 1.0
    assert row["repurchase_rate"] == pytest.approx(0.34615384615384615)
    assert 0.0 <= row["repurchase_rate"] <= 1.0
    assert 0.0 <= row["good_rate"] <= 1.0


def test_rows_without_details_leave_l2_columns_empty_not_fabricated():
    """没有详情层时，L2 那几栏留空 —— **不许拿相近的字段顶**。"""
    rows = ar.rows_from_batch(_batch(with_details=False), industry="paper-box")
    row = rows[0]
    assert row["shop_name"] == "" and row["shop_company"] == ""
    assert row["founded_year"] is None
    assert row["factory_type"] == ""
    assert row["sku_json"] == "{}"
    assert row["price_detail"] == ""
    assert "l2_sections" not in json.loads(row["raw_json"])


def test_raw_json_keeps_both_layers_as_evidence():
    """每条断言都要能顺着 `raw_json` 回到出处 —— 它是这张表能被信任的前提。"""
    row = ar.rows_from_batch(_batch(), industry="paper-box")[0]
    raw = json.loads(row["raw_json"])
    assert raw["l1_stats"]["last30DaysSales"] == "200+"
    assert raw["l2_sections"]["商品ID"] == "111"


def test_url_is_constructed_from_the_offer_id():
    row = ar.rows_from_batch(_batch(), industry="paper-box")[0]
    assert row["url"] == "https://detail.1688.com/offer/111.html"


def test_collection_attributes_are_recorded_even_though_they_are_not_in_the_hash():
    """不算变化 ≠ 不记录：跨词信号仍然要落库（它是"核心商品"的判断依据）。"""
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    row = next(r for r in rows if r["offer_id"] == "111")
    assert json.loads(row["source_keywords"]) == ["食品包装盒"]
    assert row["word_count"] == 1
    assert json.loads(row["hit_rounds_by_word"]) == {"食品包装盒": 2}


# ---------------------------------------------------------------- 指纹

def test_hash_ignores_collection_metadata():
    """★ 改元数据**不该**让指纹变 —— 否则每次采集都"全变了"。"""
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    base = dict(rows[0])
    for field_name, value in (("last_seen_at", "2030-01-01T00:00:00"),
                              ("seen_batches", 99),
                              ("last_batch_id", "another"),
                              ("first_seen_at", "2000-01-01T00:00:00")):
        tampered = dict(base)
        tampered[field_name] = value
        assert ar.content_hash(tampered) == ar.content_hash(base), f"{field_name} 不该影响指纹"


def test_hash_ignores_collection_attributes():
    """★ 改"出现在哪些词下"**不该**让指纹变 —— 商品本身没变。"""
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    base = dict(rows[0])
    tampered = dict(base, source_keywords='["另一个词"]', hit_rounds_by_word='{"另一个词": 1}',
                    word_count=3)
    assert ar.content_hash(tampered) == ar.content_hash(base)


def test_hash_changes_when_a_seller_visible_field_changes():
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    base = dict(rows[0])
    for field_name, value in (("price_list", "9.90"), ("title", "改了标题"),
                              ("shop_company", "换了公司"), ("sku_json", '{"规格型号": "换了"}')):
        tampered = dict(base, **{field_name: value})
        assert ar.content_hash(tampered) != ar.content_hash(base), f"{field_name} 应该影响指纹"


def test_changed_fields_names_what_actually_changed():
    """1.10 要的是"变了什么"，不是"变了" —— 所以逐字段指纹必须能点出名字。"""
    old = ar.field_hashes({"price_list": "3.20", "title": "甲"})
    new = ar.field_hashes({"price_list": "9.90", "title": "甲"})
    assert ar.changed_fields(old, new) == ["price_list"]


def test_changed_fields_is_empty_when_nothing_changed():
    same = ar.field_hashes({"price_list": "3.20"})
    assert ar.changed_fields(same, same) == []


# ---------------------------------------------------------------- 落库语义

def test_first_import_sets_first_seen_equal_to_last_seen(tmp_path):
    conn = _conn(tmp_path)
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    stats = ar.upsert(conn, rows, batch_id="b1", seen_at="2026-09-17T18:00:00")
    assert stats.inserted == len(rows)
    row = conn.execute(f"SELECT * FROM {ar.TABLE} WHERE offer_id='111'").fetchone()
    assert row["first_seen_at"] == "2026-09-17T18:00:00"
    assert row["last_seen_at"] == "2026-09-17T18:00:00"
    assert row["seen_batches"] == 1
    conn.close()


def test_second_import_of_the_same_data_counts_as_unchanged(tmp_path):
    """★ 「看到了」与「变了」必须分开 —— 两者都会更新 `last_seen_at`。

    只看时间戳分不出来，而 1.10 要的恰恰是后者。
    """
    conn = _conn(tmp_path)
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    ar.upsert(conn, rows, batch_id="b1", seen_at="2026-09-17T18:00:00")
    stats = ar.upsert(conn, rows, batch_id="b2", seen_at="2026-09-18T09:00:00")
    assert (stats.inserted, stats.updated, stats.unchanged) == (0, 0, len(rows))
    row = conn.execute(f"SELECT * FROM {ar.TABLE} WHERE offer_id='111'").fetchone()
    assert row["last_seen_at"] == "2026-09-18T09:00:00"
    assert row["seen_batches"] == 2
    assert row["first_seen_at"] == "2026-09-17T18:00:00", "首次见到的时间不许被覆盖"
    conn.close()


def test_a_real_change_is_reported_with_the_field_name(tmp_path):
    conn = _conn(tmp_path)
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    ar.upsert(conn, rows, batch_id="b1", seen_at="2026-09-17T18:00:00")

    tampered = [dict(r) for r in rows]
    target = next(r for r in tampered if r["offer_id"] == "111")
    target["price_list"] = "9.90"
    target["price_list_value"] = 9.9

    stats = ar.upsert(conn, tampered, batch_id="b2", seen_at="2026-09-18T09:00:00")
    assert stats.updated == 1
    assert stats.changed_field_counts.get("price_list") == 1
    row = conn.execute(f"SELECT * FROM {ar.TABLE} WHERE offer_id='111'").fetchone()
    assert row["price_list"] == "9.90"
    assert row["first_seen_at"] == "2026-09-17T18:00:00"
    conn.close()


def test_summary_mentions_the_top_changed_fields(tmp_path):
    conn = _conn(tmp_path)
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    ar.upsert(conn, rows, batch_id="b1")
    tampered = [dict(r) for r in rows]
    tampered[0]["title"] = "改了"
    stats = ar.upsert(conn, tampered, batch_id="b2")
    assert "title" in stats.summary()
    assert "有变化 1" in stats.summary()
    conn.close()


def test_overview_counts_rows_and_shop_coverage(tmp_path):
    conn = _conn(tmp_path)
    ar.upsert(conn, ar.rows_from_batch(_batch(), industry="paper-box"), batch_id="b1")
    text = ar.render_table_overview(conn)
    assert "paper-box" in text
    assert "2 行" in text
    assert "有店铺信息的 1" in text, "只有 111 有详情"
    conn.close()
