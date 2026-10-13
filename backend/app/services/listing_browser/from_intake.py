"""把「文件夹解析结果」翻译成执行器能吃的输入。

上游是 `folder_intake`：用户丢一个文件夹进来，它读出若干**上架候选**
（一个候选 = 一个品类 + 若干套主图 + 可能挂着的详情页连屏）。

下游是 `listing_browser`：它只认一份写得很死的契约 —— 标题、主图、详情图、
字段映射、类目属性，每一项都必须**有人给过值**，缺了就不写。

这个模块就是两者之间那道翻译。三条原则：

  1. **只搬运，不创作。** 图来自文件夹，属性来自类目模板，起订量来自参数表。
     标题、价格、库存、件重尺这些"平台要、但文件夹里没有"的东西，一律列成待办
     交给人 —— 不猜，也不用模板糊一个看起来像那么回事的标题出来。
  2. **有争议的带出来，不替人拍板。** 候选自带的 questions（品类口径、多套主图…）
     原样进确认单；多套主图时**必须**指定用哪一套，不能默认第一套。
  3. **产出两张东西**：`input`（执行器吃的）和 `sheet`（给人看的确认单）。
     确认单里每一格都能说出"这个值是从哪来的"。

共用素材（比如所有彩盒共用的那套通用详情页）**不会被自动挂上**，
而是放进 `offers` 让人决定要不要用 —— 目录名里写着"使用时需更换产品信息处对应主图"，
那种图直接上架是要出事的。要用必须**显式传 `detail_images`**（人工看过并认了这个前提）。

同理，`main_image_order` 和 `category_hint` 都是"外部指定优先"的口子：
文件名排序在真实素材上会错（实测有两套）、关键词打分在参数表同分时会弃权，
这时人手上有权威清单，就让清单说话；但**匹配不上一律 blocked，不近似顶替**。
"""

from __future__ import annotations

from pathlib import Path

from app.services.folder_intake.models import (
    CONFIDENCE_EXACT,
    CategoryMatch,
    IntakePlan,
    ListingCandidate,
)
from app.services.folder_intake.semantics import strip_noise
from app.services.listing_browser.category_attributes import find_template, normalise
from app.services.listing_browser.contracts import BrowserRunInput

# 平台首张主图之外的其它主图槽位：一个商品能传 5 张。文件夹里一套正好 5 张。
MAX_MAIN_IMAGES = 5


class IntakeBridgeError(RuntimeError):
    pass


def find_candidate(plan: IntakePlan, candidate_key: str) -> ListingCandidate:
    for candidate in plan.candidates:
        if candidate.key == candidate_key:
            return candidate
    available = "、".join(item.key for item in plan.candidates) or "（没有候选）"
    raise IntakeBridgeError(f"没有编号为 {candidate_key!r} 的候选；现有候选：{available}")


def _absolute(root: str, relative: str) -> str:
    return str((Path(root) / relative).resolve())


def _main_images(candidate: ListingCandidate, root: str, index: int) -> list[str]:
    group = candidate.main_sets[index]
    return [_absolute(root, image.relative_path) for image in group.images]


def _detail_images(candidate: ListingCandidate, root: str) -> list[str]:
    paths: list[str] = []
    for group in candidate.detail_groups:
        paths.extend(_absolute(root, image.relative_path) for image in group.images)
    return paths


