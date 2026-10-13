"""详情页补录（1.12）的测试。**全部用假驱动** —— 测试不起浏览器、不碰真页面。"""
from __future__ import annotations

import json

import pytest

from app.services.collector import archive as ar
from app.services.collector import detail_page as dp


def _payload(offer_id: str, **over) -> dict:
    """一份"真页面返回体"的最小样本（形状照 2026-09-18 实测抄）。"""
    base = {
        "href": f"https://detail.1688.com/offer/{offer_id}.html",
        "title": "一次性餐盒",
        "readyState": "complete",
        "hasContext": True,
        "isCaptcha": False,
        "textLen": 3900,
        "facts": {
            "order": {"beginNum": 1, "canBookedAmount": 95571, "saledCount": 934,
                      "skuPriceType": "skuPrice",
                      "skuRangePrices": [{"price": "3.20", "beginAmount": "1"}],
                      "mixNum": 1, "mixAmount": 500, "mixBegin": 0, "supportMix": True},
            "shipping": {"deliveryLimitText": "承诺48小时发货", "limitTimeDay": None,
                         "location": "江西省南昌市", "startAmount": 1, "unit": "个",
                         "unitWeight": 0},
            "gallery": {"mainImageCount": 5, "offerImgCount": 19, "hasVideo": True},
            "detail": {"detailUrl": "https://itemcdn.tmall.com/1688offer/icoss1",
                       "leafCategoryId": "122152002", "imageCount": 16},
            "titleBlock": {"title": "一次性餐盒", "saleNum": "900+", "saleCountDate": "一年内",
                           "companyName": "温州市盒记食品有限公司"},
        },
    }
    base.update(over)
    return base


# ---------------------------------------------------------------- 分类

def test_classify_three_kinds_only():
    """只有 `ok` / `captcha` / `other` 三种 —— 加了第四种没人知道怎么处理。"""
    assert dp.classify({"hasContext": True}) == "ok"
    assert dp.classify({"hasContext": False, "isCaptcha": True}) == "captcha"
    assert dp.classify({"hasContext": False, "isCaptcha": False}) == "other"


def test_captcha_wins_over_nothing_else():
    """★ 验证码优先判 —— 它决定「要不要请人」，判错方向就全错了。"""
    assert dp.classify({"hasContext": False, "isCaptcha": True, "textLen": 77}) == "captcha"


# ---------------------------------------------------------------- 取字段

def test_facts_come_out_with_types_and_blanks_kept_blank():
    facts = dp.facts_from_payload(_payload("111"))
    assert facts.begin_num == 1
    assert facts.can_booked_amount == 95571
    assert facts.support_mix is True
    assert facts.sku_range_prices == [{"price": "3.20", "beginAmount": "1"}]
    assert facts.delivery_limit_text == "承诺48小时发货"
    assert facts.delivery_location == "江西省南昌市"
    assert facts.main_image_count == 5
    assert facts.detail_image_count == 16
    assert facts.page_company == "温州市盒记食品有限公司"


def test_missing_fields_stay_none_not_zero():
    """★★ **没拿到就是 `None`，不是 0。**

    用 0 顶的话，下游会把「没拿到」算成「就是 0」—— 而 `起订量=0` 是个**看起来正常**的假值。
    """
    payload = _payload("111")
    payload["facts"]["order"] = None
    payload["facts"]["shipping"] = {"deliveryLimitText": ""}
    payload["facts"]["detail"] = {}
    facts = dp.facts_from_payload(payload)
    assert facts.begin_num is None
    assert facts.mix_amount is None
    assert facts.delivery_limit_text == "", "空串是空串，别填「未知」"
    assert facts.detail_image_count is None, "详情图没数到就是 None"
    assert facts.unit_weight is None


def test_string_numbers_are_parsed_but_garbage_is_not_guessed():
    payload = _payload("111")
    payload["facts"]["order"]["beginNum"] = "10"
    payload["facts"]["order"]["canBookedAmount"] = "很多"
    facts = dp.facts_from_payload(payload)
    assert facts.begin_num == 10
    assert facts.can_booked_amount is None, "解析不出来就 None —— 不猜"


def test_no_facts_block_returns_none():
    """页面有 context 但没 facts 时**给 `None`**，别造一个空对象出来冒充数据。"""
    assert dp.facts_from_payload({"hasContext": True}) is None
    assert dp.facts_from_payload({"hasContext": True, "facts": "oops"}) is None


# ---------------------------------------------------------------- 读取编排

