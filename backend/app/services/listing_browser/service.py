"""Controlled 1688 browser worker.

Design rules inherited from the offline module and the server-isation handover:
  * the worker fills the publish form and, by default, stops at the draft;
  * publishing is an explicit opt-in: `publish=True` **and** a separate
    acknowledgement, and both enter the content fingerprint. It is also refused
    outright when any earlier step failed — a wrong draft can be fixed, a wrong
    published listing is what customers see;
  * every value written comes from an explicitly supplied mapping or from the
    verified local material snapshot; nothing is invented;
  * fields the worker must not decide (shipping address, delivery time) are
    reported as blocked instead of filled.

The default driver is offline. A real Chrome is used only when the operator sets
`LISTING_BROWSER_CDP_PORT`, and the driver still refuses to act unless the page
already open in that Chrome shows the expected draft id.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Callable

from app.services.listing_browser.contracts import (
    STEP_LABELS,
    BrowserRunInput,
    FieldMapping,
)
from app.services.listing_browser.drivers import (
    BrowserDriverError,
    FormFieldMissing,
    RiskControlDetected,
    build_driver,
    values_equal,
)
from app.services.listing_browser.category_attributes import (
    find_template,
    resolve_values,
    template_summary,
)
from app.services.listing_browser.paths import PLATFORM_MAIN_SLOTS
from app.services.listing_browser.ledger import BrowserRunLedger
from app.services.listing_offline.http_bridge import ListingBridgeError

RED_LINES = {
    "publish": "默认不发布：发布是单独开关，要显式打开并单独确认，且进内容指纹；表单有一步没通过就不发",
    "price_source": "价格与库存必须由调用方显式提供，不从模型猜测",
    "category_attributes": "平台类目属性、发货地址、发货时间不由执行器决定",
    "detail_images": "详情图只按资料插入，不删除也不清空草稿已有的详情内容",
    "draft_only": "只操作草稿；保存草稿需要显式确认不发布",
    "reload_before_run": "写已有草稿前会重新加载草稿页，这一页上未保存的手工改动会丢失（新建草稿不受影响）",
    "create_draft": "新建草稿只走 1688 自己的类目选择页，必须指明平台类目与商品类型；不复制、不克隆已有商品",
}

# 发布前必须由人工处理的事项。这不是执行器的缺陷：发货地址与买家保障发货时间在
# 1688 草稿态不落库（提交报文里有、服务端返回 success、重开草稿仍为空），执行器
# 如实报出来，而不是假装写完。类目属性与主图比例同理。
MANUAL_CHECKLIST = (
    {
        "key": "send_address",
        "label": "发货地址",
        "reason": "1688 草稿态不保存该字段，重开草稿会回到“请选择发货地址”",
        "page_signals": ("发货地址",),
    },
    {
        "key": "buyer_protection_delivery_time",
        "label": "买家保障发货时间",
        # 这是**发布前的硬门槛**（平台原文："第1行的发货时间为必填项"），不是可选优化项。
        # 之所以不自动填：它是商家对买家的承诺，不是能从素材推导的事实 —— 执行器
        # 替商家许一个交期，比留空更危险。所以把可选值一并列出来，让人一句话就能定。
        "reason": (
            "发布前必填（平台原文：第1行的发货时间为必填项）；1688 草稿态不保存该字段，"
            "保存后重开仍为空。它是对买家的承诺，不由执行器替你决定 —— "
            "可选值（实测读出）：当日发 / 24小时发货 / 48小时发货 / 72小时发货 / "
            "4天发货 / 5天发货 / 6天发货 / 7天发货 / 10天发货 / 15天发货 / 20天发货"
        ),
        "page_signals": ("发货时间",),
    },
    {
        "key": "category_attributes",
        "label": "类目属性",
        "reason": "属性参与搜索召回（买家按属性筛选时能否搜到你）；计划里给了值就自动填，没给就人工补",
        "page_signals": ("类目属性",),
        "step_name": "category_attributes",
    },
    {
        "key": "primary_image_ratio",
        "label": "首张主图比例",
        "reason": "非 1:1 的主图会被平台前端校验拦截保存",
        "page_signals": ("主图不满足", "比例"),
        "step_name": "main_image",
    },
)

PUBLISH_NOTE = (
    "默认只写草稿。开启发布后会点击平台底部的「同意协议条款，我要发布」——那是不可逆动作，"
    "而且发布前请逐项清理下面的人工清单，不要只依赖草稿页是否报错。"
)


def build_manual_checklist(page_errors, steps=None) -> list[dict]:
    """Merge the known platform limits with what actually happened in this run.

    `state` is honest about the source of the requirement:
      * `executor_blocked`  — 本次运行里该步骤被有意跳过（例如类目属性）
      * `page_reported`     — 平台页面自己报了错
      * `not_reported_now`  — 属于已知边界，但本次页面上没有报（可能已被人工设置过）
    """
    errors = [str(item) for item in (page_errors or [])]
    by_name = {step.get("name"): step for step in (steps or [])}
    items = []
    for spec in MANUAL_CHECKLIST:
        signal = next(
            (error for error in errors
             if any(token in error for token in spec["page_signals"])),
            None,
        )
        step = by_name.get(spec.get("step_name"))
        if step and step.get("status") in ("blocked", "failed"):
            state, detail = "executor_blocked", step.get("detail")
        elif signal:
            state, detail = "page_reported", signal
        else:
            state, detail = "not_reported_now", None
        items.append({
            "key": spec["key"],
            "label": spec["label"],
            "reason": spec["reason"],
            "required_before_publish": True,
            "state": state,
            "detail": detail,
            "page_signal": signal,
        })
    return items

BROWSER_LOCK = threading.Lock()


def _category_key(text: object) -> str:
    """把类目路径归一成可比较的串。

    页面上读到的是 `包装纸类包装容器纸盒`（分隔符被 CSS 吃掉），资料里写的是
    `包装 > 纸类包装容器 > 纸盒`。不归一就会**每次都报"不一致"** ——
    而一条永远在报警的证据等于没有证据，人很快就不看了。
    所以这里只去掉空白和层级分隔符，不改变字面内容：错的类目照样能比出来。
    """
    return re.sub(r"[\s>/＞·,，]+", "", str(text or ""))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def title_matches(expected: str, readback: str | None) -> tuple[bool, str]:
    """1688 truncates the product title at roughly 38 characters.

    A readback that is a long prefix of what we wrote is the platform's own
    limit, not a worker failure — but it is still reported, because the operator
    has to know the live title differs from the requested one.
    """
    if not readback:
        return False, "标题读回为空"
    if readback == expected:
        return True, f"写入 {len(expected)} 字，读回一致"
    if expected.startswith(readback) and len(readback) >= 30:
        return True, f"平台截断到 {len(readback)} 字（请求 {len(expected)} 字）"
    return False, f"写入后读回为 {readback!r}，与请求不一致"


class ListingBrowserService:
    def __init__(self, settings, snapshot_provider: Callable[[str, str | None], dict] | None = None,
                 draft_binder: Callable[[str, str, str], object] | None = None) -> None:
        self.settings = settings
        self.ledger = BrowserRunLedger(settings)
        self._snapshot_provider = snapshot_provider
        # 新建草稿成功后，把平台分配的草稿号记回资料任务。
        # 用回调注入而不是在这里 import 离线模块：执行器不依赖资料模块（`main.py` 负责接线）。
        self._draft_binder = draft_binder

    def read_draft_attributes(self, owner_id: str, draft_id: str) -> dict:
        """读**这条草稿那张页面**上的类目属性清单（只读，不写任何东西）。

        为什么非得读页面：属性集**按表单不同**。实测（2026-09-15）同一条纸盒草稿，
        「新建商品」那张表单上是 20 项（工艺=894、是否可印logo=5870…），
        打开已保存草稿的那张页面上是**另外 7 项**（是否进口/加工定制/用途/
        纸盒类型/品牌/误差/内径）——**连"工艺"都不存在**。
        界面拿另一张表单的清单来显示，就是在让人填一些平台根本不认的东西。

        只读：`attach` 只复用/新开一个草稿页，`read_attribute_catalog` 只取文本。
        **不点任何控件**（读下拉选项要逐个点开，那属于交互，这里不做）。
        """
        if not draft_id:
            raise ListingBridgeError(
                "draft_id_required", "要读属性清单得先给出草稿编号", 422)
        driver = build_driver(self.settings, draft_id)
        available, message = driver.available()
        if not available:
            raise ListingBridgeError("browser_unavailable", message, 503)
        try:
            driver.attach(draft_id)
            attributes = driver.read_attribute_catalog()
        except BrowserDriverError as error:
            raise ListingBridgeError("draft_unreadable", str(error), 502) from error
        finally:
            # 只断开调试连接，**不关标签页**（执行器也不动人工的页）。
            driver.close()
        return {
            "draft_id": draft_id,
            "attributes": [
                {
                    "name": item.get("name"),
                    "required": bool(item.get("required")),
                    "control": item.get("control"),
                    "current": item.get("current"),
                }
                for item in attributes
            ],
        }

    def read_draft_attribute_options(self, owner_id: str, draft_id: str, *,
                                     budget: float = 75.0) -> dict:
        """读**这条草稿那张页面**上每个属性平台给的可选值（只点开下拉读，不设任何值）。

        与 `read_draft_attributes` 的区别：那个只读"有哪些属性"、不碰控件；
        这个要**逐个点开下拉**才能看到选项 —— 属于交互，所以只在用户显式点按钮时跑，
        而且读完立刻 Escape 收起。**全程不改任何值。**

        带时间预算：7 项一个个点开要十几秒，预算用完就停下并如实说"这几项没读"，
        而不是让人一直等。

        读不到选项的属性（例如「品牌」是可搜索的组合框，要打关键字才查得到候选）
        返回空列表 + 一句说明 —— **不编**。
        """
        if not draft_id:
            raise ListingBridgeError(
                "draft_id_required", "要读可选值得先给出草稿编号", 422)
        driver = build_driver(self.settings, draft_id)
        available, message = driver.available()
        if not available:
            raise ListingBridgeError("browser_unavailable", message, 503)

        deadline = time.monotonic() + budget
        result: dict[str, dict] = {}
        skipped: list[str] = []
        try:
            driver.attach(draft_id)
            for item in driver.read_attribute_catalog():
                name = item.get("name")
                prop_id = item.get("id")
                if not name or not prop_id:
                    continue
                if time.monotonic() > deadline:
                    skipped.append(str(name))
                    continue
                try:
                    options = driver.read_attribute_options(prop_id)
                    result[name] = {"options": list(options), "note": "" if options else
                                    ("点开没读到候选：这张表单上这类属性是**要打字才查**的"
                                     "组合框，不会一次列出全部候选。填的时候按平台给的词写，"
                                     "执行器会打关键字过滤并选中，写入后读回核对")}
                except BrowserDriverError as error:
                    result[name] = {"options": [], "note": f"没读成：{error}"}
        except BrowserDriverError as error:
            raise ListingBridgeError("draft_unreadable", str(error), 502) from error
        finally:
            # 只断开调试连接，不关标签页；下拉已在上面逐个 Escape 收掉。
            driver.close()
        return {
            "draft_id": draft_id,
            "attributes": result,
            "not_read": skipped,
            "note": ("时间预算用完了，这几项没读：" + "、".join(skipped)) if skipped else "",
        }

    # ---------------------------------------------------------------- status
    def status(self, owner_id: str | None = None) -> dict:
        snapshot, issues = self._snapshot(owner_id, None)
        draft_id = snapshot.get("draft_id") or "unknown"
        driver = build_driver(self.settings, draft_id)
        available, message = driver.available()
        driver.close()
        return {
            "driver": driver.name,
            "browser_available": available,
            "browser_message": message,
            "cdp_port": int(getattr(self.settings, "listing_browser_cdp_port", 0) or 0),
            "draft_id": snapshot.get("draft_id") or None,
            "category_id": snapshot.get("category_id"),
            "category_name": snapshot.get("category_name"),
            "material_verified": bool(snapshot.get("material_verified")),
            "mapping_defaults": snapshot.get("mapping_defaults") or {},
            "snapshot_issues": issues,
            "steps": [{"name": name, "label": STEP_LABELS[name]} for name in STEP_LABELS],
            "red_lines": RED_LINES,
            "last_run": self.ledger.latest(owner_id) if owner_id else None,
        }

    # ------------------------------------------------------------------ plan
    def plan(self, owner_id: str, payload: BrowserRunInput) -> dict:
        # 新建草稿时**不看资料快照**这条规矩，只管"没有绑定资料任务"的那条链路
        # （文件夹摄入）：本机那份演示资料是**另一件商品**的 —— 它带着自己的草稿号、
        # 类目和 `青绿色 / 25cm` 这类默认值。混进来的后果是"给新商品写上了别的商品的
        # 字段"，而且表面上一切正常，直到写某个新表单上不存在的字段时才炸出来
        # （实测就是这么炸的：跑到颜色规格那一栏才发现没有）。
        #
        # 但**绑了资料任务的新建**不能照这条办：那份快照就是这件商品自己的资料，
        # 主图、标题、价格都在里面。一律不看的话，新建出来的是一条没有图、没有标题的
        # 空草稿（实测踩到：预演里"主图 没有"，5 张照片一张都不会上传）。
        if payload.create_draft and not payload.task_id:
            snapshot, issues = {"draft_id": ""}, []
        else:
            snapshot, issues = self._snapshot(owner_id, payload.task_id)
        # 新建草稿时**不能从资料快照里继承草稿号**：这次运行的目标是"建一个新的"，
        # 继承来的那个属于别的商品，会让回执里凭空出现一个不相干的草稿号，
        # 也会让"新建"和"写已有草稿"在台账上分不清。契约层也要求它是空的。
        if payload.create_draft:
            snapshot = {**snapshot, "draft_id": ""}
        draft_id = "" if payload.create_draft else (
            payload.draft_id or snapshot.get("draft_id") or "")
        reasons = list(issues)
        if not draft_id and not payload.create_draft:
            reasons.append(
                "未取到草稿编号，无法定位发布页（要新建一个草稿请打开 create_draft）")
        # 主图：请求里显式给了就用请求的（文件夹摄入那条链路走这里 —— 它**没有资料快照**，
        # 图是直接从用户丢进来的文件夹里读的）；否则退回资料快照里那一张。
        # 不存在的文件一律剔除并说明理由。
        if payload.main_image_paths is not None:
            main_source = [{"path": item, "sha256": None} for item in payload.main_image_paths]
        else:
            # 资料里的主图是**一组**（平台 5 个主图位）。以前这里只取
            # `snapshot["main_image_path"]` 一张，于是"上传了 5 张、只写进去 1 张"
            # 是静默发生的。先读新的复数键，再退回老的单数字段。
            provided_mains = snapshot.get("main_image_paths")
            if isinstance(provided_mains, list) and provided_mains:
                main_source = [dict(item) for item in provided_mains
                               if isinstance(item, dict)]
            else:
                snapshot_image = snapshot.get("main_image_path")
                main_source = ([{"path": snapshot_image,
                                 "sha256": snapshot.get("main_image_sha256")}]
                               if snapshot_image else [])
        main_images: list[dict] = []
        dropped_main = 0
        for item in main_source:
            candidate = Path(str(item.get("path") or ""))
            if candidate.is_file():
                main_images.append({"path": str(candidate), "sha256": item.get("sha256")})
            else:
                dropped_main += 1
        if dropped_main:
            reasons.append(f"主图有 {dropped_main} 个文件不存在，已剔除")
        # 平台主图位就是 5 个。给多了不能默默丢掉，要说出来。
        if len(main_images) > PLATFORM_MAIN_SLOTS:
            extra = len(main_images) - PLATFORM_MAIN_SLOTS
            main_images = main_images[:PLATFORM_MAIN_SLOTS]
            reasons.append(
                f"主图给了 {PLATFORM_MAIN_SLOTS + extra} 张，平台只有 {PLATFORM_MAIN_SLOTS} 个主图位："
                f"只写前 {PLATFORM_MAIN_SLOTS} 张，剩下的 {extra} 张不会进草稿")
        # 详情图：请求里显式给了就用请求的（按给的顺序），否则用资料快照里
        # role=detail 的素材。不存在的文件直接剔除并说明理由 —— 把不存在的路径
        # 交给浏览器，只会换来一句没人看得懂的报错。
        detail_source = (
            [{"path": item, "sha256": None} for item in payload.detail_image_paths]
            if payload.detail_image_paths is not None
            else list(snapshot.get("detail_images") or [])
        )
        detail_images: list[dict] = []
        dropped_details = 0
        for item in detail_source:
            candidate = Path(str(item.get("path") or ""))
            if candidate.is_file():
                detail_images.append({"path": str(candidate), "sha256": item.get("sha256")})
            else:
                dropped_details += 1
        if dropped_details:
            reasons.append(f"详情图有 {dropped_details} 个文件不存在，已剔除")
        # 类目属性：把「属性名 → 值」按类目模板翻译成平台编号，并在**写之前**校验取值。
        # 这一步不做的话就是往页面上灌平台不认的值，白写一趟还看不出问题。
        wanted_attributes = dict(payload.category_attributes or {})
        attribute_items: list[dict] = []
        # 新建草稿时，类目是**请求给的**（还没保存，资料侧当然没有）；写已有草稿时才看资料。
        # 用哪个类目决定两件事：属性模板按哪个找、以及页面上读回来的类目跟谁比。
        expected_category = (
            payload.platform_category if payload.create_draft
            else snapshot.get("category_name")
        )
        # 模板**无论调用方有没有给值都要取**：界面要拿它把这一项渲染成
        # "平台给的下拉"，而不是让人手打。手打错一个词，平台可能照样收下，
        # 但买家按属性筛的时候搜不到你 —— 等于花钱买了个搜不到的属性。
        attribute_template = find_template(expected_category) if expected_category else None
        if wanted_attributes:
            if attribute_template is None:
                reasons.append(
                    f"没有「{expected_category or '未知类目'}」的属性模板，"
                    f"无法自动填类目属性（在真实发布页上读一次就能建一份）")
            else:
                attribute_items, attribute_problems = resolve_values(
                    attribute_template, wanted_attributes)
                reasons.extend(attribute_problems)
        # 资料里已确认的字段先带出，请求里显式给的覆盖它。两边都没有就不写。
        supplied = payload.mapping.model_dump(exclude_none=True)
        merged = {**(snapshot.get("mapping_defaults") or {}), **supplied}
        notes = list(snapshot.get("mapping_notes") or [])
        try:
            mapping = FieldMapping(**merged).model_dump(exclude_none=True)
        except ValueError as error:
            reasons.append(f"字段合并后未通过校验：{error}")
            mapping = supplied
        return {
            "draft_id": draft_id,
            "category_id": snapshot.get("category_id"),
            "category_name": expected_category,
            "create_draft": payload.create_draft,
            "platform_category": payload.platform_category,
            "product_type": payload.product_type,
            "title": payload.title or snapshot.get("title"),
            "main_images": main_images,
            "main_images_dropped": dropped_main,
            # 资料里既不是主图也不是详情图的照片 —— 执行器不会写它们。
            # 露到计划里，别让"传了 5 张只写 1 张"这种事静默发生。
            "media_not_written": list(snapshot.get("media_not_written") or []),
            "detail_images": detail_images,
            "detail_images_dropped": dropped_details,
            "detail_image_mode": payload.detail_image_mode,
            "category_attributes": attribute_items,
            "category_template": (
                template_summary(attribute_template) if attribute_template else None),
            # **暂不接线**：`publish_path` 留着是为了记住这件事的结论，不是现在用它。
            # 曾经推想过"按模板来源（`observed_on`）决定打开草稿用哪个表单"，
            # 实测**不成立**：`industry/publish.htm?draftId=` 光带 draftId 会直接报
            # `类目不能为空（PUB_BIZCHECK_CAT_ID_NOTEXIST）` —— 那个表单还需要
            # `catId/industryCategoryId` 这类会话参数，只有从类目选择页点进去才带着。
            # 而 `popular/publish.htm?draftId=` 是能正常渲染这条草稿的那一条。
            # 真正该做的是**从"我们即将写入的那张页面"上读属性模板**（模板自带
            # `observed_on` 说明它就是某个具体表单读出来的，换一张表单编号可能不同）。
            "publish_path": None,
            # 整份属性模板（含平台给的选项）交给界面渲染成下拉。
            # 这是"读平台、你点选"里"读"的那一半：**选项只来自平台**，
            # 界面不编、也不让人手打 —— 手打的值平台可能收下，但买家筛不到。
            "attribute_catalog": [
                {
                    "name": item.get("name"),
                    "kind": item.get("kind"),
                    "required": bool(item.get("required")),
                    "free_input": bool(item.get("free_input")),
                    "options": list(item.get("options") or []),
                }
                for item in (attribute_template or {}).get("attributes") or []
            ],
            "material_verified": bool(snapshot.get("material_verified")),
            "mapping": mapping,
            "mapping_from_material": sorted(set(merged) - set(supplied)),
            "mapping_overridden": sorted(set(merged) & set(supplied)),
            "mapping_notes": notes,
            "steps": list(payload.ordered_steps()),
            "save_draft": payload.save_draft,
            "publish": payload.publish,
            "main_image_mode": payload.main_image_mode,
            "replaces_main_image": payload.main_image_mode == "replace",
            "blocked_reasons": reasons,
        }

    def fingerprint_for(self, owner_id: str, payload: BrowserRunInput) -> tuple[str, dict]:
        """A short digest of exactly what will be written.

        The approval is tied to this digest, so an approved confirmation cannot be
        replayed with different content — approving A must not execute B.
        """
        plan = self.plan(owner_id, payload)
        canonical = json.dumps({
            "draft_id": plan["draft_id"],
            # 「新建草稿」是这次运行最实质的意图之一：审批单上写的是"新建一个 XX 类目的
            # 加工定制商品"，执行时改成"往某个已有草稿里写"，指纹必须不同。
            # 类目和商品类型也一起进指纹 —— 它们决定写进哪张表单。
            "create_draft": plan.get("create_draft", False),
            "platform_category": plan.get("platform_category"),
            "product_type": plan.get("product_type"),
            "title": plan["title"],
            "mapping": plan["mapping"],
            "steps": plan["steps"],
            "save_draft": plan["save_draft"],
            # 发布开关是**意图**，必须进指纹：审批时是"只存草稿"、
            # 执行时改成"发布"，两个指纹不同，审批过的确认单就作废。
            "publish": plan["publish"],
            # 类目属性也是"这次要写进去的内容"，改了值或改了条数都要换指纹。
            "category_attributes": [
                {"id": item.get("id"), "value": item.get("value")}
                for item in (plan.get("category_attributes") or [])
            ],
            # 还要绑**请求本身**，不能只绑"解析后的结果"：类目模板可能解析不出条目
            # （比如这个类目还没建模板），那时解析结果是空的 —— 两个不同的请求
            # 会算出同一个指纹，等于"批了工艺=烫金、却可能执行成丝网印刷"。
            "category_attributes_requested": dict(
                sorted((payload.category_attributes or {}).items())),
            # 「是否覆盖主图」是破坏性选项，必须进指纹：审批时说不覆盖、执行时改成覆盖要被拒。
            "main_image_mode": plan["main_image_mode"],
            # 具体哪几张主图也要进指纹：换了图就是换了要写进草稿的内容。
            "main_images": [
                {"path": item["path"], "sha256": item.get("sha256")}
                for item in (plan.get("main_images") or [])
            ],
            # 详情图同理：换一组图、或者把「不动详情区」改成「追加」，
            # 都是在改这次运行会写进草稿的内容，必须换一个指纹。
            "detail_image_mode": plan["detail_image_mode"],
            "detail_images": [
                {"path": item["path"], "sha256": item.get("sha256")}
                for item in (plan.get("detail_images") or [])
            ],
        }, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32], plan

    # ------------------------------------------------------------------- run
    def create_run(self, owner_id: str, payload: BrowserRunInput) -> tuple[dict, bool]:
        plan = self.plan(owner_id, payload)
        receipt = {
            "run_id": None,
            "request_id": payload.request_id,
            "task_id": payload.task_id,
            "driver": None,
            "status": "RUNNING",
            "mode": "browser",
            "draft_id": plan["draft_id"],
            "category_id": plan["category_id"],
            # 写进台账，因为最终回执是后台线程从台账里读出来再落回的：
            # 只在接口层给返回值挂 confirmation_id 会被后台线程的整条 update 覆盖掉。
            "confirmation_id": payload.confirmation_id,
            "title_readback": None,
            # replace 模式下被删掉的那张原首图，留作追溯（删了就找不回来了）。
            "replaced_main_image_url": None,
            "browser_executed": False,
            "platform_saved": False,
            "published": False,
            "publish_requested": payload.publish,
            "steps": [
                {"name": name, "label": STEP_LABELS[name], "status": "pending", "detail": None}
                for name in plan["steps"]
            ],
            "evidence": [],
            "plan": plan,
            "blocked_reasons": plan["blocked_reasons"],
            "red_lines": RED_LINES,
            "manual_checklist": build_manual_checklist([]),
            "publish_ready": False,
            "publish_note": PUBLISH_NOTE,
            "message": "已受理，等待串行执行器",
        }
        receipt, created, run_id = self.ledger.claim(owner_id, payload, receipt)
        if not created:
            return receipt, False
        receipt["run_id"] = run_id
        self.ledger.update(owner_id, run_id, receipt)
        threading.Thread(
            target=self._execute, args=(owner_id, run_id, payload, plan), daemon=True
        ).start()
        return receipt, True

    def get_run(self, owner_id: str, run_id: str) -> dict | None:
        return self.ledger.get(owner_id, run_id)

    def list_runs(self, owner_id: str, limit: int = 20) -> list[dict]:
        return self.ledger.list_runs(owner_id, limit)

    def runs_for_task(self, owner_id: str, task_id: str, limit: int = 5) -> list[dict]:
        return self.ledger.runs_for_task(owner_id, task_id, limit)

    def task_browser_state(self, owner_id: str, task_id: str) -> dict:
        """离线任务投影用的执行器摘要——不看执行器源码也能知道这个任务写没写过草稿。"""
        runs = self.ledger.runs_for_task(owner_id, task_id, limit=5)
        executed = [run for run in runs if run.get("browser_executed")]
        saved = [run for run in runs if run.get("platform_saved")]
        published = [run for run in runs if run.get("published")]
        latest = runs[0] if runs else None
        return {
            "browser_executed": bool(executed),
            "platform_saved": bool(saved),
            # 之前这里是写死的 False（那时没有发布路径）。现在按台账投影，
            # 而且只有平台给了明确证据的那次运行才算。
            "published": bool(published),
            "run_count": len(runs),
            "latest": (
                {
                    "run_id": latest.get("run_id"),
                    "status": latest.get("status"),
                    "confirmation_id": latest.get("confirmation_id"),
                    "message": latest.get("message"),
                    "evidence": latest.get("evidence") or [],
                    "steps": [
                        {"name": s.get("name"), "label": s.get("label"), "status": s.get("status")}
                        for s in (latest.get("steps") or [])
                    ],
                    "manual_checklist": latest.get("manual_checklist") or [],
                    "publish_ready": bool(latest.get("publish_ready")),
                }
                if latest
                else None
            ),
        }

    def evidence_file(self, owner_id: str, run_id: str, name: str) -> Path | None:
        candidate = (self.ledger.evidence_dir(owner_id, run_id) / name).resolve()
        root = self.ledger.evidence_root.resolve()
        if root not in candidate.parents or not candidate.is_file():
            return None
        return candidate

    # --------------------------------------------------------------- internal
    def _snapshot(self, owner_id: str | None, task_id: str | None) -> tuple[dict, list[str]]:
        if task_id:
            # 调用方**明确指定了资料任务**时，绝不拿本机演示资料冒充：
            # 那份资料是另一件商品的，混进来就是"给新商品写上别人的字段"，
            # 而且界面上看不出来。读不到就如实说，让人先修资料。
            if owner_id is None or self._snapshot_provider is None:
                return {"draft_id": ""}, ["绑定的资料任务读不到（本机没有接上资料模块）"]
            try:
                provided = self._snapshot_provider(owner_id, task_id)
            except Exception:  # noqa: BLE001 - a broken task must not break status
                return {"draft_id": ""}, ["绑定的离线任务不可读"]
            if not provided:
                return {"draft_id": ""}, ["绑定的离线任务不存在"]
            return provided, []
        from app.services.listing_browser.paths import fixture_snapshot
        try:
            return fixture_snapshot(), []
        except (OSError, ValueError, KeyError):
            return {"draft_id": ""}, ["本地测试资料不可用"]

    def _fail_before_start(self, owner_id: str, run_id: str, receipt: dict,
                           steps: dict, message: str) -> None:
        """连浏览器都还没碰就失败：把回执**收尾**成 FAILED。

        没有这一步的话，异常会让后台线程直接死掉，回执永远停在
        "RUNNING + 所有步骤 pending"：界面上一直转圈，台账里也查不出原因。
        宁可报一条难看的失败，也不要留一个永远不动的运行。
        """
        for step in steps.values():
            if step["status"] == "pending":
                step["status"], step["detail"] = "blocked", message
        receipt.update({
            "status": "FAILED",
            "message": f"执行中止：{message}（未连接浏览器，草稿未被修改）",
            "browser_executed": False,
            "manual_checklist": build_manual_checklist([]),
        })
        self.ledger.update(owner_id, run_id, receipt)

    def _execute(self, owner_id: str, run_id: str, payload: BrowserRunInput, plan: dict) -> None:
        with BROWSER_LOCK:
            receipt = self.ledger.get(owner_id, run_id) or {}
            steps = {step["name"]: step for step in receipt.get("steps", [])}
            evidence_dir = self.ledger.evidence_dir(owner_id, run_id)
            # 构造驱动**必须在能收尾的地方**做。它原来在 try 之外：一旦这里抛异常，
            # 线程就死了，回执永远停在"RUNNING + 所有步骤 pending"——界面上一直转圈，
            # 台账里却查不到任何原因（实测踩到过一次，排查花了很多时间）。
            try:
                driver = build_driver(
                    self.settings, plan.get("draft_id") or "unknown",
                    publish_path=plan.get("publish_path"))
            except Exception as error:  # noqa: BLE001 - 什么都别让它变成"一直转圈"
                self._fail_before_start(
                    owner_id, run_id, receipt, steps,
                    f"初始化浏览器执行器失败：{error}")
                return
            receipt["driver"] = driver.name
            available, message = driver.available()

            if not available:
                for step in steps.values():
                    if step["status"] == "pending":
                        step["status"], step["detail"] = "blocked", message
                receipt.update({
                    "status": "BLOCKED",
                    "message": f"{message}；未连接任何浏览器，草稿未被修改",
                    "manual_checklist": build_manual_checklist([]),
                })
                self.ledger.update(owner_id, run_id, receipt)
                driver.close()
                return

            failure: str | None = None
            # 写平台用的必须是「资料 + 请求覆盖」合并后的结果，否则会出现
            # 「逐项比对拿合并值、写入拿请求值」这种自相矛盾的情况。
            effective: FieldMapping | None = None
            try:
                effective = FieldMapping(**(plan.get("mapping") or {}))
            except ValueError as error:
                failure = f"合并后的字段未通过校验：{error}"

            try:
                if failure:
                    raise BrowserDriverError(failure)
                if plan.get("create_draft"):
                    # 新建草稿：走 1688 自己的类目选择页，拿到一张空白的发布表单。
                    # 这一页是刚刚打开的，**不需要也不应该 reload** ——
                    # reload 的意义是"丢掉上一次运行留下的 DOM 状态、回到服务端保存的那份"，
                    # 而这里还没有"服务端保存的那份"。
                    driver.open_new_product(
                        plan.get("product_type") or "", plan.get("platform_category") or "")
                    self._step_create_draft(driver, plan, steps, evidence_dir, receipt)
                else:
                    driver.attach(plan["draft_id"])
                    # 先把草稿页重载一次：执行器要在"服务端保存的内容"上工作，而不是上一次运行
                    # 留下的 DOM 状态。实测同一标签页反复操作后，图片弹层里的上传器会失效
                    # （推文件毫无反应），而重载页面即可恢复——代价是这一页上未保存的手工改动会丢。
                    driver.reload()
                self._step_read_page(driver, plan, steps, evidence_dir, receipt)
                self._step_title(driver, plan, steps)
                self._step_main_image(driver, plan, steps, evidence_dir, receipt)
                self._step_detail_images(driver, plan, steps, evidence_dir, receipt)
                self._step_category_attributes(driver, plan, steps, evidence_dir, receipt)
                self._step_sku(driver, effective, steps)
                self._step_delivery_time(driver, effective, steps)
                self._step_dimensions(driver, effective, steps)
                self._step_compare(driver, plan, steps, evidence_dir, receipt)
                self._step_save(driver, payload, steps, evidence_dir, receipt, owner_id)
                self._step_publish(driver, payload, steps, evidence_dir, receipt)
            except RiskControlDetected as risk:
                self._absorb_risk_control(driver, risk, steps, evidence_dir, receipt)
            except BrowserDriverError as error:
                failure = str(error)
            except Exception as error:  # noqa: BLE001 - report, never crash the worker
                failure = f"未预期的执行错误：{error}"

            if failure:
                for step in steps.values():
                    if step["status"] == "pending":
                        step["status"], step["detail"] = "blocked", failure
                receipt["status"] = "FAILED"
                receipt["message"] = f"执行中止：{failure}"
            elif receipt.get("risk_control"):
                # 风控已经定成 NEEDS_HUMAN 了，这里**一个字都不能改**。
                # 不特判的话，下面那条"有 blocked 就是 PARTIAL"会把它盖掉 ——
                # 于是回执又回到"可以再跑一次"的语义，整件事就白做了（实测踩过）。
                pass
            else:
                statuses = [step["status"] for step in steps.values()]
                if "failed" in statuses:
                    receipt["status"] = "FAILED"
                    receipt["message"] = "存在未通过的步骤，请核对详情"
                elif "blocked" in statuses:
                    receipt["status"] = "PARTIAL"
                    receipt["message"] = "可执行的步骤已完成，其余需要人工处理"
                else:
                    receipt["status"] = "PASSED"
                    receipt["message"] = "填写与读回一致；未执行发布"
            receipt["manual_checklist"] = build_manual_checklist(
                receipt.get("page_errors") or [], list(steps.values())
            )
            if receipt.get("risk_control"):
                # 被风控拦下时，清单第一条必须是"接管浏览器"——人照着清单做事，
                # 这一条排在最后等于没写。`state` 沿用 executor_blocked：
                # 执行器确实被挡在这里了，别为它新造一个前端不认识的取值。
                receipt["manual_checklist"].insert(0, {
                    "key": "risk_control_handover",
                    "label": "接管浏览器完成验证",
                    "reason": "平台的风控/登录拦截只能由人来过，执行器不会替你去过",
                    "required_before_publish": True,
                    "state": "executor_blocked",
                    "detail": (f"{receipt['risk_control']['kind']}："
                               f"{receipt['risk_control']['detail']}"),
                })
            self.ledger.update(owner_id, run_id, receipt)
            # **关的是 CDP 连接，不是标签页。** 两件事要分清：
            # 执行器从不调用 `Target.closeTarget`（整个 drivers.py 里一次都没有），
            # 所以标签页会留在浏览器里 —— 这正是"风控中止后人工接管"要的现场。
            # 谁要是哪天顺手在这里补一句关标签页，就等于把人接管的现场也关掉了。
            driver.close()

    def _absorb_risk_control(self, driver, risk: RiskControlDetected, steps: dict,
                             evidence_dir: Path, receipt: dict) -> None:
        """把一次风控拦截落成回执 —— 这里每一句措辞都是有用的。

        三件事必须同时做到，少一件就白做：

        1. **状态不能是 `FAILED`。** `FAILED` 是"这次没成，再试一次"的语义，
           而重跑正是这里最不能做的事：风控按频率加码，重跑等于自己把强度往上推。
           所以单独一个 `NEEDS_HUMAN`。
        2. **措辞要拦住"重跑"这个动作。** 人看到失败的默认反应就是重试，
           必须在回执正文里明说。
        3. **现场要留着。** 截图先存（后面 `driver.close()` 只关连接、不关页），
           并把接管路径直接写进回执 —— 不然人只知道"被拦了"，不知道从哪进去。
        """
        state = risk.state or {}
        # 先截图再说话：这是报告 A10 要的"异常场景记录"。
        self._shot(driver, evidence_dir, "99-风控拦截", receipt)
        for step in steps.values():
            if step["status"] == "pending":
                step["status"] = "blocked"
                step["detail"] = f"被平台拦下（{risk.kind}），未执行；请人工接管后再决定"
        receipt["status"] = "NEEDS_HUMAN"
        receipt["message"] = (
            f"被平台拦下：{risk.kind}。**请不要重跑** —— 重跑会再次冲击风控，"
            f"风控是按频率加码的。请先从浏览器接管，处理完之后再决定要不要重跑。"
        )
        receipt["risk_control"] = {
            "kind": risk.kind,
            "detail": risk.detail,
            "url": state.get("href"),
            "page_title": state.get("title"),
            "matched_markers": state.get("markers") or [],
            "matched_text": state.get("hints") or [],
            # 可疑浮层的快照：只作证据，不作判据（见 drivers.RISK_PROBE 的说明）。
            # 第一次真遇到风控时，就靠它把猜测的签名换成确定签名。
            "overlay": state.get("overlay"),
            "handover": (
                "标签页已保留在浏览器里。在能看见这台机器屏幕的地方接管："
                "ssh -L 5900:127.0.0.1:5900 <用户>@<服务器> 后，用 VNC 客户端连 "
                "127.0.0.1:5900，即可看到真实画面并自己完成验证。"
                "执行器不会自动重跑，也不会替你过验证。"
            ),
        }

    def _shot(self, driver, evidence_dir: Path, name: str, receipt: dict) -> None:
        if driver.screenshot(evidence_dir / f"{name}.png"):
            names = receipt.setdefault("evidence", [])
            if f"{name}.png" not in names:
                names.append(f"{name}.png")

    def _step_create_draft(self, driver, plan: dict, steps: dict, evidence_dir: Path,
                           receipt: dict) -> None:
        """新建草稿这一步本身没有"写"的动作 —— 它的产出是"页面上有了一张能写的表单"。

        所以判据只能是页面事实：类目、商品类型、表单控件都在。草稿号此刻还不存在，
        它在保存那一步才会由平台分配（见 `_step_save`）。
        """
        step = steps.get("create_draft")
        if step is None or step["status"] != "pending":
            return
        facts = driver.facts() or {}
        page_category = str(facts.get("category_name") or "")
        step["status"] = "passed"
        step["detail"] = (
            f"已在「{plan.get('product_type')}」下打开 {plan.get('platform_category')} 的发布表单"
            f"（页面显示：{page_category or '未读到'}）；草稿号等保存时由平台分配")
        receipt["created_draft"] = {
            "product_type": plan.get("product_type"),
            "platform_category": plan.get("platform_category"),
            "page_category": page_category or None,
        }
        self._shot(driver, evidence_dir, "00-新建草稿表单", receipt)

    def _step_read_page(self, driver, plan: dict, steps: dict, evidence_dir: Path, receipt: dict) -> None:
        step = steps.get("read_page")
        if step is None or step["status"] != "pending":
            return
        facts = driver.facts()
        page_id = facts.get("category_id")
        page_name = facts.get("category_name")
        plan_id = plan.get("category_id")
        plan_name = plan.get("category_name")
        detail = (f"草稿 {facts.get('draft_id')}，页面状态 {facts.get('ready')}"
                  f"，页面类目 {page_name or page_id or '未读到'}")
        # 类目核对要能区分三件事：读到了并且一致 / 读到了但不一致 / 根本读不到。
        # 把"读不到"报成 passed 会让这条证据变成空话。
        if page_id and plan_id and page_id != plan_id:
            step["status"] = "warn"
            step["detail"] = f"{detail}；与资料记录的类目编号 {plan_id} 不一致"
        elif page_name and plan_name and _category_key(page_name) != _category_key(plan_name):
            step["status"] = "warn"
            step["detail"] = f"{detail}；与资料记录的类目路径 {plan_name} 不一致"
        elif page_id or page_name:
            step["status"] = "passed"
            matched = []
            if page_id and plan_id:
                matched.append(f"类目编号与资料一致（{page_id}）")
            if page_name and plan_name:
                matched.append("类目路径与资料一致")
            step["detail"] = f"{detail}；{'；'.join(matched) or '资料侧未记录类目，仅记录页面实读值'}"
        else:
            step["status"] = "warn"
            step["detail"] = f"{detail}；页面既没有类目编号也没有类目路径，本次未核对类目"
        receipt["browser_executed"] = True
        receipt["page_category"] = {"id": page_id, "name": page_name}
        self._shot(driver, evidence_dir, "01-页面已读取", receipt)

    def _step_title(self, driver, plan: dict, steps: dict) -> None:
        step = steps.get("title")
        if step is None or step["status"] != "pending":
            return
        title = plan.get("title")
        if not title:
            step["status"], step["detail"] = "skipped", "未提供标题，未修改"
            return
        current = driver.read_title()
        if current == title:
            step["status"], step["detail"] = "passed", f"标题已是目标值（{len(title)} 字），未重复写入"
            return
        readback = driver.write_title(title)
        matched, detail = title_matches(title, readback)
        step["status"], step["detail"] = ("passed" if matched else "failed"), detail

    def _step_main_image(self, driver, plan: dict, steps: dict, evidence_dir: Path, receipt: dict) -> None:
        step = steps.get("main_image")
        if step is None or step["status"] != "pending":
            return
        items = plan.get("main_images") or []
        if not items:
            step["status"], step["detail"] = "blocked", "没有可用的本地主图文件"
            return
        mismatched = [item for item in items
                      if item.get("sha256") and _sha256(Path(item["path"])) != item["sha256"]]
        if mismatched:
            step["status"], step["detail"] = "blocked", "本地主图哈希与资料记录不一致，拒绝上传"
            return
        result = driver.upload_main_images(
            [Path(item["path"]) for item in items],
            replace=plan.get("main_image_mode") == "replace",
        )
        step["status"] = result.get("status", "passed")
        step["detail"] = result.get("detail")
        removed = result.get("removed_urls") or []
        if removed:
            # 被删掉的那些图：留进回执，否则替换完就再也说不清删了什么。
            # 文案由这里统一拼，驱动只报事实（换驱动也不会丢掉这句话）。
            receipt["replaced_main_image_url"] = removed[0]
            receipt["removed_main_image_urls"] = removed
            step["detail"] = (f"{step['detail'] or '主图已处理'}"
                              f"（已替换草稿原有的 {len(removed)} 张主图）")
        receipt["main_images"] = {
            "requested": len(items),
            "uploaded": result.get("uploaded"),
            "mode": plan.get("main_image_mode"),
        }
        self._shot(driver, evidence_dir, "02-主图处理完成", receipt)

    def _step_detail_images(self, driver, plan: dict, steps: dict,
                            evidence_dir: Path, receipt: dict) -> None:
        step = steps.get("detail_image")
        if step is None or step["status"] != "pending":
            return
        items = plan.get("detail_images") or []
        if not items:
            # 大多数资料根本没有详情图素材。这不是失败，但也不能报成"已上传" ——
            # 报 skipped 让回执说清"这一步没做过什么"。
            step["status"] = "skipped"
            step["detail"] = "资料里没有详情图素材（media 中 role=detail 为空），本次未处理详情页"
            return
        # 哈希对不上说明文件被换过：宁可不传，也不要往详情区插一组来源不明的图。
        mismatched = [item for item in items
                      if item.get("sha256") and _sha256(Path(item["path"])) != item["sha256"]]
        if mismatched:
            step["status"] = "blocked"
            step["detail"] = f"{len(mismatched)} 个详情图文件的哈希与资料记录不一致，拒绝上传"
            return
        result = driver.upload_detail_images(
            [Path(item["path"]) for item in items],
            mode=plan.get("detail_image_mode") or "keep",
        )
        step["status"] = result.get("status", "passed")
        step["detail"] = result.get("detail")
        # 详情区图数前后变化写进回执：详情内容一旦插进去，平台侧没有"撤销"。
        receipt["detail_images"] = {
            "mode": plan.get("detail_image_mode"),
            "requested": len(items),
            "inserted": result.get("uploaded"),
            "before_image_count": (result.get("before") or {}).get("image_count"),
            "after_image_count": (result.get("after") or {}).get("image_count"),
            "batches": result.get("chunks"),
        }
        self._shot(driver, evidence_dir, "02b-详情图处理完成", receipt)

    def _step_category_attributes(self, driver, plan: dict, steps: dict,
                                  evidence_dir: Path, receipt: dict) -> None:
        step = steps.get("category_attributes")
        if step is None or step["status"] != "pending":
            return
        items = plan.get("category_attributes") or []
        if not items:
            # 没有给出值就不猜。属性影响搜索召回（买家按属性筛不筛得到你），
            # 但平台并不强制，所以这里记 blocked 而不是 failed。
            step["status"] = "blocked"
            step["detail"] = ("未提供类目属性值，保留人工填写"
                              "（属性参与搜索召回，建议把常用类的值写进计划）")
            return
        result = driver.write_category_attributes(items)
        step["status"] = result.get("status", "passed")
        step["detail"] = result.get("detail")
        # 模板里没抄到可选值、平台又不允许自由输入的那些属性，"平台认不认"在写之前
        # 判断不了。这件事要说出来 —— 否则回执看起来像"全部校验通过"。
        unverifiable = [item.get("name") for item in items
                        if not item.get("options_known") and not item.get("free_input")]
        if unverifiable:
            step["detail"] = (f"{step['detail'] or ''}；"
                              f"注意：{ '、'.join(str(n) for n in unverifiable) } 的可选值"
                              f"模板里还没抄全，只能以页面读回为准")
        receipt["category_attributes"] = {
            "template": plan.get("category_template"),
            "attempted": len(items),
            "written": result.get("written") or [],
            "unchanged": result.get("unchanged") or [],
            "problems": result.get("problems") or [],
            "unverifiable": unverifiable,
            # 这次在实际要写的那张页面上看到的属性清单。有它才能回答
            # "为什么这条写不进去"（很常见的原因是那张表单压根没这一项），
            # 也是将来"按表单落模板"的原料。驱动报的是事实，这里原样留档。
            "catalog_observed": result.get("catalog_observed") or [],
        }
        self._shot(driver, evidence_dir, "02c-类目属性处理完成", receipt)

    def _step_sku(self, driver, mapping: FieldMapping, steps: dict) -> None:
        step = steps.get("single_sku")
        if step is None or step["status"] != "pending":
            return
        # 价格阶梯优先：数量和价格是绑在一起的（"1000 件 2.80 / 5000 件 2.20"），
        # 而工业品类目那张表单**根本没有「可售数量」这一栏**，只有这张阶梯表。
        tiers = [tier.model_dump() for tier in (mapping.price_tiers or [])]
        if tiers:
            try:
                result = driver.write_price_ladder(tiers)
                step["status"] = result.get("status", "passed")
                step["detail"] = result.get("detail")
                return
            except FormFieldMissing:
                # 这张表单没有阶梯表（消费品那张是「单价 + 可售数量」）。
                # 不当作失败：继续往下走老写法，让页面事实决定用哪套。
                pass
        try:
            result = driver.write_sku(mapping)
        except FormFieldMissing as error:
            # "这张表单没这个字段"不等于"执行失败"：草稿没坏，别的步骤也照常。
            # 记 blocked，让人知道要么人工补、要么这个商品不该用这套表单。
            step["status"], step["detail"] = "blocked", f"{error}，需要人工填"
            return
        step["status"] = result.get("status", "passed")
        step["detail"] = result.get("detail")

    def _step_delivery_time(self, driver, mapping: FieldMapping, steps: dict) -> None:
        """写「买家保障发货时间」。只在调用方给了值时才成为一步（见 ordered_steps）。

        值不可能来自模型或素材：契约层已经把它限制在平台白名单里，而**给不给值
        是人的决定** —— 这是商家对买家的承诺。执行器只负责把它准确落上去、再读回。
        """
        step = steps.get("delivery_time")
        if step is None or step["status"] != "pending":
            return
        value = mapping.delivery_time
        if not value:
            step["status"], step["detail"] = "skipped", "未提供发货时间"
            return
        try:
            result = driver.write_delivery_time(value)
        except FormFieldMissing as error:
            # 这张表单没有发货时间表 —— 是"表单不匹配"，不是执行失败。
            step["status"], step["detail"] = "blocked", f"{error}，需要人工填"
            return
        step["status"] = result.get("status", "passed")
        step["detail"] = result.get("detail")

    def _step_dimensions(self, driver, mapping: FieldMapping, steps: dict) -> None:
        step = steps.get("dimensions")
        if step is None or step["status"] != "pending":
            return
        try:
            result = driver.write_dimensions(mapping)
        except FormFieldMissing as error:
            step["status"], step["detail"] = "blocked", f"{error}，需要人工填"
            return
        step["status"] = result.get("status", "passed")
        step["detail"] = result.get("detail")

    def _step_compare(self, driver, plan: dict, steps: dict, evidence_dir: Path, receipt: dict) -> None:
        step = steps.get("compare")
        if step is None or step["status"] != "pending":
            return
        fields = driver.read_fields()
        receipt["readback"] = fields
        mapping = plan.get("mapping") or {}
        differences: list[str] = []
        title = plan.get("title")
        if title:
            matched, detail = title_matches(title, fields.get("title"))
            if not matched:
                differences.append(detail)
        if mapping.get("color_spec") and fields.get("color_spec") != mapping["color_spec"]:
            differences.append(f"颜色规格读回为 {fields.get('color_spec')!r}")
        if mapping.get("height_spec") and fields.get("height_spec") != mapping["height_spec"]:
            differences.append(f"高度规格读回为 {fields.get('height_spec')!r}")
        sku = fields.get("sku_inputs") or []
        # 「可售数量」只在**消费品那张表单**上存在（单价 + 可售数量两栏）。
        # 工业品类目这张用的是价格阶梯，页面上那个位置读到的是别的东西
        # （实测读回 `['1', '库存上限', '']`，第 0 项是阶梯里的「购买数量」）。
        # 所以写过阶梯时就不能再比这一项 —— 拿一个语义不同的框去比，
        # 结果是每次运行都稳定报一条假差异，而"永远在报警的证据"等于没有证据。
        tiers = (mapping.get("price_tiers") or [])
        if (mapping.get("stock") is not None and not tiers and sku
                and str(sku[0]) != str(mapping["stock"])):
            differences.append(f"可售数量读回为 {sku[0]!r}")
        # 价格阶梯独立复核一次：写的时候已经逐个读回过，但"逐项比对"这一步的意义就是
        # 换一个时刻、不依赖写入过程的读数再看一遍。平台的数值归一（2.80 → 2.8）
        # 走十进制比较，不当成差异。
        if tiers:
            ladder = driver.read_price_ladder() or []
            receipt["price_ladder_readback"] = ladder
            for index, tier in enumerate(tiers):
                row = ladder[index] if index < len(ladder) else []
                for column, expected, label in ((0, str(tier["quantity"]), "购买数量"),
                                                (1, str(tier["price"]), "单价")):
                    actual = row[column] if column < len(row) else None
                    if not values_equal(expected, actual):
                        differences.append(
                            f"第 {index + 1} 档{label}读回为 {actual!r}，与 {expected!r} 不一致")
        dims = fields.get("dimension_inputs") or []
        if mapping.get("weight_g") is not None and dims and str(dims[-1]) != str(mapping["weight_g"]):
            differences.append(f"重量读回为 {dims[-1]!r}")
        step["status"] = "failed" if differences else "passed"
        step["detail"] = "；".join(differences) if differences else "页面读回与写入一致"
        receipt["page_errors"] = fields.get("errors") or []
        self._shot(driver, evidence_dir, "03-逐项比对", receipt)

    def _step_save(self, driver, payload: BrowserRunInput, steps: dict,
                   evidence_dir: Path, receipt: dict, owner_id: str = "") -> None:
        step = steps.get("save_draft")
        if step is None or step["status"] != "pending":
            return
        if not payload.save_draft:
            step["status"], step["detail"] = "skipped", "未请求保存：表单已填好，停在人工保存前"
            return
        if not payload.acknowledge_no_publish:
            step["status"], step["detail"] = "blocked", "保存草稿需要先确认本流程不会发布商品"
            return
        result = driver.save_draft()
        step["status"] = result.get("status", "passed")
        step["detail"] = result.get("detail")
        receipt["platform_saved"] = step["status"] == "passed"
        receipt["draft_id"] = result.get("draft_id") or receipt.get("draft_id")
        # 新建草稿：草稿号是保存那一刻平台分配的，所以只有到这里才拿得到。
        # 拿不到就如实说 —— 后续要在这个草稿上继续做（补发货信息、复查、发布），
        # 没有编号就等于这条链断在这里，不能让它悄悄过去。
        if payload.create_draft and step["status"] == "passed":
            created = result.get("draft_id") or driver.current_draft_id()
            if created:
                receipt["created_draft_id"] = created
                receipt["draft_id"] = created
                step["detail"] = f"{step['detail'] or '已保存'}；新草稿编号 {created}"
                # 立刻把草稿号记回资料任务：不回填的话，这条草稿在界面上就找不回来了 ——
                # 平台没有"列出我的草稿"，人只能回 1688 后台翻（这正是用户抱怨的那件事）。
                # 回填失败不能把一次成功的运行判成失败：草稿是真的建好了，
                # 所以只记进回执，让人知道"这条任务还没挂上草稿号，需要手工补"。
                bound, note = self._bind_created_draft(owner_id, payload, created)
                receipt["draft_bound_to_task"] = bound
                if note:
                    step["detail"] = f"{step['detail']}；{note}"
            else:
                step["status"] = "warn"
                step["detail"] = (
                    f"{step['detail'] or '已保存'}；但页面地址里没有出现草稿编号，"
                    f"请到草稿箱核对这条草稿是否真的建好了")
        self._shot(driver, evidence_dir, "04-保存草稿后", receipt)

    def _bind_created_draft(self, owner_id: str, payload: BrowserRunInput,
                            draft_id: str) -> tuple[bool, str]:
        """把新建出来的草稿号记到资料任务上。返回 (是否成功, 要写进步骤详情的话)。"""
        offline_task_id = payload.task_id
        if not offline_task_id:
            return False, "这次运行没有绑定资料任务，草稿编号无法自动记账，请手工留存"
        if self._draft_binder is None:
            return False, "本机没有接上资料任务回填，草稿编号请手工留存"
        try:
            self._draft_binder(owner_id, offline_task_id, draft_id)
        except Exception as error:  # noqa: BLE001 - 回填失败不该推翻一次成功的运行
            return False, f"草稿编号没能记回资料任务（{error}），请手工补上"
        return True, "已把草稿编号记回资料任务，下次直接写这一条"

    def _step_publish(self, driver, payload: BrowserRunInput, steps: dict,
                      evidence_dir: Path, receipt: dict) -> None:
        """发布。整个执行器里唯一不可逆的一步，所以守卫最重。"""
        step = steps.get("publish")
        if step is None or step["status"] != "pending":
            return
        if not payload.publish:
            step["status"], step["detail"] = "skipped", "未请求发布：发布是单独开关，默认关闭"
            return
        if not payload.acknowledge_publish:
            step["status"], step["detail"] = "blocked", "发布是不可逆动作，需要单独确认"
            return
        # 表单内容只要有一项没通过就绝不发布。写错草稿改一下就行，
        # 发出去是客户直接看到的 —— 这是这一步最要紧的一条。
        failed = [name for name, item in steps.items()
                  if item["status"] == "failed" and name != "publish"]
        if failed:
            labels = [steps[name].get("label") or name for name in failed]
            step["status"] = "blocked"
            step["detail"] = f"以下步骤未通过，已取消发布：{'、'.join(labels)}"
            return
        result = driver.publish_listing()
        step["status"] = result.get("status", "passed")
        step["detail"] = result.get("detail")
        # `published` 只在平台给出明确证据时才为 True。没有证据就宁可留 False，
        # 否则回执会变成一个"看起来发过了"的假记录。
        receipt["published"] = bool(result.get("published"))
        if result.get("page_errors"):
            receipt["page_errors"] = list(result["page_errors"])
        self._shot(driver, evidence_dir, "05-发布之后", receipt)