def derive_attributes(candidate: ListingCandidate,
                      platform_category: str | None = None) -> tuple[dict[str, str], list[str]]:
    """参数表里的工艺/材质 → 平台属性值。

    参数表是"业务事实"，类目属性是"平台字段"，两边用词不一样，所以这个映射
    **只在能对上平台选项时才成立**，对不上就丢掉并说明原因 —— 硬填一个平台不认的值
    比不填更糟（买家按属性筛的时候搜不到）。

    `platform_category` 要的是**平台上的类目路径**（如 `包装 > 纸类包装容器 > 纸盒`），
    不是参数表里的品类名。两者不是一回事：参数表写「3C数码类包装盒」，
    而平台上它在「纸盒」这个类目里 —— 拿业务名去匹配模板永远匹配不上（实测踩过）。
    """
    template = None
    if platform_category:
        template = find_template(platform_category)
    if template is None:
        # 没给平台类目时，用参数表那一行的品类名碰一下运气；碰不上就直说要什么。
        template = find_template(_category_name(candidate))
    notes: list[str] = []
    if template is None:
        notes.append(
            "指定平台类目（例如「包装 > 纸类包装容器 > 纸盒」）之后才能自动填类目属性；"
            "参数表里的品类名和平台类目不是一回事")
        return {}, notes

    index = {normalise(item.get("name")): item for item in (template.get("attributes") or [])}
    derived: dict[str, str] = {}

    # 工艺：平台这条属性只能选一个值，所以取第一个能对上的
    craft_attr = index.get("工艺")
    crafts = [craft for craft in candidate.crafts if craft]
    if crafts and craft_attr is None:
        notes.append("这个类目的模板里没有「工艺」这一项，参数表的工艺没有用上")
    elif crafts:
        allowed = {normalise(option): str(option) for option in (craft_attr.get("options") or [])}
        matched = [allowed[normalise(craft)] for craft in crafts if normalise(craft) in allowed]
        if matched:
            derived["工艺"] = matched[0]
            if len(matched) > 1:
                notes.append(
                    f"参数表列了 {len(crafts)} 项工艺（{'、'.join(crafts)}），"
                    f"平台这条属性只能选一个，先填了「{matched[0]}」，其余请你自己决定"
                )
        else:
            notes.append(
                f"参数表的工艺（{'、'.join(crafts)}）在平台的「工艺」选项里对不上，没有自动填"
            )

    # 材质：参数表里常写「根据需求定制」这类不是平台值的描述，所以也要过滤
    material_attr = index.get("材质")
    material = (candidate.match.row.material if candidate.match.row else "") or ""
    if material and material_attr is not None:
        allowed = {normalise(option): str(option) for option in (material_attr.get("options") or [])}
        if normalise(material) in allowed:
            derived["材质"] = allowed[normalise(material)]
        else:
            notes.append(f"参数表写的是「{material}」，不是平台「材质」的可选值，没有自动填")
    return derived, notes


def _missing_required_attributes(attributes: dict[str, str],
                                 platform_category: str | None,
                                 candidate: ListingCandidate) -> list[str]:
    """模板里标了必填、但这次没有值的类目属性名。

    只读模板的 `required` 标记 —— 那是从真实发布页上抄下来的，是平台的口径。
    **不做任何推测**：模板没标必填就不列（列了会变成"狼来了"，人会开始无视它）。
    """
    if not attributes:
        present: set[str] = set()
    else:
        present = {normalise(name) for name in attributes}
    template = None
    if platform_category:
        template = find_template(platform_category)
    if template is None:
        template = find_template(_category_name(candidate))
    if template is None:
        return []
    missing = []
    for attribute in template.get("attributes") or []:
        if not attribute.get("required"):
            continue
        name = str(attribute.get("name") or "")
        if normalise(name) and normalise(name) not in present:
            missing.append(name)
    return missing


def _category_name(candidate: ListingCandidate) -> str:
    """候选最终定下来的品类名 —— 用参数表那一行的名字，模板按末级类目名匹配。"""
    if candidate.match.row is not None:
        return candidate.match.row.name
    return strip_noise(candidate.display_name)


