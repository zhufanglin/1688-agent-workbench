from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from app.api.health import router as health_router
from app.api.conversations import router as conversations_router
from app.api.confirmations import router as confirmations_router
from app.api.files import router as files_router
from app.api.images import router as images_router
from app.api.models import router as models_router
from app.api.tasks import router as tasks_router
from app.api.usage import router as usage_router
from app.api.session import router as session_router
from app.api.onboarding import api_router as onboarding_api_router
from app.api.onboarding import page_router as onboarding_page_router
from app.api.audit import router as audit_router
from app.api.agent import router as agent_router
from app.api.templates import router as templates_router
from app.api.image_text import router as image_text_router
from app.api.listing_offline import router as listing_offline_router
from app.api.listing_assist import router as listing_assist_router
from app.api.listing_browser import router as listing_browser_router
from app.api.collector import router as collector_router
from app.api.browser import router as browser_router
from app.api import ecommerce_jobs
from app.config import Settings
from app.database import create_engine_and_session
from app.domain.models import Base, User
from app.errors import register_error_handlers
from app.frontend_hosting import register_frontend_routes
from app.repositories.usage import UsageRepository
from app.services.model_gateway import ModelGateway
from app.services.usage_recorder import UsageRecorder
from app.services.recovery import recover_interrupted_work
from app.services import model_mode_migration
from app.services import tenancy
from app.services.session_service import COOKIE_NAME, read_session_cookie
from app.services.budget_guard import BudgetGuard
from app.services.listing_offline.http_bridge import ListingOfflineHttpStore
from app.services.listing_browser.service import ListingBrowserService
from app.services.listing_browser.paths import task_snapshot_provider


PUBLIC_API_PATHS = frozenset({
    "/api/health",
    "/api/session",
    "/api/session/browser-login",
    # ⚠️ **客户第一次打开引导页时还没登录** —— 若这几个要登录才能看，
    # 客户就卡在「要先登录才能登录」的死循环里，而且是**第一屏**就卡住。
    # （和 `/studio/api/` 必须**并入**保护范围是同一个机制、相反的方向：
    #   那个是"挂载不会自动继承检查"，这个是"豁免要显式列出来"。）
    "/api/onboarding/first-run/stream",
    "/api/onboarding/qr",
})
"""免会话检查的接口，**精确列出**。

**为什么不用前缀豁免**：漏掉一个的后果是 401 —— 第一屏就卡住，很容易发现；
而前缀豁免一旦将来有人往那个前缀下塞个危险接口，就是**静默敞开**，不容易发现。
两害相权，选"容易发现的那种错"。

**新增这类接口时记得一起加进来**，并且想清楚"它凭什么可以免检"。
"""

def _draft_binder(store, session_factory):
    """新建草稿成功后，把平台分配的草稿号记回资料任务。

    在**执行线程**里被调用，所以每次自己开一个会话与一条 sqlite 连接 ——
    不能复用请求里的会话。回填失败由执行器那边兜住（只记回执、不推翻成功）。
    """

    def bind(owner_id: str, task_id: str, draft_id: str):
        with session_factory() as session:
            return store.bind_draft(session, owner_id, task_id, draft_id)

    return bind