def test_captcha_stops_immediately_and_never_retries():
    """★★ **撞到验证码立刻停，不重试。** 铁律：滑块永不自动化。

    继续打只会让情况更糟，还会掩盖「需要人」这个事实。
    """
    calls: list[str] = []

    def driver(offer_id: str) -> dict:
        calls.append(offer_id)
        if offer_id == "333":
            return {"hasContext": False, "isCaptcha": True, "href": ".../punish"}
        return _payload(offer_id)

    result = dp.capture_offers(["111", "222", "333", "444", "555"], driver=driver, sleep=lambda _s: None)
    assert list(result.captured) == ["111", "222"]
    assert result.blocked_offer_id == "333"
    assert result.blocked_reason == "captcha"
    assert result.needs_human is True
    assert calls == ["111", "222", "333"], "★ 验证码之后**一次都不许再打**"
    assert any("NEEDS_HUMAN" in n for n in result.notes)


def test_other_kind_also_stops_but_is_not_needs_human():
    """既没数据也不是验证码 → 也要停（页面结构可能变了），但**不叫「要人过门」**。"""
    def driver(offer_id: str) -> dict:
        return {"hasContext": False, "isCaptcha": False, "href": "https://www.1688.com/"}

    result = dp.capture_offers(["111"], driver=driver, sleep=lambda _s: None)
    assert result.blocked_reason == "other"
    assert result.needs_human is False, "打回页不是「请人过门」，别混"


def test_page_with_context_but_no_facts_is_not_counted_as_ok():
    """★★ **页面结构变了，不能被算成「读到了」。**

    算成 ok 的话，那一行会被写成一堆空值 —— 而空值看起来就是「这家没设」。
    """
    def driver(offer_id: str) -> dict:
        return {"hasContext": True, "facts": None, "href": ".../offer/x.html"}

    result = dp.capture_offers(["111"], driver=driver, sleep=lambda _s: None)
    assert result.captured == {}
    assert result.blocked_reason == "other"
    assert "页面结构可能变了" in result.captures[0].note


def test_gap_is_slept_between_items_but_not_after_the_last():
    slept: list[float] = []

    def driver(offer_id: str) -> dict:
        return _payload(offer_id)

    dp.capture_offers(["1", "2", "3"], driver=driver, gap=2.5, sleep=slept.append)
    assert slept == [2.5, 2.5], "最后一件之后不该再白等"


# ---------------------------------------------------------------- 与档案对接

@pytest.fixture()
def conn(tmp_path):
    connection = ar.open_archive(tmp_path / "a.sqlite3")
    ar.upsert(connection, [
        {"industry": "paper-box", "offer_id": "111", "title": "旧标题",
         "price_list": "3.20", "price_list_value": 3.2},
        {"industry": "paper-box", "offer_id": "222", "title": "另一件"},
    ], batch_id="b1")
    yield connection
    connection.close()


def test_refresh_writes_page_columns_and_keeps_l1_untouched(conn):
    """★★ 页面路写回：`page_*` 有值，**L1 的列与 `content_hash` 一律不动**。"""
    before = dict(conn.execute(
        "SELECT * FROM competitor_offer WHERE offer_id='111'").fetchone())
    receipt = dp.refresh_from_pages(
        industry="paper-box", db_path=":memory:", budget=5, conn=conn,
        driver=lambda oid: _payload(oid), sleep=lambda _s: None,
    )
    after = dict(conn.execute(
        "SELECT * FROM competitor_offer WHERE offer_id='111'").fetchone())

    assert after["page_begin_num"] == 1
    assert after["page_delivery_text"] == "承诺48小时发货"
    assert after["page_main_img_count"] == 5
    assert after["page_detail_img_count"] == 16
    assert after["page_support_mix"] == 1
    assert after["page_sku_range_json"].startswith("[")

    assert after["title"] == before["title"], "标题由 L1/接口那条路管，页面路不许覆盖"
    assert after["content_hash"] == before["content_hash"], "★ 刷新不许重算 content_hash"
    assert after["price_list"] == before["price_list"]
    assert after["first_seen_at"] == before["first_seen_at"]
    assert receipt.stats.first_detail == 2, "以前没有详情、现在有了 —— 叫 first_detail，不叫变了"
    assert receipt.stats.changed_rows == 0