def build_draft_request(
    plan: IntakePlan,
    candidate_key: str,
    *,
    request_id: str,
    draft_id: str | None = None,
    title: str | None = None,
    price: str | None = None,
    stock: int | None = None,
    dimensions: dict | None = None,
    category_attributes: dict | None = None,
    platform_category: str | None = None,
    create_draft: bool = False,
    product_type: str | None = None,
    price_tiers: list[dict] | None = None,
    main_set_index: int | None = None,
    main_image_order: list[str] | None = None,
    category_hint: str | None = None,
    detail_mode: str = "keep",
    detail_images: list[str] | None = None,
    publish: bool = False,
) -> dict:
    """把一个候选商品变成「执行器输入 + 一张确认单」。

    缺什么就如实说缺什么：`blocked` 是"不补齐就跑不动"，`asks` 是"执行前必须有人给值"。
    两样都不阻止你看到这份方案 —— 先看，再决定。
    """
    candidate = find_candidate(plan, candidate_key)
    root = plan.root
    blocked: list[str] = []
    asks: list[str] = []
    notes: list[str] = list(candidate.notes)

    # ---- 品类：**外部指定时以指定的为准**。
    # 为什么要这个口子：自动匹配是靠"关键词打分"，参数表里几行同分时它必须弃权
    # （这是对的 —— 硬挑一个就是在猜）。但人手里可能有一份更权威的清单，
    # 上面写着这一项属于哪个品类。这时该听人的，而不是卡住。
    # 只认**与参数表完全同名**的行：近似匹配会悄悄换掉另一行，那比弃权更危险。
    if category_hint:
        wanted = category_hint.strip()
        hits = [row for row in plan.categories if (row.name or "").strip() == wanted]
        if len(hits) == 1:
            before = candidate.match.row.name if candidate.match.row else "（没定下来）"
            candidate.match = CategoryMatch(
                row=hits[0], confidence=CONFIDENCE_EXACT,
                reason=f"品类由外部清单指定：「{wanted}」与参数表第 {hits[0].row_number} 行完全同名",
                label_used=wanted, score=100)
            notes.append(
                f"品类按外部清单指定为「{wanted}」"
                + (f"，覆盖了自动匹配的「{before}」" if before != wanted else "（与自动匹配一致）"))
        elif not hits:
            blocked.append(
                f"指定的品类「{wanted}」在参数表里找不到完全同名的行 —— "
                f"不按近似匹配挑，请核对清单里这一格的写法")
        else:
            blocked.append(f"指定的品类「{wanted}」在参数表里有 {len(hits)} 行同名，无法确定用哪行")

    # ---- 主图：多套时必须指定，不默认第一套
    main_images: list[str] = []
    if not candidate.main_sets:
        blocked.append(f"「{candidate.display_name}」没有主图素材，上不了架")
    elif main_set_index is None:
        if len(candidate.main_sets) > 1:
            folders = "、".join(f"{index + 1}. {group.folder.rsplit('/', 1)[-1]}"
                               for index, group in enumerate(candidate.main_sets))
            blocked.append(
                f"「{candidate.display_name}」有 {len(candidate.main_sets)} 套备选主图，"
                f"必须指定用哪一套（{folders}），或者每套各开一个链接")
        else:
            main_set_index = 0
    if main_set_index is not None and candidate.main_sets:
        if not 0 <= main_set_index < len(candidate.main_sets):
            blocked.append(f"主图套号 {main_set_index} 超出范围（共 {len(candidate.main_sets)} 套）")
        else:
            group = candidate.main_sets[main_set_index]
            main_images = _main_images(candidate, root, main_set_index)
            notes.append(f"主图取第 {main_set_index + 1} 套（{group.folder}），共 {group.count} 张")

    # ---- 主图顺序：**显式指定时以指定的为准**。
    # 为什么需要这个口子：文件名排序在真实素材上会错。实测两套 ——
    #   `化妆品彩盒主图/1` 里叫 `主图01/主图05/主图02/主图03/主图4`，
    #   按名字排出来是 01,05,02,03,4；而人工定的顺序是 01,02,03,4,05。
    #   `食品类包装彩盒/2` 里是 `主图03-1/03-02/03-3/03-4/03-05`，
    #   按名字排是 02,05,1,3,4；人工定的是 1,02,3,4,05。
    # 首图决定搜索结果里的展示位，排错的代价不是"顺序不好看"，是**展示错图**。
    # 找不到的名字一律 blocked，不静默丢掉、也不按"差不多"猜。
    if main_image_order and main_images:
        wanted = [str(name).strip() for name in main_image_order if str(name).strip()]
        by_name = {Path(path).name: path for path in main_images}
        missing = [name for name in wanted if name not in by_name]
        if missing:
            blocked.append(
                f"指定的主图顺序里有 {len(missing)} 个文件不在这套素材里：{'、'.join(missing)}")
        else:
            rest = [path for path in main_images if Path(path).name not in set(wanted)]
            main_images = [by_name[name] for name in wanted] + rest
            natural = [Path(path).name for path in _main_images(candidate, root, main_set_index)]
            notes.append(
                f"主图顺序**按外部清单指定**（{'与文件名排序一致' if [Path(p).name for p in main_images] == natural else '已覆盖文件名排序'}）"
                + (f"，另有 {len(rest)} 张未在清单里、接在后面" if rest else ""))

    # ---- 详情图：候选自己挂着的优先；没有就看看共用的那套，但**不自动用**
    attached = _detail_images(candidate, root)
    if detail_images is not None:
        chosen_details = [str(Path(path).resolve()) for path in detail_images]
    else:
        chosen_details = attached
    offers: list[str] = []
    if not chosen_details:
        for group in plan.loose_groups:
            if group.role != "detail":
                continue
            offers.append(
                f"{group.folder}（{group.count} 张）—— 这套详情页没有挂给任何品类，"
                f"要用它请显式指定")
        if offers:
            notes.append(f"「{candidate.display_name}」没有专属详情页；有一份共用的可选，见下方")
        else:
            asks.append(f"「{candidate.display_name}」没有详情页素材，上架前需要确认要不要详情页")

    # ---- 品类：没定下来就没法上（起订量、属性都跟着它走）
    if candidate.match.row is None:
        blocked.append(
            f"「{candidate.display_name}」的品类没定下来（{candidate.match.reason}），"
            f"品类决定起订量和属性，必须先指定")

    # ---- 类目属性：能从参数表对上的先带上，其余交给人
    derived, attribute_notes = derive_attributes(candidate, platform_category)
    notes.extend(attribute_notes)
    attributes = {**derived, **(category_attributes or {})}
    if not attributes:
        asks.append("类目属性没有可自动填的值（属性影响搜索召回，建议填上工艺、层数等）")
    # 模板里标了「必填」但这次没给值的属性，必须**现在**就说出来。
    # 不说的话它会一直沉默到保存那一步，由平台甩一句"以下 * 属性为必填项"——
    # 那时候人只知道"有必填没填"，不知道是哪几条，也不知道去哪找。
    # 这类必填是发布时的硬门槛，不是"建议填上"。
    missing_required = _missing_required_attributes(attributes, platform_category, candidate)
    if missing_required:
        asks.append(
            "以下类目属性在平台上是**必填**，本次没有值，发布前必须给："
            + "、".join(missing_required))

    # ---- 平台要、文件夹里没有的东西：一律问人，不猜
    if not title:
        hint = f"品类：{_category_name(candidate)}"
        if candidate.minimum_order:
            hint += f"；起订量 {candidate.minimum_order}"
        if candidate.crafts:
            hint += f"；工艺：{'、'.join(candidate.crafts)}"
        asks.append(f"商品标题需要你给（{hint}）")
    if not price:
        # 参数表里那一列写的是"具体需根据材质、规格、工艺、数量来定价"这类描述，
        # 不是价格。千万别顺手当成单价填进去。
        asks.append("单价需要你给（参数表里的定价是一句面议性质的描述，不能当价格用）"
                    if (candidate.match.row and candidate.match.row.pricing)
                    else "单价需要你给")
    if stock is None:
        asks.append("可售数量需要你给")
    if not dimensions:
        asks.append("件重尺（长/宽/高/重量）需要你给")

    # ---- 价格阶梯：工业品类目的现货表单（纸包装在这里）**没有「可售数量」那一栏**，
    # 它的价格是一张「购买数量 → 单价」的表 —— 而那正是"1000 件起、量大价优"该表达的地方。
    # 所以只要知道单价，就顺手做成阶梯：数量取**参数表的起订量**（真实数据），
    # 而不是凭空定一个档位。多档由调用方显式给。
    tier_list: list[dict] = []
    if price_tiers:
        tier_list = [dict(item) for item in price_tiers]
        notes.append("价格阶梯按调用方给定的档位写入")
    elif price and create_draft and candidate.minimum_order:
        tier_list = [{"quantity": int(candidate.minimum_order), "price": price}]
        notes.append(
            f"价格做成单档阶梯：{candidate.minimum_order} 件 → {price}"
            f"（数量取自参数表的起订量；要给多档请显式提供 price_tiers）")

    if create_draft:
        # 新建草稿这条路上，草稿号本来就不该有 —— 它是保存那一刻平台分配的。
        # 但**类目和商品类型必须现在就有**：它们决定建在哪个类目下、平台渲染哪套表单，
        # 事后补不了（建错了只能删掉重建）。
        if not platform_category:
            blocked.append("要新建草稿，必须先定下平台类目（平台上的类目路径）")
        if not product_type:
            blocked.append(
                "要新建草稿，必须先定下商品类型（现货 / 加工定制）——"
                "它决定平台渲染哪一套发布表单，两套的必填项不一样")
        else:
            notes.append(f"将新建一个「{product_type}」草稿，类目 {platform_category}")
    elif not draft_id:
        blocked.append(
            "没有草稿编号：要写已有草稿就得给出草稿号，"
            "或者把 create_draft 打开、由执行器在店铺里新建一个草稿")

    # ---- 组装执行器输入，并**真的过一遍契约校验**：契约改了这里会立刻发现
    payload_kwargs: dict = {
        "request_id": request_id,
        "draft_id": draft_id,
        "create_draft": create_draft or None,
        "platform_category": platform_category if create_draft else None,
        "product_type": product_type if create_draft else None,
        "title": title,
        "main_image_paths": main_images or None,
        "detail_image_paths": chosen_details or None,
        "detail_image_mode": detail_mode,
        "category_attributes": attributes or None,
        "mapping": {
            "price": price,
            "stock": stock,
            "price_tiers": tier_list or None,
            **(dimensions or {}),
        },
        "save_draft": True,
        "acknowledge_no_publish": not publish,
        "publish": publish,
    }
    payload_kwargs["mapping"] = {
        key: value for key, value in payload_kwargs["mapping"].items() if value is not None
    }
    try:
        validated = BrowserRunInput(**{
            key: value for key, value in payload_kwargs.items() if value is not None
        })
    except ValueError as error:
        blocked.append(f"按现有信息组不出合法的执行请求：{error}")
        validated = None

    sheet = {
        "candidate": {
            "key": candidate.key,
            "display_name": candidate.display_name,
            "major": candidate.major,
            "category": _category_name(candidate),
            "platform_category": platform_category,
            "category_confidence": candidate.match.confidence,
            "minimum_order": candidate.minimum_order,
            "crafts": candidate.crafts,
        },
        "main_images": main_images,
        "main_set_index": main_set_index,
        "detail_images": chosen_details,
        "attributes": attributes,
        "asks": asks,
        "blocked": blocked,
        "notes": notes,
        "offers": offers,
        "questions": list(candidate.questions),
        "will_write": {
            "title": title,
            "price": price,
            "price_tiers": tier_list,
            "stock": stock,
            "dimensions": dimensions or {},
            "save_draft": True,
            "publish": publish,
            # 新建草稿时把"建在哪"写进确认单：这是审批人唯一能核对这件事的地方。
            "create_draft": create_draft,
            "product_type": product_type if create_draft else None,
            "platform_category": platform_category if create_draft else None,
            "target_draft_id": draft_id,
        },
    }
    return {
        "request": validated.model_dump(exclude_none=True) if validated else None,
        "sheet": sheet,
        "blocked": blocked,
        "asks": asks,
        # ready 的含义是"不需要人再补任何东西，可以直接执行"。只要求 blocked 为空是不够的 ——
        # 标题、价格这些还没给的时候也绝不能叫 ready，否则调用方会以为可以跑了。
        "ready": bool(validated) and not blocked and not asks,
    }