def create_app(
    settings: Settings | None = None,
    model_gateway_factory: Callable | None = None,
    image_client=None,
) -> FastAPI:
    resolved_settings = settings or Settings()
    engine, session_factory = create_engine_and_session(resolved_settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        Base.metadata.create_all(engine)
        # W3-A 租户迁移的**列迁移必须在一切 ORM 查询 users 之前** ——
        # 模型加了 tenant_id 后，第一句 session.get(User) 就会带上这列，
        # 列没补查询直接炸（实测：服务 crash-loop，ecom 502 过一次）。
        tenancy.ensure_tenant_column(engine)
        tenancy.ensure_default_tenant(engine)
        # 豆包三档枚举值已删除，老会话行里残留的旧值必须在任何 ORM 查询之前归一，
        # 否则加载会话时 Enum 校验不通过直接 LookupError（同 W3-A 租户列的坑）。
        model_mode_migration.migrate_legacy_model_modes(engine)
        with session_factory() as session:
            tenancy.backfill_users(session)
            if session.get(User, "pilot") is None:
                session.add(User(
                    id="pilot", display_name="试用用户",
                    tenant_id=tenancy.DEFAULT_TENANT_ID,
                ))
                session.flush()
            tenancy.migrate_legacy_files(resolved_settings)
            recover_interrupted_work(resolved_settings, session)
            session.commit()
        ecommerce_jobs.initialize(app)
        try:
            yield
        finally:
            ecommerce_jobs.shutdown(app)

    app = FastAPI(title="1688 Agent Pilot", lifespan=lifespan)
    app.state.settings = resolved_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.listing_offline_store = ListingOfflineHttpStore(resolved_settings)
    # The browser worker reuses the offline material snapshots; it stays offline
    # unless LISTING_BROWSER_CDP_PORT points at a local Chrome debugging port.
    app.state.listing_browser_service = ListingBrowserService(
        resolved_settings,
        snapshot_provider=task_snapshot_provider(app.state.listing_offline_store),
        # 新建草稿的草稿号是平台保存那一刻才给的；由这里把"记回资料任务"接上，
        # 执行器自己不 import 离线模块。用户就不必再去 1688 后台翻那条新草稿。
        draft_binder=_draft_binder(app.state.listing_offline_store, session_factory),
    )
    # 离线模块要报告"这个任务被真实浏览器写过没有"，但它不 import 执行器；
    # 由这里把执行器的只读查询注入进去。晚绑定，避免构造顺序耦合。
    app.state.listing_offline_store.browser_runs = (
        lambda owner_id, task_id: app.state.listing_browser_service.task_browser_state(
            owner_id, task_id
        )
    )
    # A separate durable SQLite ledger avoids rollback of paid reservations with
    # task transactions. Injected test clients are not real provider calls.
    budget_guard = BudgetGuard(resolved_settings.storage_dir / 'a5-budget.sqlite3', resolved_settings.trial_request_ceiling_cny, enforce_limits=resolved_settings.trial_limits_enabled)
    app.state.image_budget_guard = budget_guard if image_client is None else None

    @app.middleware("http")
    async def require_internal_session(request: Request, call_next):
        path = request.url.path
        public_api_paths = PUBLIC_API_PATHS
        # `/studio/api/...` 是**挂载进来的创作台**的接口（挂载不会自动继承会话检查：
        # 中间件只看路径前缀，而它带 `/studio` 前缀）。不并进来，它就变成
        # "登录墙后面开了一扇没有锁的门" —— 而那个应用会真的花钱调模型。
        protected = ((path.startswith("/api/") or path.startswith("/studio/api/"))
                     and path not in public_api_paths)
        if protected and resolved_settings.session_required:
            user_id = read_session_cookie(resolved_settings, request.cookies.get(COOKIE_NAME))
            if user_id is None:
                return JSONResponse(status_code=401, content={"error": {"code": "session_required", "message": "请先登录", "retryable": False, "details": {}}})
            request.state.user_id = user_id
        elif path.startswith("/api/") or path.startswith("/studio/api/"):
            request.state.user_id = "pilot"
        return await call_next(request)

    if model_gateway_factory is None:
        def default_model_gateway_factory(session):
            if resolved_settings.ark_api_key is None:
                raise HTTPException(status_code=503, detail="ARK_API_KEY is not configured")
            from openai import OpenAI

            client = OpenAI(
                api_key=resolved_settings.ark_api_key.get_secret_value(),
                base_url=resolved_settings.ark_base_url,
                max_retries=0,
                timeout=120.0,
            )
            return ModelGateway(
                client=client,
                settings=resolved_settings,
                usage_recorder=UsageRecorder(UsageRepository(session)),
                budget_guard=budget_guard,
            )

        model_gateway_factory = default_model_gateway_factory

    app.state.model_gateway_factory = model_gateway_factory
    if image_client is None and resolved_settings.ark_api_key is not None:
        from openai import OpenAI

        image_client = OpenAI(
            api_key=resolved_settings.ark_api_key.get_secret_value(),
            base_url=resolved_settings.ark_base_url,
            max_retries=0,
            timeout=180.0,
        )
    app.state.image_client = image_client
    @app.get('/api/budget')
    def trial_budget_status():
        return budget_guard.status()
    app.include_router(health_router, prefix="/api")
    app.include_router(conversations_router, prefix="/api/conversations")
    app.include_router(agent_router, prefix="/api/conversations")
    app.include_router(templates_router, prefix="/api")
    app.include_router(image_text_router, prefix="/api")
    app.include_router(ecommerce_jobs.router, prefix='/api/ecommerce-jobs')
    app.include_router(listing_offline_router, prefix='/api/listing-offline')
    app.include_router(listing_assist_router, prefix='/api/listing-assist')
    app.include_router(listing_browser_router, prefix='/api/listing-browser')
    app.include_router(collector_router, prefix="/api/collector/archive")
    app.include_router(browser_router, prefix="/api/browser")
    app.include_router(confirmations_router, prefix="/api/confirmations")
    app.include_router(files_router, prefix="/api/files")
    app.include_router(images_router, prefix="/api/images")
    app.include_router(models_router, prefix="/api/models")
    app.include_router(tasks_router, prefix="/api/tasks")
    app.include_router(usage_router, prefix="/api/usage")
    app.include_router(session_router, prefix="/api/session")
    app.include_router(onboarding_api_router)
    app.include_router(onboarding_page_router)
    app.include_router(audit_router, prefix="/api/audit")

    # 创作台（原来是**另一个独立应用**：自己的端口 8142、自己的登录、自己一套资产）
    # 整块挂进同一个应用：同一端口、同一道登录、同一批资产目录。
    #
    # 为什么是"挂载"而不是"重写 UI"：那套界面自带 37KB CSS，开头就是 `:root`/`body`/
    # `button` 这类全局选择器 —— 直接并进工作台前端会把整个工作台的样式改掉。
    # 挂成子应用后它有自己的文档与样式作用域，**原样不动**，视觉 1:1。
    # 它原先那道"只许本机"的闸改由**工作台会话**替代（见上面的 require_internal_session）。
    from app.creative_studio.api import create_app as create_studio_app
    from app.creative_studio.config import Settings as StudioSettings
    from app.creative_studio import store as studio_store

    # 它拼的图片地址是 `/api/files/{id}`：挂载后必须带前缀，否则前端会去工作台的
    # `/api/files/{id}` 取图 —— 那是**另一个文件库**，取到的要么 404 要么是别人的图。
    studio_store.API_PREFIX = '/studio'

    studio_settings = StudioSettings.from_workbench(resolved_settings)
    studio_app = create_studio_app(
        data_dir=resolved_settings.storage_dir / 'creative-studio',
        settings=studio_settings,
    )
    # 子应用的 lifespan **不会**被父应用执行（Starlette 只跑外层那一个），
    # 所以"中断任务回收"要在这里手动做一次 —— 否则上次崩在"生成中"的任务会永远停在那一档。
    studio_app.state.store.recover()
    app.state.creative_studio = studio_app
    app.mount('/studio', studio_app)

    register_frontend_routes(app, resolved_settings)

    register_error_handlers(app)
    return app