def test_refresh_reports_needs_human_and_still_writes_what_it_got(conn):
    """★ 撞到滑块：**已读到的照样写回**，同时明确报「要人过门」。

    队列挑哪两条、什么顺序，由 `detail_candidates` 决定 —— 所以这里**不写死是哪个商品号**，
    改成「第一次成功、之后验证码」，测的是行为而不是某次的排序。
    """
    seen: list[str] = []

    def driver(offer_id: str) -> dict:
        seen.append(offer_id)
        if len(seen) >= 2:
            return {"hasContext": False, "isCaptcha": True}
        return _payload(offer_id)

    receipt = dp.refresh_from_pages(
        industry="paper-box", db_path=":memory:", budget=5, conn=conn,
        driver=driver, sleep=lambda _s: None,
    )
    assert receipt.needs_human is True
    assert len(receipt.capture.captured) == 1
    assert len(seen) == 2, "验证码之后再打一次都不行"
    first = seen[0]
    assert conn.execute(
        "SELECT page_begin_num FROM competitor_offer WHERE offer_id=?", [first]
    ).fetchone()[0] == 1
    assert conn.execute(
        "SELECT detail_fetched_at FROM competitor_offer WHERE offer_id=?", [seen[1]]
    ).fetchone()[0] is None, "没读到的那条不许记「看过了」"


def test_driver_is_required_so_a_missing_browser_fails_loudly(conn):
    """没有驱动就**报错**，别静默返回「0 条」—— 那会被读成「档案里没有可刷的」。"""
    with pytest.raises(RuntimeError, match="driver"):
        dp.refresh_from_pages(industry="paper-box", db_path=":memory:", budget=5, conn=conn)


def test_empty_selection_does_not_need_a_driver(conn):
    """一条候选都没有时不该报错（那不是故障，是「没什么可刷的」）。

    ★ 注意**不能**用「把 `detail_fetched_at` 设成将来」来构造空候选 ——
    队列是「最久没看的优先」但**从不"跳过"**（1.10 的核心设计：
    平台信号只决定顺序、不决定会不会看到），所以那些行照样会被挑中。
    要构造空候选，只能用**没有行的行业**。
    """
    receipt = dp.refresh_from_pages(
        industry="no-such-industry", db_path=":memory:", budget=5, conn=conn,
        driver=None,
    )
    assert receipt.capture.requested == []
    assert receipt.stats.requested == 0


# ---------------------------------------------------------------- 与官方接口那条路共存

def test_page_path_does_not_touch_merchant_or_price_columns():
    """两条路**各取所长、不互相覆盖**：页面路只带 `page`，标题/价格/店铺仍归接口那条路。"""
    facts = dp.facts_from_payload(_payload("111"))
    detail = dp.to_detail("111", facts)
    columns = ar.detail_columns(detail)
    assert columns["page_begin_num"] == 1
    assert columns["price_detail"] == "", "页面路不写 L2 的价格列"
    assert columns["shop_company"] == "", "店铺名归接口那条路，页面路不抢"
    assert columns["price_detail_value"] is None


def test_api_path_leaves_page_columns_empty():
    """官方接口那条路（`page=None`）→ `page_*` 全是空，**且不是 0**。"""
    from app.services.collector.offer_detail import Merchant, OfferDetail
    columns = ar.detail_columns(OfferDetail(offer_id="1", merchant=Merchant(company="X")))
    assert columns["page_begin_num"] is None
    assert columns["page_support_mix"] is None, "★ 没走页面路时不许给 0"
    assert columns["page_delivery_text"] == ""
    assert columns["shop_company"] == "X"


# ---------------------------------------------------------------- CLI

def test_cli_dry_run_lists_without_touching_the_browser(tmp_path, capsys, monkeypatch):
    db = tmp_path / "a.sqlite3"
    connection = ar.open_archive(db)
    ar.upsert(connection, [{"industry": "paper-box", "offer_id": "111", "title": "x"}],
              batch_id="b1")
    connection.close()

    code = dp.main(["detail_page", "--industry", "paper-box", "--budget", "5",
                    "--dry-run", "--db", str(db)])
    out = capsys.readouterr().out
    assert code == 0
    assert "将要做的事" in out
    assert "这次挑   : 1 条" in out
    assert "不重算" in out, "要把「不动 L1」写在清单里，别只在代码注释里"


def test_cli_dry_run_on_a_missing_archive_says_what_to_do_first(tmp_path, capsys):
    code = dp.main(["detail_page", "--industry", "paper-box", "--dry-run",
                    "--db", str(tmp_path / "nope.sqlite3")])
    assert code == 2
    assert "先跑一次采集" in capsys.readouterr().out


def test_default_db_is_exactly_the_same_file_the_collector_uses():
    """★★ 两条路必须写**同一个文件**。

    ★ 这条测的是**绝对路径相等**，不是"文件名一样" —— 相对路径也会让文件名一样，
    但换个工作目录跑就会再建一个库，而症状只是"某些字段一半有一半没有"。
    """
    from app.services.collector import api_collect

    assert dp._default_db() == api_collect.DEFAULT_OUT_DIR / ar.ARCHIVE_FILENAME
    assert dp._default_db().is_absolute()


# ---------------------------------------------------------------- 两条护栏（都是实测栽出来的）

