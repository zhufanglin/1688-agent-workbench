"""1.10 增量采集（详情层刷新）的测试。

这一层要防的错，全都是**"看起来还在正常工作"**那一类：

* **排序不确定** → 每次刷新都取同一批，另一批**永远轮不到**，而页面每次都说"刷新了 12 条"；
* **拿"平台更新时间"当跳过判据** → 那个字段实测会抖（甚至倒退），漏掉的变更**是静默的**；
* **请求失败也记「看过了」** → 缺口被时间戳藏起来，越藏越久；
* **刷新顺手重算 L1 指纹** → 每一行都被判成"变了"，正是 1.6 白名单规则要防的错；
* **批次导入把 `detail_fetched_at` 抹掉** → 队列退化成"每次从同一批开始"。

所以下面的断言基本是"**不许**"句式。
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from app.services.collector import api_collect as ac
from app.services.collector import archive as ar
from app.services.collector import offer_detail as od


# ---------------------------------------------------------------- 造数据

def _detail(offer_id: str = "111", **over) -> od.OfferDetail:
    base = dict(
        offer_id=offer_id, title="纸盒A", price_text="3.2元", price=3.2,
        category_levels=["包装", "食品包装", "烘焙包装"],
        sku={"规格型号": "1500ML;10套"},
        merchant=od.Merchant(
            name="简称甲", company="某某包装制品有限公司", city="温州",
            business_mode="生产加工", is_strength="是",
            factory_type="普通工厂", founded_year=2016,
        ),
        raw_sections={"商品ID": offer_id, "商家信息": "|属性名|属性值|"},
    )
    base.update(over)
    return od.OfferDetail(**base)


def _row(offer_id: str, **over) -> dict:
    """一条最简的落库行（够过 NOT NULL 的那些列）。"""
    row = {
        "industry": "paper-box", "offer_id": offer_id,
        "url": f"https://detail.1688.com/offer/{offer_id}.html",
        "title": f"标题{offer_id}", "image_url": "", "category_path": "包装",
        "category_leaf": "烘焙包装",
        "sales_30d_raw": "200+", "sales_30d_value": None, "sales_30d_bound": "at_least",
        "sales_total_raw": "", "sales_total_value": None, "sales_total_bound": "",
        "orders_total_raw": "", "orders_total_value": None,
        "downstream_offers_raw": "", "downstream_offers_value": None,
        "drop_shipping_30d_raw": "", "drop_shipping_30d_bound": "",
        "remark_count": None,
        "good_rate": 1.0, "repurchase_rate": 0.346, "collect_rate_24h": 0.01,
        "listed_at": "2026-03-13 16:35:10", "platform_updated_at": "2026-09-11 22:22:13",
        "source_keywords": json.dumps(["食品包装盒"], ensure_ascii=False),
        "hit_rounds_by_word": json.dumps({"食品包装盒": 1}, ensure_ascii=False),
        "word_count": 1,
        "price_list": "3.20", "price_list_value": 3.2,
        **ar.detail_columns(_detail(offer_id)),
        "raw_json": json.dumps(
            {"l1_stats": {"goodRates": 100.0, "categoryName": "烘焙包装"}, "l2_sections": {}},
            ensure_ascii=False,
        ),
    }
    row.update(over)
    return row


def _conn(tmp_path) -> sqlite3.Connection:
    return ar.open_archive(tmp_path / "a.sqlite3")


# ---------------------------------------------------------------- 排序

def test_platform_changed_goes_first():
    """★ 有"可能变了"的证据 → 排在"只是旧"的前面。

    ① 是**可能已经错了**（报告里显示旧值、看不出旧），② 只是"缺"（报告会写明没拿到）。
    本项目的判据一贯是"错"比"缺"更贵。
    """
    plan = ar.plan_detail_refresh([
        ar.RefreshCandidate("old", "2026-01-01T00:00:00", "2026-09-01T00:00:00"),
        ar.RefreshCandidate("moved", "2026-09-17T00:00:00", "2026-09-01T00:00:00",
                            "2026-09-10T00:00:00"),
    ], budget=1)
    assert plan.selected == ["moved"]
    assert plan.urgent_changed == 1


def test_an_earlier_timestamp_also_counts_as_changed():
    """★★ **不要求"更新"，只要"不一样"就算可疑。**

    实测依据：同一个商品相隔几秒搜索两次，`latestUpdateTime` 出现过
    从 `2026-08-24` 变成 `2026-07-10`（**倒退**）。既然这个字段本身会抖，
    就不能用">"—— 用">"会让"平台忽然给了一个更旧的值"这种抖动被忽略掉。
    """
    plan = ar.plan_detail_refresh([
        ar.RefreshCandidate("x", "2026-09-01T00:00:00", "2026-08-24 18:34:27",
                            "2026-07-10 13:32:29"),
    ], budget=1)
    assert plan.selected == ["x"]
    assert plan.urgent_changed == 1, "倒退也要算可疑 —— 抖动方向不可控"


def test_never_fetched_beats_merely_stale():
    """从没取过详情的，排在"取过但很旧"的前面（空的是明确的缺口）。"""
    plan = ar.plan_detail_refresh([
        ar.RefreshCandidate("stale", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        ar.RefreshCandidate("never", None, "2026-01-01T00:00:00"),
    ], budget=1)
    assert plan.selected == ["never"]
    assert plan.never_fetched == 1


def test_budget_caps_the_batch_and_the_rest_is_deferred():
    plan = ar.plan_detail_refresh(
        [ar.RefreshCandidate(f"o{i:02d}", "2026-08-01T00:00:00", "2026-08-01T00:00:00")
         for i in range(10)],
        budget=3,
    )
    assert len(plan.selected) == 3
    assert plan.deferred == 7
    assert plan.total == 10
    assert plan.stalest == 3


def test_selection_is_order_independent():
    """★★ **末位用 `offer_id` 兜底，结果必须确定。**

    少了这个兜底，"这次轮到谁"就取决于输入顺序之类的偶然因素 ——
    表现是两次刷新取到同一批、另一批**永远轮不到**，而每次都说"刷新了 N 条"。
    """
    cands = [ar.RefreshCandidate(f"o{i}", "2026-08-01T00:00:00", "2026-08-01T00:00:00")
             for i in range(6)]
    a = ar.plan_detail_refresh(cands, budget=3).selected
    b = ar.plan_detail_refresh(list(reversed(cands)), budget=3).selected
    c = ar.plan_detail_refresh(cands[3:] + cands[:3], budget=3).selected
    assert a == b == c == ["o0", "o1", "o2"]


def test_zero_budget_is_rejected_instead_of_returning_nothing():
    """给 0 条就明说"别发起" —— 静默返回空会让人以为"刷新跑了但没东西可刷"。"""
    with pytest.raises(ValueError, match="budget"):
        ar.plan_detail_refresh([ar.RefreshCandidate("a", None, None)], budget=0)


def test_missing_platform_time_is_reported_but_not_dropped():
    """没有平台时间的商品**插不了队，但不会被漏掉** —— 这条要报出来。"""
    plan = ar.plan_detail_refresh([
        ar.RefreshCandidate("a", "2026-08-01T00:00:00", None),
    ], budget=5)
    assert plan.selected == ["a"]
    assert any("没有平台更新时间" in n for n in plan.notes)


def test_empty_archive_says_so_instead_of_looking_like_a_no_op():
    plan = ar.plan_detail_refresh([], budget=5)
    assert plan.selected == []
    assert any("一条都没有" in n for n in plan.notes)


# ---------------------------------------------------------------- 映射单一来源

def test_batch_rows_and_refresh_use_the_same_l2_mapping():
    """★★ **L2 的列映射只能有一份。**

    写两份的后果是两边慢慢分叉 —— 而分叉的表现是
    "刷新出来的值和采集出来的值不一样"，**不报错**。
    """
    from app.services.collector import ai_shopkeeper as ask

    detail = _detail("111")
    card = ask.OfferCard(
        position=1, item_id="111", title="纸盒A", price="3.20", image="", url="",
        stats={"categoryListName": "包装 > 食品包装 > 烘焙包装"},
    )
    batch = ac.BatchResult(
        rows=[], words=["食品包装盒"],
        cross_word=[ac.CrossEntry(
            offer=ac.MergedOffer(offer_id="111", title="纸盒A", price="3.20", image="",
                                 stats=dict(card.stats)),
            hits_by_word={"食品包装盒": 1}, rounds_by_word={"食品包装盒": 2},
        )],
    )
    batch.details = {"111": detail}

    from_batch = ar.rows_from_batch(batch, industry="paper-box")[0]
    from_refresh = ar.detail_columns(detail)
    assert from_batch["price_list"] == "3.20", "先确认这一行确实是按批次映射出来的"
    for name in ar.DETAIL_COLUMNS:
        assert from_batch[name] == from_refresh[name], f"{name} 两处不一致"


# ---------------------------------------------------------------- 写回

def test_refresh_touches_only_l2_and_keeps_the_l1_evidence(tmp_path):
    """★★ **刷新不许动 L1 的列，也不许把 `l1_stats` 弄丢。**

    L1 的证据原文是"这条结论从哪来"的唯一凭据；
    一次详情刷新把它覆盖掉，报告里的每个数就再也回不到出处了。
    """
    conn = _conn(tmp_path)
    ar.upsert(conn, [_row("111")], batch_id="b1", seen_at="2026-09-17T10:00:00")
    before = conn.execute(
        "SELECT category_path, good_rate, content_hash, field_hashes FROM competitor_offer"
    ).fetchone()

    ar.apply_detail_refresh(conn, {"111": _detail("111", price_text="9.9元", price=9.9)},
                            industry="paper-box", at="2026-09-17T23:00:00")

    after = conn.execute(
        "SELECT category_path, good_rate, content_hash, field_hashes, raw_json,"
        " price_detail FROM competitor_offer"
    ).fetchone()
    assert after["category_path"] == before["category_path"], "L1 列不该被动"
    assert after["good_rate"] == before["good_rate"]
    assert after["content_hash"] == before["content_hash"], (
        "刷新没有重跑 L1，手上没有 L1 的新值 —— 重算指纹会把每行都判成「变了」"
    )
    assert after["field_hashes"] == before["field_hashes"]
    assert after["price_detail"] == "9.9元", "L2 该更新"
    evidence = json.loads(after["raw_json"])
    assert evidence["l1_stats"]["categoryName"] == "烘焙包装", "L1 证据必须保住"
    assert evidence["l2_sections"], "l2_sections 该被换成本次的"
    conn.close()


def test_first_detail_is_not_counted_as_a_change(tmp_path):
    """★★ 以前是空的、现在有了，**不叫"变了"** —— 没有可比的对象。

    两者混成一个数，读的人会以为"同行大改了一轮"。
    """
    conn = _conn(tmp_path)
    empty = ar.detail_columns(None)          # 全空 = 从没取过详情
    ar.upsert(conn, [_row("111", **empty)], batch_id="b1")

    stats = ar.apply_detail_refresh(conn, {"111": _detail("111")}, industry="paper-box")
    assert stats.first_detail == 1
    assert stats.changed_rows == 0
    assert stats.changed_field_counts == {}
    conn.close()


def test_a_real_change_is_named_field_by_field(tmp_path):
    conn = _conn(tmp_path)
    ar.upsert(conn, [_row("111")], batch_id="b1")
    conn.execute("UPDATE competitor_offer SET shop_company = '被人改过的公司名'")
    conn.commit()

    stats = ar.apply_detail_refresh(conn, {"111": _detail("111")}, industry="paper-box")
    assert stats.changed_rows == 1
    assert stats.changed_field_counts == {"shop_company": 1}
    assert stats.first_detail == 0
    conn.close()


def test_offers_we_did_not_get_are_left_untouched(tmp_path):
    """★ 请求了但**没拿到**详情的那几条，不许被当成"看过了"。

    标了时间戳等于把缺口藏到队尾 —— 越藏越久，而队列看起来一切正常。
    """
    conn = _conn(tmp_path)
    ar.upsert(conn, [_row("111"), _row("222")], batch_id="b1")

    stats = ar.apply_detail_refresh(conn, {"111": _detail("111")}, industry="paper-box")
    rows = {r["offer_id"]: r["detail_fetched_at"] for r in conn.execute(
        "SELECT offer_id, detail_fetched_at FROM competitor_offer")}
    assert stats.arrived == 1
    assert rows["111"] is not None
    assert rows["222"] is None, "没拿到的不能标「看过」—— 否则它永远排在队尾"
    conn.close()


def test_refresh_reports_offers_missing_from_the_archive(tmp_path):
    """拿回来的详情在档案里找不到 → 报出来（正常不该发生，说明有别的写入路径）。"""
    conn = _conn(tmp_path)
    ar.upsert(conn, [_row("111")], batch_id="b1")
    stats = ar.apply_detail_refresh(conn, {"999": _detail("999")}, industry="paper-box")
    assert stats.not_in_archive == 1
    conn.close()


def test_sku_json_with_a_different_key_order_is_not_a_change(tmp_path):
    """★ 只是键序不同**不算变了** —— 假变更会把"这次真变了几条"污染掉。"""
    conn = _conn(tmp_path)
    detail = _detail("111")
    ar.upsert(conn, [_row("111", sku_json=json.dumps({"规格型号": "1500ML;10套"},
                                                      ensure_ascii=False))], batch_id="b1")
    stats = ar.apply_detail_refresh(conn, {"111": detail}, industry="paper-box")
    assert stats.changed_rows == 0
    assert stats.unchanged_rows == 1
    conn.close()


# ---------------------------------------------------------------- 覆盖保护

def test_upsert_never_wipes_detail_fetched_at(tmp_path):
    """★★ **批次导入不许抹掉详情新鲜度。**

    抹掉的后果是刷新队列退化成"每次都从同一批开始" —— 而它看起来还在正常工作。
    """
    conn = _conn(tmp_path)
    ar.upsert(conn, [_row("111")], batch_id="b1")
    ar.mark_details_fetched(conn, ["111"], industry="paper-box", at="2026-09-17T23:00:00")

    # ① 正常改一行
    ar.upsert(conn, [_row("111", title="换了个标题")], batch_id="b2")
    got = conn.execute(
        "SELECT detail_fetched_at FROM competitor_offer WHERE offer_id='111'").fetchone()[0]
    assert got == "2026-09-17T23:00:00"

    # ② 有人手滑往行里塞了个 None —— 仍然不许覆盖
    ar.upsert(conn, [_row("111", title="又换", detail_fetched_at=None)], batch_id="b3")
    got = conn.execute(
        "SELECT detail_fetched_at FROM competitor_offer WHERE offer_id='111'").fetchone()[0]
    assert got == "2026-09-17T23:00:00", (
        "就算调用方显式传了 None 也不行 —— 覆盖类字段的规则要写在写入侧，"
        "不能指望每个调用方都记得别传"
    )
    conn.close()


def test_mark_details_fetched_counts_only_rows_that_exist(tmp_path):
    conn = _conn(tmp_path)
    ar.upsert(conn, [_row("111")], batch_id="b1")
    written = ar.mark_details_fetched(conn, ["111", "不存在"], industry="paper-box")
    assert written == 1
    conn.close()


# ---------------------------------------------------------------- 迁移

def test_ensure_columns_backfills_an_existing_archive(tmp_path):
    """★★ 老档案库缺新列时**要自动补** —— `ddl()` 对已存在的表什么都不做。

    不补的症状是某个查询突然报 `no such column`，看起来像"代码写错了"，
    其实是"库是老的"。
    """
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    # 造一个"没有 detail_fetched_at"的老表，并塞一行真数据
    old_fields = [f for f in ar.FIELDS if f.name != "detail_fetched_at"]
    columns = ", ".join(f"{f.name} {f.sql_type}" for f in old_fields)
    conn.execute(f"CREATE TABLE {ar.TABLE} ({columns}, PRIMARY KEY (industry, offer_id))")
    ar.upsert(conn, [_row("111")], batch_id="old")
    conn.commit()
    conn.close()

    conn = ar.open_archive(path)
    live = [r["name"] for r in conn.execute(f"PRAGMA table_info({ar.TABLE})")]
    assert "detail_fetched_at" in live
    assert set(live) == {f.name for f in ar.FIELDS}
    assert conn.execute("SELECT COUNT(*) FROM competitor_offer").fetchone()[0] == 1, "老数据不能丢"
    assert ar.ensure_columns(conn) == [], "再跑一次应该什么都不做（幂等）"
    conn.close()


def test_a_new_not_null_column_is_refused_rather_than_faked(tmp_path):
    """★ 新增非空列**不许用默认值糊过去** —— 那等于替历史数据编了个事实。"""
    conn = _conn(tmp_path)
    fake = ar.FieldSpec("brand_new", "TEXT NOT NULL", "新列", "本模块写入", "文本", False, "—")
    original, ar.FIELDS = ar.FIELDS, (*ar.FIELDS, fake)
    try:
        with pytest.raises(RuntimeError, match="brand_new"):
            ar.ensure_columns(conn)
    finally:
        ar.FIELDS = original
        conn.close()


def test_fresh_archive_columns_match_the_contract(tmp_path):
    """新库的列名**与顺序**都要与契约一致（迁移过的老库列序会不同，那是允许的）。"""
    conn = _conn(tmp_path)
    live = [r["name"] for r in conn.execute(f"PRAGMA table_info({ar.TABLE})")]
    assert live == [f.name for f in ar.FIELDS]
    conn.close()


# ---------------------------------------------------------------- 编排

def test_a_failed_fetch_is_retried_next_time_not_skipped(tmp_path):
    """★★ **没拿到详情的，下次还要排在最前面。**

    这条是"信号只决定顺序、不决定跳过"这个设计的兜底：
    如果失败也被记成"看过了"，那条数据就再也不会被补上。
    """
    conn = _conn(tmp_path)
    for oid in ("111", "222"):
        ar.upsert(conn, [_row(oid)], batch_id="b1")

    def failing_fetch(ids, **kw):
        return od.DetailResult(requested=list(ids))   # 一条都没拿到

    first = ac.refresh_archive_details(
        industry="paper-box", ak="fake", budget=2, conn=conn, fetch=failing_fetch)
    assert len(first.plan.selected) == 2
    assert first.stats.arrived == 0

    second = ac.refresh_archive_details(
        industry="paper-box", ak="fake", budget=2, conn=conn, fetch=failing_fetch)
    assert second.plan.selected == first.plan.selected, "上次没拿到的，这次还得排最前"
    conn.close()


def test_refresh_costs_the_same_on_a_big_archive(tmp_path):
    """★ 验收：**取多少条只由预算决定，与档案累计了多少条无关。**"""
    conn = _conn(tmp_path)
    small = [_row(f"s{i}") for i in range(10)]
    ar.upsert(conn, small, batch_id="b1")
    assert len(ar.plan_detail_refresh(
        ar.detail_candidates(conn, industry="paper-box"), budget=4).selected) == 4

    ar.upsert(conn, [_row(f"big{i}") for i in range(400)], batch_id="b2")
    plan = ar.plan_detail_refresh(
        ar.detail_candidates(conn, industry="paper-box"), budget=4)
    assert plan.total == 410
    assert len(plan.selected) == 4, "档案大了 40 倍，一次还是只取预算内的条数"
    assert plan.deferred == 406
    conn.close()
