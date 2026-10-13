"""Controlled browser worker routes.

Two-step on purpose:

    POST /requests                 申请执行 → 生成一张待审批的人工确认单
    POST /confirmation approve     在审批中心（或本面板）通过这张单
    POST /runs {confirmation_id}   带单执行；没有已批准的单就拒绝

`/plan` 和 `GET /status` 免费且不碰浏览器，用来"先看看"。真正写平台的动作一律要先有一张单，
这条规则与本项目"外部写入必须过人工确认"的既有约定保持一致。
"""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.listing_offline import raise_bridge_error
from app.domain.enums import ConfirmationStatus, RiskLevel, TaskStatus
from app.domain.models import ConfirmationRequest, Task, utc_now
from app.services.confirmation_gate import ConfirmationGate
from app.services.listing_browser.contracts import BrowserRunInput
from app.services.listing_offline.http_bridge import ListingBridgeError

router = APIRouter()

ACTION_WRITE_DRAFT = "write_platform_draft"
CONFIRMATION_TTL = timedelta(hours=24)

EVIDENCE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


def _service(request: Request):
    service = getattr(request.app.state, "listing_browser_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="浏览器执行器未初始化")
    return service


def _offline_task(request: Request, owner_id: str, task_id: str) -> dict | None:
    """离线任务不在 tasks 表里，所以得单独确认它存在且属于当前用户。"""
    store = getattr(request.app.state, "listing_offline_store", None)
    if store is None:
        return None
    try:
        return store.get_task(owner_id, task_id)
    except Exception:  # noqa: BLE001 - 不存在就是 None，不区分实现细节
        return None


@router.get("/status")
def browser_status(request: Request):
    return _service(request).status(request.state.user_id)


@router.post("/plan")
def browser_plan(payload: BrowserRunInput, request: Request):
    """预演：只解析资料与合并字段，不打开浏览器、不写平台。"""
    return _service(request).plan(request.state.user_id, payload)


@router.get("/draft-attributes")
def draft_attribute_catalog(draft_id: str, request: Request):
    """读**这条草稿那张页面**上实际有的类目属性（只读，不写平台）。

    和 `/category-attributes` 的区别正是这件事的关键：
      * `/category-attributes` 读的是**磁盘上的类目模板**（从"新建商品"那张表单抄来的）；
      * 这一个读的是**你马上要写的那张页面**。
    两者可以完全不同：实测（2026-09-15）同一条纸盒草稿，模板里 20 项
    （工艺/风格/是否可印logo…），草稿页上只有 7 项
    （是否进口/加工定制/用途/纸盒类型/品牌/误差/内径）——**连"工艺"都没有**。
    界面该显示后者：显示前者等于让人去填平台不认的东西。

    它不点任何控件、不改任何输入，所以**不需要人工确认单**（不是写入动作）。
    """
    try:
        return _service(request).read_draft_attributes(request.state.user_id, draft_id)
    except ListingBridgeError as error:
        # 浏览器没起来 / 草稿页打不开，都要变成有 code 的 HTTP 错误，
        # 而不是一个裸异常飘到上层（前端拿不到可读原因）。
        raise_bridge_error(error)


@router.get("/draft-attribute-options")
def draft_attribute_options(draft_id: str, request: Request):
    """读这条草稿页上每个属性的**可选值**（只点开下拉读，不设任何值）。

    和 `/draft-attributes` 分开是有意的：读"有哪些属性"不碰控件；
    读"可选值"必须逐个点开下拉 —— 后者是交互（所以由用户显式触发），
    读完立刻 Escape 收起。两者都**不写平台**，所以都不需要确认单。
    """
    try:
        return _service(request).read_draft_attribute_options(
            request.state.user_id, draft_id)
    except ListingBridgeError as error:
        raise_bridge_error(error)


@router.get("/category-attributes")
def category_attribute_catalog(category_name: str):
    """读平台给这个类目的属性清单（含每项的**可选值**），给界面渲染成下拉。

    为什么要单独一个只读接口、而不是从 `/plan` 里拿：填属性是"申请执行**之前**"的事
    （值要进确认单摘要），而 `/plan` 是"先看看"的动作，挂在它上面会让人还没想好
    就先看到一张预演结果。

    这里给的选项**只来自平台**（模板是从真实发布页读出来的）。界面不编选项，
    也不允许手打 —— 平台对某些属性只认它给的词，手打的值它可能照样收下，
    但买家按属性筛选时搜不到你，等于花钱买了个搜不到的属性。
    """
    from app.services.listing_browser.category_attributes import find_template

    template = find_template(category_name)
    if template is None:
        # 不是错误：没读过这个类目的发布页而已。如实说，界面据此提示"要先去页面上读一次"。
        return {"found": False, "category_name": category_name, "attributes": []}
    return {
        "found": True,
        "category_name": category_name,
        "attributes": [
            {
                "name": item.get("name"),
                "kind": item.get("kind"),
                "required": bool(item.get("required")),
                "free_input": bool(item.get("free_input")),
                "options": list(item.get("options") or []),
            }
            for item in template.get("attributes") or []
        ],
    }


@router.post("/requests", status_code=status.HTTP_201_CREATED)
def request_execution(payload: BrowserRunInput, request: Request):
    """申请执行：解析计划 → 建/复用主任务 → 生成一张待审批的确认单。

    `task_id` 这里有两个命名空间，别混：
      * 离线任务编号（P0 的资料来源，存在离线模块自己的表里）；
      * 审批门要求的 agent 任务编号（存在 tasks 表里）。
    调用方通常给的是前者；此时为这次"写草稿"建一个 agent 任务当挂载点，
    并把离线任务编号记在 summary/payload 里，免得审批人看到一张没有上下文的白单。
    """
    service = _service(request)
    owner = request.state.user_id

    # 先判任务是否存在，再算计划。反过来做的话，"任务不存在"会被资料读取失败吞成
    # 一条语焉不详的 plan_blocked，调用方分不清是"编号错了"还是"资料有问题"。
    offline_task_id = None
    with request.app.state.session_factory() as probe:
        agent_task = probe.get(Task, payload.task_id) if payload.task_id else None
        if payload.task_id and agent_task is not None and agent_task.user_id != owner:
            raise_bridge_error(ListingBridgeError("task_not_found", "任务不存在", 404))
        if payload.task_id and agent_task is None:
            if _offline_task(request, owner, payload.task_id) is None:
                raise_bridge_error(ListingBridgeError("task_not_found", "任务不存在", 404))
            offline_task_id = payload.task_id

    fingerprint, plan = service.fingerprint_for(owner, payload)
    if plan["blocked_reasons"]:
        raise_bridge_error(ListingBridgeError(
            "plan_blocked", "；".join(plan["blocked_reasons"]), 409))

    with request.app.state.session_factory() as session:
        task = session.get(Task, payload.task_id) if payload.task_id else None
        if task is None:
            task = Task(
                user_id=owner,
                title=f"写 1688 草稿：{plan['title'] or plan['draft_id']}"[:220],
                skill_name=ACTION_WRITE_DRAFT,
                status=TaskStatus.QUEUED,
                input_json={
                    "plan": plan,
                    "request_fingerprint": fingerprint,
                    "offline_task_id": offline_task_id or payload.task_id,
                },
            )
            session.add(task)
            session.flush()

        try:
            confirmation = ConfirmationGate(session).request(
                task_id=task.id,
                user_id=owner,
                action_type=ACTION_WRITE_DRAFT,
                risk_level=RiskLevel.HIGH,
                summary=(
                    (
                        # 新建草稿：审批人必须一眼看到"会在店铺里多出一条新草稿"，
                        # 以及它建在哪个类目、哪种商品类型下。
                        f"在 1688 上新建一个「{plan.get('product_type')}」草稿"
                        f"（类目 {plan.get('platform_category')}）"
                        if plan.get("create_draft")
                        else f"把资料写入 1688 草稿 {plan['draft_id']}"
                    )
                    + f"（字段 {len(plan['mapping'])} 项，"
                    f"{'包含保存草稿' if plan['save_draft'] else '不保存草稿'}；"
                    # 这一句必须和真实意图一致：审批人是照着它点的"通过"。
                    # 开着发布开关却写"不会发布"，等于让人批了一件别的事。
                    + ("**会点击「我要发布」**" if plan.get("publish") else "不会发布")
                    + (
                        "；会先删除草稿现有的首张主图再上传资料主图"
                        if plan.get("replaces_main_image")
                        else ""
                    )
                    + (
                        f"；会上传 {len(plan['main_images'])} 张主图"
                        if not plan.get("replaces_main_image") and plan.get("main_images")
                        else ""
                    )
                    + (
                        f"；会向详情区插入 {len(plan['detail_images'])} 张图"
                        "（"
                        + ("追加到现有内容之后" if plan.get("detail_image_mode") == "append"
                           else "仅在详情区为空时插入")
                        + "）"
                        if plan.get("detail_images")
                        else ""
                    )
                    # 类目属性要逐个念出来。审批人照摘要点"通过"，只写"会填 N 项属性"
                    # 等于让人批了一件看不清的事；而这里面每一项都是买家筛选用的，
                    # 点错一个词商品就可能搜不到 —— 恰恰最需要被看见。
                    + (
                        "；会填类目属性 "
                        + "、".join(
                            f"{item['name']}={item['value']}"
                            for item in (plan.get("category_attributes") or [])
                        )
                        if plan.get("category_attributes")
                        else ""
                    )
                    + (f"；资料任务 {offline_task_id}" if offline_task_id else "")
                ),
                payload={
                    "request_fingerprint": fingerprint,
                    "request_id": payload.request_id,
                    "offline_task_id": offline_task_id or payload.task_id,
                    "plan": plan,
                    "red_lines": service.status(owner)["red_lines"],
                },
                expires_at=utc_now() + CONFIRMATION_TTL,
            )
            session.commit()
        except ListingBridgeError:
            raise
        except Exception as error:  # noqa: BLE001 - surface a stable error shape
            session.rollback()
            raise_bridge_error(ListingBridgeError("confirmation_failed", str(error), 409))

        return {
            "confirmation_id": confirmation.id,
            "confirmation_version": confirmation.version,
            # 摘要要跟着申请回执一起给出去。审批人是**照着摘要**点"通过"的，
            # 如果摘要只存在确认单记录里、申请方看不到，就会出现"批的人比发起的人
            # 更清楚这次要干什么"这种别扭状态 —— 实测调用方拿到的就是 None。
            "summary": confirmation.summary,
            "task_id": task.id,
            "request_fingerprint": fingerprint,
            "expires_at": confirmation.expires_at.isoformat(),
            "status": str(confirmation.status),
            "plan": plan,
        }


def _approved_for(session, owner_id: str, confirmation_id: str, fingerprint: str):
    item = session.get(ConfirmationRequest, confirmation_id)
    if item is None:
        raise ListingBridgeError("confirmation_not_found", "确认单不存在", 404)
    task = session.get(Task, item.task_id)
    if task is None or task.user_id != owner_id:
        raise ListingBridgeError("confirmation_not_owned", "确认单不属于当前用户", 403)
    if item.action_type != ACTION_WRITE_DRAFT:
        raise ListingBridgeError("confirmation_wrong_action", "确认单动作不是写平台草稿", 409)
    if item.status != ConfirmationStatus.APPROVED:
        raise ListingBridgeError(
            "confirmation_not_approved", f"确认单当前状态为 {item.status}", 409)
    stored = (item.payload_json or {}).get("request_fingerprint")
    if stored != fingerprint:
        raise ListingBridgeError(
            "confirmation_content_changed",
            "确认单审批时的内容与本次请求不一致，请重新申请", 409)
    return item, task


@router.post("/runs", status_code=status.HTTP_201_CREATED)
def create_run(payload: BrowserRunInput, request: Request, response: Response):
    service = _service(request)
    owner = request.state.user_id
    if not payload.confirmation_id:
        raise_bridge_error(ListingBridgeError(
            "confirmation_required", "写平台草稿必须先有一张已通过的人工确认单", 409))
    fingerprint, _plan = service.fingerprint_for(owner, payload)

    with request.app.state.session_factory() as session:
        try:
            _item, task = _approved_for(session, owner, payload.confirmation_id, fingerprint)
        except ListingBridgeError as error:
            raise_bridge_error(error)
        task.status = TaskStatus.RUNNING
        session.commit()

    try:
        receipt, created = service.create_run(owner, payload)
    except ValueError as error:
        raise_bridge_error(ListingBridgeError("request_conflict", str(error), 409))
    receipt["confirmation_id"] = payload.confirmation_id
    if not created:
        response.status_code = status.HTTP_200_OK
    elif receipt.get("status") == "RUNNING":
        response.status_code = status.HTTP_202_ACCEPTED
    return receipt


@router.get("/confirmations/latest")
def latest_confirmation(request: Request):
    """面板用来显示"当前这张单过没过"，避免逼用户跳去审批中心。"""
    owner = request.state.user_id
    with request.app.state.session_factory() as session:
        rows = (
            session.query(ConfirmationRequest)
            .filter(ConfirmationRequest.action_type == ACTION_WRITE_DRAFT)
            .order_by(ConfirmationRequest.created_at.desc())
            .limit(10)
            .all()
        )
        for item in rows:
            task = session.get(Task, item.task_id)
            if task is None or task.user_id != owner:
                continue
            return {
                "confirmation_id": item.id,
                "version": item.version,
                "status": str(item.status),
                "summary": item.summary,
                "task_id": item.task_id,
                "request_fingerprint": (item.payload_json or {}).get("request_fingerprint"),
                "expires_at": item.expires_at.isoformat(),
            }
    return {"confirmation_id": None}


@router.get("/runs")
def list_runs(request: Request, limit: int = 20):
    bounded = max(1, min(int(limit), 50))
    return {"items": _service(request).list_runs(request.state.user_id, bounded)}


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request):
    receipt = _service(request).get_run(request.state.user_id, run_id)
    if receipt is None:
        raise_bridge_error(ListingBridgeError("run_not_found", "执行记录不存在", 404))
    return receipt


@router.get("/runs/{run_id}/evidence/{name}")
def get_evidence(run_id: str, name: str, request: Request):
    path = _service(request).evidence_file(request.state.user_id, run_id, name)
    if path is None:
        raise_bridge_error(ListingBridgeError("evidence_not_found", "证据文件不存在", 404))
    if path.suffix.lower() != ".png":
        raise_bridge_error(ListingBridgeError("evidence_type", "只允许读取 PNG 证据", 415))
    return Response(content=path.read_bytes(), media_type="image/png", headers=EVIDENCE_HEADERS)