def test_page_path_never_clobbers_the_other_paths_columns(conn):
    """★★ 页面路**不许清空**接口那条路填好的列 —— 连证据原文也不许。

    2026-09-18 实测栽过：`detail_columns()` 给的是**完整**结果（其中 L2 那些列是空的），
    拿它去 UPDATE，就把 `shop_company` / `price_detail` / `raw_json.l2_sections`
    **清成了空** —— 实测 8 行。而「清空」看起来就像「这家没有店铺名」，**不报错**。
    """
    from app.services.collector.offer_detail import Merchant, OfferDetail

    ar.apply_detail_refresh(conn, {"111": OfferDetail(
        offer_id="111", price_text="4.4元", price=4.4,
        merchant=Merchant(name="温州忆北食品", company="温州市盒记食品有限公司",
                          city="温州", business_mode="生产加工", is_strength="是",
                          founded_year=2016),
        raw_sections={"商品价格": "4.4元", "商家信息": "|公司名称|温州市盒记食品有限公司|"},
    )}, industry="paper-box")
    before = dict(conn.execute(
        "SELECT * FROM competitor_offer WHERE offer_id='111'").fetchone())
    assert before["shop_company"] == "温州市盒记食品有限公司"

    dp.refresh_from_pages(industry="paper-box", db_path=":memory:", budget=5, conn=conn,
                          driver=lambda oid: _payload(oid), sleep=lambda _s: None)
    after = dict(conn.execute(
        "SELECT * FROM competitor_offer WHERE offer_id='111'").fetchone())

    assert after["page_begin_num"] == 1, "页面路该写的要写进去"
    for name in ("price_detail", "price_detail_value", "shop_name", "shop_company",
                 "shop_city", "business_mode", "is_strength", "founded_year", "sku_json"):
        assert after[name] == before[name], f"★ 页面路把 {name} 清掉了"

    old_evidence = json.loads(before["raw_json"])
    new_evidence = json.loads(after["raw_json"])
    assert new_evidence["l2_sections"] == old_evidence["l2_sections"], \
        "★ 证据原文（l2_sections）不许被空的覆盖"
    # 这张夹具是合成行、本来就没有 l1_stats；护栏的本意是「**原来有的，别丢**」
    if "l1_stats" in old_evidence:
        assert new_evidence["l1_stats"] == old_evidence["l1_stats"], "l1_stats 也要原样还在"
    assert set(old_evidence) <= set(new_evidence), \
        "★ 证据里原有的键一个都不许少（丢证据是静默的）"


def test_owned_columns_depend_on_which_path_fetched():
    """哪条路取的就只能写哪几列 —— 这是上面那条护栏的**依据**。"""
    from app.services.collector.offer_detail import OfferDetail

    api = ar.detail_owned_columns(OfferDetail(offer_id="1"))
    page = ar.detail_owned_columns(OfferDetail(offer_id="2", source="page"))
    assert "shop_company" in api and "page_begin_num" in api
    assert "shop_company" not in page, "页面路没取店铺名，就不许更新它"
    assert "page_begin_num" in page


def test_detail_image_count_is_unknown_not_zero_before_it_loads():
    """★★ 详情描述还没加载时，`详情图数` 必须是 `None`（**不知道**），不是 0。

    `window.offer_details.content` 是另一个 CDN 资源，比 `window.context` 晚到。
    读太早会数到 0 —— 而 `0` 会被读成「这家真的没有详情图」。
    实测 8 件里 5 件是 0，而更早的抽查是 16/10/12 → **那 5 个 0 是假零**。
    """
    not_loaded = _payload("111")
    not_loaded["facts"]["detail"] = {"detailUrl": "", "leafCategoryId": "",
                                     "imageCount": None, "detailLoaded": False}
    assert dp.facts_from_payload(not_loaded).detail_image_count is None

    loaded_empty = _payload("222")
    loaded_empty["facts"]["detail"] = {"detailUrl": "x", "leafCategoryId": "",
                                       "imageCount": 0, "detailLoaded": True}
    assert dp.facts_from_payload(loaded_empty).detail_image_count == 0, \
        "真加载了、里面确实没有图 → 这时候 0 才是真的"


def test_unknown_page_values_become_null_not_zero():
    """不知道就是 NULL —— 落库这一层也不许把 `None` 变成 0。"""
    from app.services.collector.offer_detail import PageFacts

    columns = ar.page_columns(PageFacts(detail_image_count=None, main_image_count=None,
                                        support_mix=None, begin_num=None))
    assert columns["page_detail_img_count"] is None
    assert columns["page_main_img_count"] is None
    assert columns["page_support_mix"] is None
    assert columns["page_begin_num"] is None
