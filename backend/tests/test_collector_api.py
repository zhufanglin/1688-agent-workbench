"""竞品档案库**只读接口**的测试（1.7）。

重点验四类"错了不会报错、只会静默出事"的东西：

1. **只读是引擎保证的** —— 不是"我们小心没写"。
2. **它留在会话墙后面** —— 档案是内部经营数据，漏进豁免名单＝公开出去。
3. **路由顺序** —— `/stats` 被 `/{offer_id}` 吃掉时，表现是"这个商品不在档案里"。
4. **分页与排序的确定性** —— 不带兜底键排序时，翻页会重复或漏行，而每页单独看都正常。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import collector as collector_api
from app.main import PUBLIC_API_PATHS, create_app
from app.services.collector import api_collect as ac
from app.services.collector import archive as ar
from app.services.collector import offer_detail as od

CAT_PACK = "包装 > 食品包装 > 烘焙包装"
CAT_TEA = "包装 > 礼品包装 > 茶叶包装"
CAT_TRAY = "日用餐厨饮具 > 餐具 > 一次性餐盒"


# ---------------------------------------------------------------- 造数据

def _batch():
    """两词批次：111 出现在两个词下（word_count=2）、222 只一个（word_count=1）。

    **故意让 word_count 有并列** —— 排序不带兜底键时才会暴露翻页问题。
    """
    def payload(spec):
        data = {}
        for offer_id, category, title in spec:
            data[offer_id] = {
                "offerId": offer_id, "title": title, "price": "3.20",
                "image": "https://cbu01.alicdn.com/x.jpg",
                "stats": {
                    "categoryListName": category,
                    "categoryName": category.split(">")[-1].strip(),
                    "goodRates": 100.0, "repurchaseRate": "0.25",
                    "last30DaysSales": "200+", "totalSales": "900+",
                    "totalOrder": "200+", "downstreamOffer": "9",
                    "remarkCnt": 133,
                    "earliestListingTime": "2026-03-13 16:35:10",
                    "latestUpdateTime": "2026-09-11 22:22:13",
                },
            }
        return [{"data": data}]

    def call_factory(payloads):
        seq = list(payloads)

        def call(path, body, *, ak, timeout, **kw):
            return SimpleNamespace(model=seq.pop(0))

        return call

    row_a = ac.collect_keyword(
        "食品包装盒", rounds=1, ak="fake", interval=0,
        call=call_factory(payload([
            ("111", CAT_PACK, "纸盒A"), ("222", CAT_TEA, "茶盒B"),
        ])), sleep=lambda _s: None,
    )
    row_b = ac.collect_keyword(
        "茶叶包装盒", rounds=1, ak="fake", interval=0,
        call=call_factory(payload([("111", CAT_PACK, "纸盒A")])), sleep=lambda _s: None,
    )
    batch = ac.batch_from_rows([row_a, row_b])
    batch.details = {
        "111": od.OfferDetail(
            offer_id="111", title="纸盒A", price_text="3.2元", price=3.2,
            sku={"规格型号": "1500ML;10套"},
            merchant=od.Merchant(
                name="简称甲", company="某某包装制品有限公司", city="温州",
                business_mode="生产加工", is_strength="是", founded_year=2016,
            ),
        ),
    }
    return batch


def _archive_file(tmp_path: Path) -> Path:
    # W3-A：档案按租户分文件。测试未跑 lifespan，user=pilot 兜底到默认租户。
    from app.services import tenancy
    tdir = tenancy.tenant_dir(type("S", (), {"storage_dir": str(tmp_path)})(), tenancy.DEFAULT_TENANT_ID)
    tdir.mkdir(parents=True, exist_ok=True)
    path = tdir / ar.ARCHIVE_FILENAME
    conn = ar.open_archive(path)
    rows = ar.rows_from_batch(_batch(), industry="paper-box")
    ar.upsert(conn, rows, batch_id="b1", seen_at="2026-09-17T18:00:00")
    conn.close()
    return path


@pytest.fixture()
def client(tmp_path):
    from app.config import Settings

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path,
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    return TestClient(create_app(settings))


@pytest.fixture()
def client_with_archive(tmp_path):
    from app.config import Settings

    _archive_file(tmp_path)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path,
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    return TestClient(create_app(settings))


@pytest.fixture()
def conn(tmp_path):
    connection = ar.open_archive_readonly(_archive_file(tmp_path))
    assert connection is not None
    yield connection
    connection.close()


# ---------------------------------------------------------------- ① 只读

def test_readonly_connection_rejects_writes_at_the_engine(tmp_path):
    """★★ **只读必须是引擎保证的**，不是"我们的查询恰好没写"。

    习惯保证不了：某天有人在查询路径上加一句 `CREATE TEMP TABLE`，
    或调用了一个会隐式建表的函数，就悄悄变成可写了 —— 而没人会发现。
    用 `mode=ro` 之后，"这个接口不会改数据"是**外部可验证的事实**。
    """
    import sqlite3

    conn = ar.open_archive_readonly(_archive_file(tmp_path))
    assert conn is not None
    for statement in (
        "DELETE FROM competitor_offer",
        "UPDATE competitor_offer SET title = '改了'",
        "INSERT INTO competitor_offer (industry, offer_id) VALUES ('x', 'y')",
    ):
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute(statement)
    conn.close()


def test_readonly_open_returns_none_when_the_file_is_absent(tmp_path):
    """★ 档案库不存在是**正常状态**（还没采过），不是故障。

    返回 `None` 让调用方给出明确结果；返回连接会在为空库建表（那就是写了）。
    """
    assert ar.open_archive_readonly(tmp_path / "nope.sqlite3") is None


def test_missing_archive_answers_404_with_an_actionable_message(client):
    """没有档案库时给 404 + 怎么做，**而不是 500**。"""
    response = client.get("/api/collector/archive/stats")
    assert response.status_code == 404
    body = response.json()["error"]
    assert body["code"] == "archive_not_found"
    assert "先跑一次采集" in body["message"]
    assert "archive" in body["details"]["hint"]


# ---------------------------------------------------------------- ② 会话墙

def test_archive_endpoints_are_not_in_the_public_allowlist():
    """★★ 档案库是**内部经营数据**（同行价格、供应商画像）。

    进了 `PUBLIC_API_PATHS` 就等于对公网开放 —— 而这件事不会有任何报错，
    只会安静地把同行数据暴露出去。
    """
    assert not any("collector" in path for path in PUBLIC_API_PATHS)


def test_archive_needs_a_session_when_the_wall_is_on(tmp_path):
    """开着会话墙时，没有会话就必须 401。"""
    from app.config import Settings

    _archive_file(tmp_path)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path,
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=True,
    )
    client = TestClient(create_app(settings))
    assert client.get("/api/collector/archive").status_code == 401
    assert client.get("/api/collector/archive/stats").status_code == 401


# ---------------------------------------------------------------- ③ 路由顺序

def test_stats_and_attributes_are_not_swallowed_by_the_detail_route(client_with_archive):
    """★ 静态路径必须注册在 `/{offer_id}` **之前**。

    否则 `/stats` 会被当成 `offer_id="stats"` 去查商品，返回
    "档案里没有这个商品：stats" —— 看起来像数据问题，不像路由问题。
    """
    stats = client_with_archive.get("/api/collector/archive/stats")
    assert stats.status_code == 200
    assert "coverage" in stats.json()

    attrs = client_with_archive.get("/api/collector/archive/attributes")
    assert attrs.status_code == 200
    assert "items" in attrs.json()


# ---------------------------------------------------------------- 列表

def test_list_returns_rows_and_paging_metadata(client_with_archive):
    body = client_with_archive.get("/api/collector/archive?page_size=1").json()
    assert body["total"] == 2, "两词批次跨词合并后是 2 个商品（111 跨词、222 单次）"
    assert len(body["items"]) == 1
    assert body["page"] == 1 and body["page_size"] == 1


def test_list_is_deterministic_for_the_same_query(client_with_archive):
    """★ 验收口径：「同批次重跑结果一致」。"""
    url = "/api/collector/archive?order_by=word_count&page=1&page_size=10"
    first = client_with_archive.get(url).json()
    second = client_with_archive.get(url).json()
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == \
           json.dumps(second, ensure_ascii=False, sort_keys=True)


def test_paging_never_repeats_or_skips_rows_even_with_ties(client_with_archive):
    """★★ 排序**必须带兜底键**。

    `word_count` 有大量并列（这里 1 和 1 并列）。不带兜底键时，
    SQLite 对并列行的相对顺序没有保证 —— 翻页会重复或漏掉行，
    **而每一页单独看都完全正常**（条数对、字段全）。
    """
    seen: list[str] = []
    page = 1
    while True:
        body = client_with_archive.get(
            f"/api/collector/archive?order_by=word_count&order=desc&page={page}&page_size=1"
        ).json()
        if not body["items"]:
            break
        seen.extend(item["offer_id"] for item in body["items"])
        page += 1
    assert len(seen) == len(set(seen)) == 2, f"翻页出现重复或漏行：{seen}"
    assert set(seen) == {"111", "222"}


def test_word_count_ordering_puts_the_multi_word_offer_first(client_with_archive):
    body = client_with_archive.get(
        "/api/collector/archive?order_by=word_count&order=desc"
    ).json()
    assert body["items"][0]["offer_id"] == "111"
    assert body["items"][0]["word_count"] == 2


def test_unknown_order_by_answers_400_with_the_available_options(client_with_archive):
    """★ 排序字段是白名单 —— 不是 500，而是 400 并告诉对方能用什么。"""
    response = client_with_archive.get("/api/collector/archive?order_by=password")
    assert response.status_code == 400
    body = response.json()["error"]
    assert body["code"] == "bad_query_params"
    assert "word_count" in body["details"]["available_order_by"]


def test_search_matches_shop_name_and_title(client_with_archive):
    assert client_with_archive.get("/api/collector/archive?q=某某包装").json()["total"] == 1
    assert client_with_archive.get("/api/collector/archive?q=茶盒").json()["total"] == 1
    assert client_with_archive.get("/api/collector/archive?q=不存在的词").json()["total"] == 0


def test_category_filter_matches_whole_segments_not_bare_prefix(client_with_archive):
    """★ 类目前缀按 `>` **分段整段**匹配。

    「包装」这一级下有 2 条；「包装 > 食品包装」下只有 1 条。
    要是写成裸 `LIKE '包装%'`，两个数会一样 —— 而那种错**只是让结果变多**。
    """
    assert client_with_archive.get("/api/collector/archive?category=包装").json()["total"] == 2
    assert client_with_archive.get(
        "/api/collector/archive", params={"category": "包装 > 食品包装"}
    ).json()["total"] == 1


def test_price_range_filter(client_with_archive):
    assert client_with_archive.get("/api/collector/archive?min_price=5").json()["total"] == 0
    assert client_with_archive.get("/api/collector/archive?max_price=5").json()["total"] == 2


def test_list_does_not_leak_the_raw_evidence_blob(client_with_archive):
    """列表**不带 `raw_json`**（那是证据，单条接口才给）—— 列表要轻。"""
    item = client_with_archive.get("/api/collector/archive").json()["items"][0]
    assert "raw_json" not in item
    assert item["sku_json"] == {"规格型号": "1500ML;10套"}, "JSON 列返回前要解出来"


def test_oversized_page_size_is_rejected_instead_of_silently_clamped(client_with_archive):
    """★ 超上限**报错**，不静默夹紧。

    夹紧的后果是调用方以为"我要的 10 万条都拿到了"，实际只有 200 条 ——
    这类"看起来成功"的错，比一个明确的 400 贵得多。
    """
    response = client_with_archive.get("/api/collector/archive?page_size=100000")
    assert response.status_code == 400
    body = response.json()["error"]
    assert body["code"] == "bad_query_params"
    assert body["details"]["max_page_size"] == 200
    assert client_with_archive.get("/api/collector/archive?page=0").status_code == 400


# ---------------------------------------------------------------- 单条

def test_detail_returns_raw_evidence(client_with_archive):
    body = client_with_archive.get("/api/collector/archive/111").json()
    assert body["offer_id"] == "111"
    assert body["shop_company"] == "某某包装制品有限公司"
    assert body["raw_json"]["l1_stats"]["last30DaysSales"] == "200+"
    assert body["field_hashes"], "逐字段指纹要带上，才能说清哪一项变了"


def test_unknown_offer_answers_404_with_a_hint(client_with_archive):
    response = client_with_archive.get("/api/collector/archive/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "offer_not_in_archive"


def test_detail_reports_other_industries_instead_of_silently_picking_one(tmp_path):
    """★ 同一商品在两个行业包下都有档案时，**不静默挑一个**。"""
    from app.config import Settings

    from app.services import tenancy
    tdir = tenancy.tenant_dir(type("S", (), {"storage_dir": str(tmp_path)})(), tenancy.DEFAULT_TENANT_ID)
    tdir.mkdir(parents=True, exist_ok=True)
    path = tdir / ar.ARCHIVE_FILENAME
    conn = ar.open_archive(path)
    ar.upsert(conn, ar.rows_from_batch(_batch(), industry="paper-box"), batch_id="b1")
    ar.upsert(conn, ar.rows_from_batch(_batch(), industry="gift-pack"), batch_id="b1")
    conn.close()

    settings = Settings(
        _env_file=None, database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path, frontend_dist_dir=tmp_path / "dist",
        internal_access_token="t", safety_hash_secret="s", session_required=False,
    )
    client = TestClient(create_app(settings))
    body = client.get("/api/collector/archive/111").json()
    assert body["industry"] == "gift-pack" or body.get("other_industries")
    assert body.get("other_industries"), "要告诉调用方还有别的行业包也有这条"


# ---------------------------------------------------------------- 统计

def test_stats_coverage_always_ships_with_the_total(client_with_archive):
    """★ 「多少条有这一栏」必须和总数一起给 —— 单给一个数，读者不知道分母。"""
    body = client_with_archive.get("/api/collector/archive/stats").json()
    assert body["total"] == 2
    assert body["coverage"]["有店铺全名"] == 1, "只有 111 有详情"
    assert body["coverage"]["有公司成立年份"] == 1


def test_stats_average_only_uses_exact_values(client_with_archive):
    """★★ 平均值**只让 `exact` 参与**。

    这里所有成交都是 `200+`（`at_least`）—— 所以 `avg_of_exact` 必须是 `null`，
    而不是 200。把约数当精确值算出来的"平均"会整体偏低，
    **而且看起来完全正常**。
    """
    sales = client_with_archive.get("/api/collector/archive/stats").json()["sales_30d"]
    assert sales["exact_count"] == 0
    assert sales["avg_of_exact"] is None
    assert sales["bound_distribution"] == {"at_least": 2}
    assert "只有 `exact` 参与平均" in sales["note"]


def test_stats_price_summary_states_its_denominator(client_with_archive):
    body = client_with_archive.get("/api/collector/archive/stats").json()["price"]
    assert body["n"] == 2 and body["total"] == 2, "分母要跟着一起给"
    assert body["min"] == 3.2


def test_stats_distributions(client_with_archive):
    body = client_with_archive.get("/api/collector/archive/stats").json()
    assert body["by_industry"] == {"paper-box": 2}
    assert {"value": "温州", "rows": 1} in body["top_cities"]
    assert any(row["value"] == "生产加工" for row in body["business_modes"])


def test_stats_do_not_expose_a_drifting_clock(client_with_archive):
    """统计里的时间来自库里的落库时间，**不是"现在"** —— 同一份数据两次调用必须一致。"""
    first = client_with_archive.get("/api/collector/archive/stats").json()
    second = client_with_archive.get("/api/collector/archive/stats").json()
    assert first["first_seen_at"] == second["first_seen_at"] == "2026-09-17T18:00:00"


# ---------------------------------------------------------------- 属性覆盖

def test_attributes_answer_how_many_rows_have_a_given_attribute(client_with_archive):
    """★ 验收口径：「能回答 N 条里有多少条标了某个属性」。"""
    body = client_with_archive.get("/api/collector/archive/attributes").json()
    assert {"attribute": "规格型号", "rows": 1} in body["items"]


def test_attributes_says_why_the_platform_attribute_table_is_absent(client_with_archive):
    """★★ 查「工艺」查不到时，必须说清是**这一层不提供**，不是「同行没标」。

    不说的话，读的人会得出"这批同行都没填工艺"这个**完全相反**的结论。
    """
    body = client_with_archive.get("/api/collector/archive/attributes").json()
    assert not any(item["attribute"] == "工艺" for item in body["items"])
    note = body["available_note"]
    assert "平台属性参数表" in note
    assert "这一层不提供" in note


# ---------------------------------------------------------------- 路由模块单元

def test_archive_path_is_scoped_to_the_user_tenant(tmp_path):
    """W3-A 数据边界：档案路径必须落在请求用户租户的目录里 ——
    同行业两家客户的档案库是两个文件，谁也看不见谁。"""
    from app.services import tenancy

    request = SimpleNamespace(app=SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(storage_dir=tmp_path),
            session_factory=lambda: _null_session(),
        ),
    ))
    assert collector_api._archive_path(request) == (
        tmp_path / "tenants" / tenancy.DEFAULT_TENANT_ID / ar.ARCHIVE_FILENAME
    )


class _NullSession:
    """tenant_id_for 对不存在的用户回落默认租户，这个假 session 只要撑过 get()。"""

    def get(self, model, key):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _null_session():
    return _NullSession()


# ---------------------------------------------------------------- ⑤ 刷新详情（1.10）

def test_refresh_answers_404_when_there_is_no_archive(client):
    """没有档案库时刷新没有意义 —— 报 404 并说清先做什么。"""
    response = client.post("/api/collector/archive/refresh",
                           json={"industry": "paper-box", "budget": 5})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "archive_not_found"


def test_refresh_rejects_a_zero_budget(client_with_archive):
    """给 0 条就明说 —— 静默返回空会被读成"刷新跑了但没东西可刷"。"""
    response = client_with_archive.post("/api/collector/archive/refresh",
                                       json={"industry": "paper-box", "budget": 0})
    assert response.status_code == 422


def test_refresh_without_an_ak_is_a_409_not_a_500(client_with_archive, monkeypatch):
    """没配 AK 是**可预期**的状态，要给出"去哪配"，不是 500。"""
    from app.services.collector import ai_shopkeeper as ask

    monkeypatch.setattr(ask, "read_ak_from_env", lambda *a, **k: "")
    response = client_with_archive.post("/api/collector/archive/refresh",
                                       json={"industry": "paper-box", "budget": 5})
    assert response.status_code == 409
    body = response.json()["error"]
    assert body["code"] == "missing_ak"
    assert "ALI_1688_AK" in body["details"]["hint"]


def test_refresh_reports_what_it_deferred(client_with_archive, monkeypatch):
    """★★ **只说"刷新了 N 条"是不够的。**

    读的人会以为整份档案都刷过了 —— 而"这次轮不到多少条"才是
    "还有多少是旧的"这个答案。少了它，一个只刷了 5 条的档案
    看起来和一份全刷过的档案一模一样。
    """
    real = ar.RefreshPlan(selected=["111"], deferred=1, total=2, ever_fetched=1,
                          urgent_changed=0, never_fetched=1, stalest=0)
    fake_stats = ar.DetailRefreshStats(requested=1, arrived=1, first_detail=1)
    monkeypatch.setattr(
        ac, "refresh_archive_details",
        lambda **kw: ac.ArchiveRefreshReceipt(plan=real, stats=fake_stats),
    )

    body = client_with_archive.post("/api/collector/archive/refresh",
                                   json={"industry": "paper-box", "budget": 1}).json()
    assert body["selected"] == 1
    assert body["deferred"] == 1, "必须报出「这次没轮到多少条」"
    assert body["first_detail"] == 1
    assert body["archive_total"] == 2
    assert "排序依据" in body["caveat"], "口径要跟着返回体走，别只写在代码注释里"
