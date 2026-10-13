"""Where the verified single-item test package lives.

The package is shared with the offline module on purpose — the browser worker
consumes the same material snapshot instead of keeping its own copy of the
product facts.

平台绑定（草稿编号 / 类目 / 字段映射）也在这里读：
  * fixture 路径读同目录的 `platform-binding.json`；
  * 离线任务路径读资料快照里的 `platform_binding`。
两者产出同一种形状，所以执行器不需要区分资料从哪来。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.services.listing_browser.contracts import FieldMapping, PRICE_PATTERN

PACKAGE_DIR = (
    Path(__file__).resolve().parents[4] / "artifacts" / "1688-single-item-test-20260913"
)

# 只有这些字段允许由资料带出。类目属性、发货地址、发货时间按红线永不代填。
BRINGABLE_FIELDS = (
    "color_spec",
    "height_spec",
    "length_cm",
    "width_cm",
    "height_cm",
    "weight_g",
)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def mapping_defaults(product: dict, binding: dict) -> tuple[dict, list[str]]:
    """Derive the fields the material can fill legitimately.

    Price and stock come from the product SKUs; spec names and parcel dimensions
    must have been confirmed once by a human and recorded in the binding, because
    they are platform-specific values that do not exist in the raw product facts.
    """
    defaults: dict[str, Any] = {}
    notes: list[str] = []

    field_map = binding.get("field_map")
    if isinstance(field_map, dict):
        for key in BRINGABLE_FIELDS:
            value = field_map.get(key)
            if value not in (None, ""):
                defaults[key] = value

    skus = product.get("skus") or []
    first = skus[0] if isinstance(skus, list) and skus else {}
    price = first.get("price") if isinstance(first, dict) else None
    if isinstance(price, str) and PRICE_PATTERN.match(price.strip()):
        defaults["price"] = price.strip()
    elif price is not None:
        notes.append(f"资料里的价格 {price!r} 不是两位小数字符串，未带出")
    stock = first.get("stock") if isinstance(first, dict) else None
    if isinstance(stock, int) and stock >= 0:
        defaults["stock"] = stock

    try:
        FieldMapping(**defaults)
    except ValueError as error:
        notes.append(f"资料给出的字段未通过校验，已忽略：{error}")
        defaults = {}
    return defaults, notes


# 平台主图位就 5 个。多出来的照片**没有别的地方可去** —— 详情页是另一套素材
# （`role: detail`，走插屏），不能拿主图顶替。所以这里是硬上限，不是建议值。
PLATFORM_MAIN_SLOTS = 5


def role_of_media(item: dict) -> str:
    """没有 role 字段的老资料当成 main —— 与"只取 media[0]"等价。"""
    return str(item.get("role") or "main").strip().lower()


def _declared_role(item: dict) -> str | None:
    """**显式**写了 role 才返回它，没写就返回 None。

    必须和 `role_of_media` 区分开：后者把"没写 role"也当成 main，
    那是给老资料的单张主图规则用的。一组主图不能按那把尺子量 ——
    否则一份没有 role 字段的老资料会突然变成"所有照片都是主图"。
    """
    raw = item.get("role")
    if not isinstance(raw, str):
        return None
    return raw.strip().lower() or None


def split_media_many(media: list) -> tuple[list[dict], list[dict], list[dict]]:
    """把资料的 `media[]` 分成 **主图们 / 详情图 / 哪儿都用不上的**。

    为什么要返回"用不上的"：上传接口给没被选中的照片标 `role: "sku"`，
    而执行器只认 `main` 与 `detail` —— 这些照片**既不会进主图也不会进详情页**。
    原来的写法只取一张主图，于是"传了 5 张、只写进去 1 张"是**静默**发生的，
    界面和回执一个字都不提（实测踩到）。丢东西可以，丢东西不吭声不行，
    所以这里把它们**显式交出来**，由上层说给用户听。

    **显式标了 `role: main` 的优先，而且可以有多张**（平台 5 个主图位）。
    一张都没显式标时，才退回"第一条非详情图"当唯一主图 —— 老资料（没有 role
    字段）的行为因此和"只取 media[0]"完全一致，不会被这次改动改写。
    详情图按资料里的顺序保留 —— 详情页是连屏长图，顺序就是版面顺序。
    """
    entries = [item for item in (media or []) if isinstance(item, dict)]
    mains = [item for item in entries if _declared_role(item) == "main"]
    if not mains:
        fallback = next((item for item in entries
                         if _declared_role(item) != "detail"), None)
        if fallback is not None:
            mains = [fallback]
    detail = [item for item in entries if _declared_role(item) == "detail"]
    used = {id(item) for item in mains} | {id(item) for item in detail}
    unused = [item for item in entries if id(item) not in used]
    return mains[:PLATFORM_MAIN_SLOTS], detail, unused


def split_media(media: list) -> tuple[dict, list[dict]]:
    """老接口：只返回**第一张**主图与详情图。保留是为了不动既有调用方。

    新代码请用 `split_media_many` —— 只拿第一张正是"5 张照片只写 1 张"的根源。
    """
    mains, detail, _unused = split_media_many(media)
    return (mains[0] if mains else {}), detail


def _binding_drift(product: dict, legacy: dict) -> list[str]:
    """`product.json:platform_binding` 与 `platform-binding.json` 是同一份事实的两处副本。

    资料契约走的是前者（它会被离线模块校验、存进任务快照），人工维护的是后者。
    两处不一致时不要静默挑一个用——把它报出来，否则改了 A 却生效 B 会很难查。
    """
    carried = product.get("platform_binding")
    if not isinstance(carried, dict):
        return []
    notes: list[str] = []
    pairs = (
        ("draft_id", carried.get("draft_id"), (legacy.get("draft") or {}).get("id")),
        ("category_id", carried.get("category_id"), (legacy.get("category") or {}).get("observed_page_id")),
    )
    for label, left, right in pairs:
        if left != right:
            notes.append(
                f"platform_binding.{label} 两处不一致（product.json={left!r}，"
                f"platform-binding.json={right!r}），资料契约以 product.json 为准"
            )
    return notes


def fixture_snapshot() -> dict:
    product = json.loads((PACKAGE_DIR / "product.json").read_text(encoding="utf-8"))
    binding = json.loads((PACKAGE_DIR / "platform-binding.json").read_text(encoding="utf-8"))
    media, detail_media = split_media(product.get("media") or [])
    image = PACKAGE_DIR / str(media.get("path") or "")
    verified = image.is_file() and sha256_of(image) == media.get("sha256")
    detail_images = []
    for item in detail_media:
        path = PACKAGE_DIR / str(item.get("path") or "")
        if path.is_file():
            detail_images.append({"path": str(path), "sha256": item.get("sha256")})
    defaults, notes = mapping_defaults(product, binding)
    notes = notes + _binding_drift(product, binding)
    category = binding.get("category") or {}
    return {
        "draft_id": (binding.get("draft") or {}).get("id") or "",
        "category_id": category.get("observed_page_id"),
        "category_name": category.get("observed_page_name_path"),
        "title": product.get("title"),
        "main_image_path": str(image) if image.is_file() else None,
        "main_image_sha256": media.get("sha256"),
        "detail_images": detail_images,
        "material_verified": bool(verified),
        "mapping_defaults": defaults,
        "mapping_notes": notes,
    }


def task_snapshot_provider(offline_store):
    """Read the material snapshot an offline task already prepared.

    The worker reuses the verified bundle instead of holding its own copy of the
    product facts. The draft id comes from the snapshot's `platform_binding` when
    the资料侧填过；填过就用它，没填就要求调用方显式传。
    """

    def provide(owner_id: str, task_id: str) -> dict | None:
        try:
            task = offline_store.get_task(owner_id, task_id)
            bundle = offline_store.get_bundle(owner_id, task["bundle_id"])
        except Exception:  # noqa: BLE001 - a missing task is a normal outcome
            return None
        product = json.loads(task["snapshot"])
        binding = product.get("platform_binding")
        binding = binding if isinstance(binding, dict) else {}
        media_entries = product.get("media") or []
        main_media, detail_media, unused_media = split_media_many(media_entries)
        root = offline_store.bundle_root.resolve()

        def resolve(entry: dict) -> tuple[str | None, str | None]:
            """把资料里的相对路径解析成资料包里的真实文件，并带上记录里的哈希。"""
            wanted = str(entry.get("path") or "")
            match = next((item for item in bundle["files"]
                          if item["relative_path"] == wanted), None)
            if match is None:
                return None, None
            candidate = (root / bundle["id"] / match["relative_path"]).resolve()
            # 防目录穿越：解析结果必须仍在资料包根目录里。
            if root not in candidate.parents or not candidate.is_file():
                return None, None
            return str(candidate), match["sha256"]

        path = None
        digest = None
        verified = False
        main_images: list[dict] = []
        for entry in main_media:
            entry_path, entry_digest = resolve(entry)
            if entry_path:
                main_images.append({"path": entry_path, "sha256": entry_digest})
        if main_images:
            # 资料原图校验看的是**第一张主图**：它就是买家看到的那张首图。
            path, digest = main_images[0]["path"], main_images[0]["sha256"]
            verified = sha256_of(Path(path)) == digest
        detail_images = []
        for entry in detail_media:
            detail_path, detail_digest = resolve(entry)
            if detail_path:
                detail_images.append({"path": detail_path, "sha256": detail_digest})
        defaults, notes = mapping_defaults(product, binding)
        category = binding.get("category_id")
        category_name = binding.get("category_name")
        if not category_name:
            # 老资料里没有 category_name，退回到同目录/同类目记录里的写法；再没有就不展示。
            category_name = binding.get("observed_page_name_path")
        return {
            "draft_id": str(binding.get("draft_id") or ""),
            "category_id": str(category) if category else None,
            "category_name": str(category_name) if category_name else None,
            "title": product.get("title"),
            # 主图是**一组**（平台 5 个位）。老的单数字段留着，因为资料包里
            # 还有别的读法在用；新代码一律走 main_image_paths。
            "main_image_paths": main_images,
            "main_image_path": path,
            "main_image_sha256": digest,
            "detail_images": detail_images,
            # 既不是主图也不是详情图的照片：执行器不会写它们。露出来，别让它静默消失。
            "media_not_written": [
                str(item.get("original_name") or item.get("id") or "未命名照片")
                for item in unused_media
            ],
            "material_verified": verified,
            "mapping_defaults": defaults,
            "mapping_notes": notes + ([] if binding else ["资料侧没有 platform_binding，草稿编号需显式传入"]),
        }

    return provide
