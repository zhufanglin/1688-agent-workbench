"""竞品档案库的**只读**接口（1.7）。

## 为什么是只读，而且是"引擎层的只读"

档案库写入的唯一入口是**采集与导入**（`archive.upsert`）。
对外暴露的接口如果可写，意味着"HTTP 一来就能改档案" —— 而那是一份
**别人拿去做决策的数据**，改动必须能从采集链路上追回来。

所以这里连"我们小心不写"都不用：连接是用 `mode=ro` 打开的（见
`archive.open_archive_readonly`）。**"这个接口不会改数据"是外部可验证的事实**，
不是代码习惯。

## 它必须留在会话墙后面

这三条接口**故意不放进 `PUBLIC_API_PATHS`** —— 档案库是内部经营数据，
敞到公网就是把同行的价格与供应商画像公开出去。有一条测试锁着这件事。

## 三条接口

| 路径 | 用途 |
|---|---|
| `GET /api/collector/archive` | 列表：筛选 / 排序 / 分页 |
| `GET /api/collector/archive/stats` | 覆盖情况与分布（"多少条有这一栏"）|
| `GET /api/collector/archive/attributes` | 能标出的属性各多少条（回答"N 条里多少条标了「工艺」"）|
| `GET /api/collector/archive/{offer_id}` | 单条，**含原始证据 `raw_json`** |

⚠️ 路由顺序有讲究：`/stats` 与 `/attributes` **必须注册在 `/{offer_id}` 之前**，
否则它们会被当成 `offer_id="stats"` 吃掉 —— 而表现是"查统计返回 404 找不到商品"，
看起来像"这个商品不在档案里"，不像路由写错了。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.services.collector import api_collect as ac
from app.services.collector import archive
from app.services.collector import runs as runs_mod
from app.services import tenancy


router = APIRouter()


def _tenant_id(request: Request) -> str:
    """当前请求的租户。会话中间件保证 user_id 存在（未登录兜底 pilot）。

    查询失败回落默认租户：部分测试形态不跑 lifespan（users 表没建），
    此时回落到默认租户与改造前的全局行为一致；生产上 lifespan 必跑，不会走到这里。
    """
    try:
        with request.app.state.session_factory() as session:
            return tenancy.tenant_id_for(session, request.state.user_id)
    except Exception:  # noqa: BLE001 - 回落到默认租户 = 改造前的全局行为
        return tenancy.DEFAULT_TENANT_ID


def _archive_path(request: Request) -> Path:
    """档案库**按租户分文件**（W3-A 数据边界）：同行业两家客户互不可见。"""
    return tenancy.tenant_dir(request.app.state.settings, _tenant_id(request)) / archive.ARCHIVE_FILENAME


def _manager(request: Request) -> runs_mod.RunManager:
    """取运行管理器（挂在 `app.state` 上，一个进程一份）。

    **运行管理器必须挂在 app 上**，不能每次请求新建 ——
    每次新建就会得到一个新的单工作线程池，于是"同一时间只跑一个"这条闸门失效，
    而失效的表现是"配额偶尔翻倍"，没人会想到是这里。
    """
    # 运行管理器**按租户各一份**（台账/采集写档都在各自目录里），
    # 依旧挂在 app.state 上保住"同一租户同一时间只跑一个"的闸门。
    tenant = _tenant_id(request)
    managers = getattr(request.app.state, "collector_runs_by_tenant", None)
    if managers is None:
        managers = {}
        request.app.state.collector_runs_by_tenant = managers
    manager = managers.get(tenant)
    if manager is None:
        manager = runs_mod.RunManager(
            tenancy.tenant_dir(request.app.state.settings, tenant)
        )
        managers[tenant] = manager
    return manager


class StartRunRequest(BaseModel):
    industry: str = Field(default="paper-box", min_length=1)
    tier: int = Field(default=1, ge=1, le=3)
    rounds: int = Field(default=3, ge=1, le=10)


class RefreshDetailsRequest(BaseModel):
    industry: str = Field(default="paper-box", min_length=1)
    budget: int = Field(default=12, ge=1, le=50)


@router.post("/refresh")
def refresh_details(request: Request, payload: RefreshDetailsRequest):
    """按新鲜度刷新档案里最久没看的 N 条详情（1.10 增量）。

    ★ **同步接口，不是长任务** —— 默认 12 条 = 两块请求，实测 1~2 秒。
      发进台账那套（`runs`）反而让人多一个要去查的状态；
      秒级的事就当场回执。

    ★ 返回体里**必须带上"这次轮不到多少条"** —— 只说"刷新了 12 条"，
      读的人会以为整份档案都刷过了。那个数才是"还有多少是旧的"。
    """
    from app.services.collector.ai_shopkeeper import read_ak_from_env

    path = _archive_path(request)
    if not path.exists():
        raise HTTPException(status_code=404, detail={
            "code": "archive_not_found",
            "message": "还没有档案库 —— 先跑一次采集。",
            "details": {"hint": "在下面点「发起采集」"},
        })
    ak = read_ak_from_env()
    if not ak:
        raise HTTPException(status_code=409, detail={
            "code": "missing_ak",
            "message": "没有读到采集用的 AK，取不到详情。",
            "details": {"hint": "在 backend/.env 里配 ALI_1688_AK"},
        })

    receipt = ac.refresh_archive_details(
        industry=payload.industry, ak=ak, budget=payload.budget,
        archive_path=path,
    )
    plan, stats = receipt.plan, receipt.stats
    return {
        "industry": payload.industry,
        "budget": payload.budget,
        "selected": len(plan.selected),
        "deferred": plan.deferred,
        "archive_total": plan.total,
        "ever_fetched": plan.ever_fetched,
        "oldest_fetched_at": plan.oldest_fetched_at,
        "newest_fetched_at": plan.newest_fetched_at,
        "urgent_changed": plan.urgent_changed,
        "never_fetched": plan.never_fetched,
        "stalest": plan.stalest,
        "requested": stats.requested if stats else 0,
        "arrived": stats.arrived if stats else 0,
        "changed_rows": stats.changed_rows if stats else 0,
        "first_detail": stats.first_detail if stats else 0,
        "unchanged_rows": stats.unchanged_rows if stats else 0,
        "changed_fields": stats.changed_field_counts if stats else {},
        "notes": plan.notes,
        "caveat": "「平台说更新过」只是排序依据，不是「确认它变了」——"
                  "实测这个时间戳会抖。它不准的代价是多看几条，不会让哪条永远轮不到。",
    }


def _connect_or_404(request: Request):
    """打开只读连接。**文件不存在是正常状态**（还没采过），返回 404 + 怎么做。

    错误体用项目统一的信封（`errors.py` 会把 `detail` 里的 code / message /
    details 转成 `{"error": {...}}`）—— **扩展信息放进 `details`**，
    放在 `detail` 顶层会被信封丢掉。
    """
    conn = archive.open_archive_readonly(_archive_path(request))
    if conn is None:
        raise HTTPException(status_code=404, detail={
            "code": "archive_not_found",
            "message": "还没有档案库 —— 先跑一次采集并导入，档案库是采集的产物。",
            "details": {
                "hint": "python -m app.services.collector.archive "
                        "--from-batch <批次.json> --industry <行业包>",
            },
        })
    return conn


@router.post("/runs", status_code=202)
def start_run(request: Request, payload: StartRunRequest):
    """发起一次采集。**同一时间只允许一个**。

    已经在跑时返回 **409 + 那条运行的 id**（不是 500、也不是静默排队）——
    让人能直接跳去看"原来那条跑到哪了"，而不是再点一次
    （再点一次的后果是两份采集同时打同一个接口：配额翻倍、
    两个批次互相覆盖档案、`seen_batches` 虚增，而且都不报错）。
    """
    manager = _manager(request)
    try:
        return manager.start(
            industry=payload.industry, tier=payload.tier, rounds=payload.rounds,
        )
    except runs_mod.AlreadyRunning as busy:
        raise HTTPException(status_code=409, detail={
            "code": "already_running",
            "message": "已经有一次采集在跑 —— 先看它跑到哪了，别重复发起。",
            "details": {"run": busy.run},
        }) from busy


@router.get("/packs")
def list_packs(request: Request):
    """可选的行业包（发起采集时那个下拉框的来源）。

    ★ 放在服务端而不是写死在页面上：写死的话，页面上会出现 slug（`paper-box`）
    这种**给程序看的标识**，而且加了新行业包页面不会知道。
    这里返回人类可读的名字与各档词数，页面只负责渲染。
    """
    from app.services.collector import industry_pack as ip

    packs = sorted(ip.PACKS_DIR.glob("*.json"))
    items = []
    for path in packs:
        try:
            pack = ip.load_pack(path.stem)
        except ip.IndustryPackError as error:
            # 读不出来的包要**露出来**，不能悄悄跳过 ——
            # 悄悄跳过会让人以为"这个行业包不存在"。
            items.append({"slug": path.stem, "error": str(error)})
            continue
        tiers = {}
        for tier in (1, 2, 3):
            tiers[str(tier)] = len([w for w in pack.words_at(tier)])
        items.append({
            "slug": pack.slug,
            "display_name": pack.display_name,
            "version": pack.version,
            "account": pack.account,
            "words_by_tier": tiers,
            "total_words": len(pack.keywords.items),
        })
    return {"items": items}


@router.get("/runs")
def list_runs(request: Request, limit: int = 20):
    """运行列表（**按创建时间倒序**，服务端显式排序）。"""
    return {"items": _manager(request).ledger.list(limit=limit)}


@router.get("/runs/{run_id}")
def read_run(request: Request, run_id: str):
    """查一次运行的进度与结果。前端的进度条就轮询这条。"""
    run = _manager(request).ledger.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail={
            "code": "run_not_found",
            "message": f"没有这次运行：{run_id}",
            "details": {},
        })
    return run


@router.get("/stats")
def read_stats(request: Request, industry: str | None = None):
    """覆盖情况与分布。

    每个"多少条有这一栏"都跟着总数 —— 单给一个数字，读者不知道分母。
    平均值一律按"只有精确值参与"的口径给（见 `archive.archive_stats` 的说明）。
    """
    conn = _connect_or_404(request)
    try:
        return archive.archive_stats(conn, industry=industry)
    finally:
        conn.close()


@router.get("/attributes")
def read_attributes(request: Request, industry: str | None = None):
    """属性覆盖：**能标出的属性各有多少条标了它**。

    回答"30 条里有多少条标了「工艺」"这类问题。
    ⚠️ 平台属性参数表（工艺/纸张克重/风格）两层返回体里都没有，
    所以这里查不到是**正常的**，返回体里的 `available_note` 写明了原因。
    """
    conn = _connect_or_404(request)
    try:
        return archive.attribute_coverage(conn, industry=industry)
    finally:
        conn.close()


@router.get("")
def list_offers(
    request: Request,
    industry: str | None = None,
    q: str | None = None,
    category: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    order_by: str = archive.DEFAULT_ORDER_BY,
    order: str = "desc",
    page: int = 1,
    page_size: int = 25,
):
    """列表：筛选 / 排序 / 分页。排序字段是**白名单**，不接受任意列名。

    参数不合法一律 **400**（不是 500、也不是静默夹紧）——
    静默夹紧会让调用方以为"要的都拿到了"，而实际只给了一部分。
    """
    conn = _connect_or_404(request)
    try:
        return archive.query_offers(
            conn, industry=industry, q=q, category=category,
            min_price=min_price, max_price=max_price,
            order_by=order_by, order=order, page=page, page_size=page_size,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail={
            "code": "bad_query_params",
            "message": str(error),
            "details": {
                "available_order_by": sorted(archive.ORDER_FIELDS),
                "max_page_size": archive.MAX_PAGE_SIZE,
            },
        }) from error
    finally:
        conn.close()


# ⚠️ 这条必须放在最后：`/stats` 与 `/attributes` 放在它后面就会被吃掉。
@router.get("/{offer_id}")
def read_offer(request: Request, offer_id: str, industry: str | None = None):
    """单条档案，**含原始证据 `raw_json` 与逐字段指纹**。

    留证据是刻意的：报告里任何一句断言都要能顺着它回到原始返回体。
    """
    conn = _connect_or_404(request)
    try:
        payload = archive.fetch_offer(conn, offer_id=offer_id, industry=industry)
    finally:
        conn.close()
    if payload is None:
        raise HTTPException(status_code=404, detail={
            "code": "offer_not_in_archive",
            "message": f"档案里没有这个商品：{offer_id}",
            "details": {
                "hint": "它可能是没被采到过，或者属于另一个行业包（用 industry 参数指定）。",
            },
        })
    return payload
