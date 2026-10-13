from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select

from app.services.listing_offline.http_bridge import CSP, ListingBridgeError


router = APIRouter()


OpaqueId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


class BundleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_ids: list[OpaqueId] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def unique_file_ids(self):
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("file_ids must be unique")
        return self


class ListingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: dict[str, Any]
    material_bundle_id: OpaqueId


class EmptyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SuggestionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: Literal['planner', 'reviewer']
    request_id: OpaqueId


def suggestions_service(request: Request):
    from app.services.listing_suggestions import ListingSuggestions
    service = getattr(request.app.state, 'listing_suggestions', None)
    return service if service is not None else ListingSuggestions(request.app.state.settings)


@router.get('/model-roles')
def listing_model_roles(request: Request):
    return suggestions_service(request).catalog()


@router.get('/tasks/{task_id}/suggestions')
def list_suggestions(task_id: str, request: Request):
    try:
        request.app.state.listing_offline_store.get_task(request.state.user_id, task_id)
        return {'items': suggestions_service(request).list(request.state.user_id, task_id)}
    except ListingBridgeError as error:
        raise_bridge_error(error)


@router.post('/tasks/{task_id}/suggestions')
def create_suggestions(task_id: str, payload: SuggestionInput, request: Request, response: Response):
    try:
        store = request.app.state.listing_offline_store
        task = store.get_task(request.state.user_id, task_id)
        service = suggestions_service(request)
        result = service.lookup(request.state.user_id, task_id, payload.role, payload.request_id)
        if result is None:
            with request.app.state.session_factory() as session:
                task = store.revalidate_task(session, request.state.user_id, task_id)
            if task['validation_status'] != 'VALID' or task['status'] != 'OFFLINE_READY':
                raise ListingBridgeError('material_invalid', '请先修正商品资料并生成有效离线预览', 409)
            result = service.run(request.state.user_id, task, payload.role, payload.request_id)
        if result['status'] == 'RUNNING':
            response.status_code = 202
        return result
    except ListingBridgeError as error:
        raise_bridge_error(error)


def raise_bridge_error(error: ListingBridgeError) -> None:
    raise HTTPException(
        status_code=error.status_code,
        detail={
            "code": error.code,
            "message": str(error),
            "retryable": False,
            "details": {},
        },
    ) from error


@router.post("/bundles", status_code=status.HTTP_201_CREATED)
def create_bundle(payload: BundleInput, request: Request, response: Response):
    try:
        with request.app.state.session_factory() as session:
            bundle, created = request.app.state.listing_offline_store.create_bundle(
                session, request.state.user_id, payload.file_ids
            )
        if not created:
            response.status_code = status.HTTP_200_OK
        return request.app.state.listing_offline_store.project_bundle(bundle)
    except ListingBridgeError as error:
        raise_bridge_error(error)


@router.post("/validate")
def validate_listing(payload: ListingInput, request: Request):
    try:
        with request.app.state.session_factory() as session:
            _bundle, issues = request.app.state.listing_offline_store.validate(
                session,
                request.state.user_id,
                payload.material_bundle_id,
                payload.product,
            )
        return {"valid": not issues, "issues": issues}
    except ListingBridgeError as error:
        raise_bridge_error(error)


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
def create_task(payload: ListingInput, request: Request, response: Response):
    try:
        with request.app.state.session_factory() as session:
            task, created = request.app.state.listing_offline_store.create_task(
                session,
                request.state.user_id,
                payload.material_bundle_id,
                payload.product,
            )
        if not created:
            response.status_code = status.HTTP_200_OK
        return request.app.state.listing_offline_store.project_task(task)
    except ListingBridgeError as error:
        raise_bridge_error(error)


@router.get("/tasks")
def list_tasks(request: Request):
    store = request.app.state.listing_offline_store
    return [store.project_task(row) for row in store.list_tasks(request.state.user_id)]


SUFFIX_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".bmp": "image/bmp",
}
# 平台只列了 PNG/JPEG/JPG/BMP。WebP 我们以前是收的，但它在平台的格式白名单之外——
# 收下来只会在保存那一步被拦住，所以宁可在入口就明确拒绝。
PLATFORM_IMAGE_INPUT_MESSAGE = "商品照片只接受 PNG / JPEG / BMP（平台不支持 WebP 等格式）"


def _bind_media_to_bundle(bundle: dict, product: dict) -> dict:
    """把资料里的 media[].path 改写成资料包内的真实相对路径。

    资料包会把素材复制成 `assets/<uuid>.<ext>`，所以调用方给不出正确的 path；
    离线校验又要求 path 指向资料包内的文件、且 SHA256 一致。用 SHA256 做映射。
    同名（同哈希）素材按出现顺序各取一个，避免两张相同图片指向同一个文件。
    """
    by_hash: dict[str, list[str]] = {}
    for item in bundle["files"]:
        by_hash.setdefault(item["sha256"], []).append(item["relative_path"])
    rebound = json.loads(json.dumps(product))
    for asset in rebound.get("media") or []:
        candidates = by_hash.get(str(asset.get("sha256")))
        if candidates:
            asset["path"] = candidates.pop(0)
    return rebound


def _platform_image_issues(path: Path, role: str, ordinal: int) -> list[str]:
    """按平台要求检查一张已上传的图（尺寸/比例/体积/格式）。

    读不出来的图也算不合格：宁可在建任务时说清楚，也不要让它进到执行器里再失败。
    """
    from PIL import Image

    from app.services.listing_offline.core import platform_image_issues

    label = f'第 {ordinal} 张（{"主图" if role == "main" else "附图"}）'
    try:
        with Image.open(path) as image:
            image.load()
            return platform_image_issues(
                label, image.format, image.size, path.stat().st_size, role)
    except (OSError, ValueError):
        return [f'{label}: 图片无法读取，可能已损坏或不是真正的图片']


def _store_uploads(request: Request, owner: str, payloads: list[tuple[str, bytes, str]]) -> list[str]:
    """把字节写进 FileStore，返回 file_id 列表（顺序与 payloads 一致）。"""
    from app.services.file_store import FileStore

    with request.app.state.session_factory() as session:
        file_ids = []
        for name, data, suffix in payloads:
            stored = FileStore(request.app.state.settings, session).save_generated(
                data, user_id=owner, original_name=name,
                suffix=suffix, mime_type=SUFFIX_MIME[suffix],
            )
            file_ids.append(stored.id)
        session.commit()
    return file_ids


@router.post("/tasks/from-verified-package", status_code=status.HTTP_201_CREATED)
def create_task_from_verified_package(request: Request, response: Response):
    """把本机那份**已验证的测试资料**物化成一个真实离线任务。

    存在的理由：离线任务的正常入口是"上传素材 → 建 bundle → 建任务"。本机没有可上传的
    真实素材，于是 task_id 那条链路没有真实任务可挂，只能靠代码里的 fixture。
    这个接口把测试包变成真实任务，让整条链路可以在界面上被真的走一遍。

    只认固定的那个测试包目录，且逐个素材重算 SHA256 必须与资料记录一致——
    不接受任意路径，否则这就是一个"读服务器任意文件"的接口。
    """
    from app.services.file_store import FileStoreError
    from app.services.listing_browser.paths import PACKAGE_DIR, sha256_of

    try:
        package = PACKAGE_DIR
        product_path = package / "product.json"
        if not product_path.is_file():
            raise ListingBridgeError("package_missing", "本地已验证测试包不存在", 409)
        try:
            product = json.loads(product_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ListingBridgeError("package_invalid", "测试包资料无法解析", 409) from error

        media = product.get("media") or []
        if not media:
            raise ListingBridgeError("package_invalid", "测试包没有素材", 409)
        payloads: list[tuple[str, bytes, str]] = []
        for index, asset in enumerate(media):
            relative = str((asset or {}).get("path") or "")
            target = (package / relative).resolve()
            if not relative or not target.is_relative_to(package) or not target.is_file():
                raise ListingBridgeError("package_invalid", f"测试包 media[{index}] 素材缺失", 409)
            if sha256_of(target) != asset.get("sha256"):
                raise ListingBridgeError(
                    "package_tampered", f"测试包 media[{index}] 与资料记录的 SHA256 不一致", 409
                )
            suffix = target.suffix.lower()
            if suffix not in SUFFIX_MIME:
                raise ListingBridgeError(
                    "package_invalid", f"测试包 media[{index}] 不是受支持的图片", 409
                )
            payloads.append((f"{asset.get('id') or index}{suffix}", target.read_bytes(), suffix))

        store = request.app.state.listing_offline_store
        owner = request.state.user_id
        try:
            file_ids = _store_uploads(request, owner, payloads)
            with request.app.state.session_factory() as session:
                bundle, bundle_created = store.create_bundle(session, owner, file_ids)
                task, task_created = store.create_task(
                    session, owner, bundle["id"], _bind_media_to_bundle(bundle, product))
        except FileStoreError as error:
            raise ListingBridgeError(error.code, str(error), error.status_code) from error
        if not bundle_created or not task_created:
            response.status_code = status.HTTP_200_OK
        return store.project_task(task)
    except ListingBridgeError as error:
        raise_bridge_error(error)


class UploadMaterialInput(BaseModel):
    """用户上传照片后建任务：只要给 file_ids 和资料字段，media 由服务端组装。"""

    model_config = ConfigDict(extra="forbid")

    file_ids: list[OpaqueId] = Field(min_length=1, max_length=40)
    # 哪一张作主图（1 起）。缺省第一张。
    main_index: int = Field(default=1, ge=1, le=40)
    # 哪几张作主图（1 起，按顺序）。平台有 5 个主图位，一组彩盒素材正好 5 张 ——
    # 只收一个下标时，另外 4 张会被标成 `sku`，而执行器只认 `main`/`detail`，
    # 等于**静默丢掉 4 张**（实测踩到）。给了这个就用它，没给才退回 main_index。
    main_indices: list[int] | None = Field(default=None, max_length=5)
    # 哪几张作**详情图**（1 起，按顺序 —— 详情页是连屏长图，顺序就是版面顺序）。
    # 没有这个参数时，一组彩盒素材里的详情图（那 14 张详情模板）无从表达，
    # 只能全标成 `sku` → 既不是主图也不是详情图 → 执行器一张都不会上传，
    # 回执里只写一句"资料里没有详情图素材"（实测踩到）。
    detail_indices: list[int] | None = Field(default=None, max_length=40)
    product: dict[str, Any]
    platform_binding: dict[str, Any] | None = None

    @model_validator(mode="after")
    def unique_file_ids(self):
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("file_ids must be unique")
        return self

    @model_validator(mode="after")
    def main_indices_are_usable(self):
        """主图与详情图的序号都要能用，而且**两拨不能重叠**。

        为什么不许重叠：`split_media_many` 按 `role` 把每张素材分进**恰好一个**桶
        （主图 / 详情图 / 哪儿都用不上），一张照片不可能同时是主图和详情图。
        在这里允许多重归属，只会让人以为"两边都会上传"，实际只有一边生效 ——
        又是那种看不出来的静默丢数据。
        """
        for name, indices, limit in (("主图", self.main_indices, 5),
                                     ("详情图", self.detail_indices, 40)):
            if indices is None:
                continue
            if not indices:
                raise ValueError(f"{name}不能是空列表（要么不给，要么至少一张）")
            if len(set(indices)) != len(indices):
                raise ValueError(f"{name}里有重复的序号")
            if len(indices) > limit:
                raise ValueError(f"{name}最多 {limit} 张")
            for ordinal in indices:
                if ordinal < 1 or ordinal > len(self.file_ids):
                    raise ValueError(f"{name}序号 {ordinal} 超出已上传图片数量")
        if self.main_indices and self.detail_indices:
            overlap = sorted(set(self.main_indices) & set(self.detail_indices))
            if overlap:
                raise ValueError(
                    f"序号 {overlap} 同时被标成了主图和详情图；一张照片只能占一边，"
                    f"请二选一")
        return self


@router.post("/tasks/from-uploads", status_code=status.HTTP_201_CREATED)
def create_task_from_uploads(payload: UploadMaterialInput, request: Request, response: Response):
    """用**用户上传的照片**建一个真实离线任务。

    调用方不需要（也做不到）自己算 media 的 path 与 sha256：
    离线资料包会重命名素材，所以这里由服务端读回上传结果来组装 `media[]`，
    并强制把其中一张标成 `main`。其余资料字段仍由调用方给出，且必须通过同一套校验——
    服务端不替用户编造店铺、类目、属性、物流这类事实。
    """
    from app.domain.enums import FileStatus
    from app.domain.models import StoredFile
    from app.services.file_store import FileStore, FileStoreError

    owner = request.state.user_id
    store = request.app.state.listing_offline_store
    try:
        product = json.loads(json.dumps(payload.product))
        if payload.main_index > len(payload.file_ids):
            raise ListingBridgeError("main_index_invalid", "主图序号超出已上传图片数量", 422)
        # 主图是**一组**：给了 main_indices 就用它，否则退回单张的 main_index。
        main_ordinals = (set(payload.main_indices) if payload.main_indices is not None
                         else {payload.main_index})
        # 详情图同理，默认一张都不标（老调用方行为不变）。
        detail_ordinals = set(payload.detail_indices or [])

        with request.app.state.session_factory() as session:
            file_store = FileStore(request.app.state.settings, session)
            media = []
            hashes: list[str] = []
            for ordinal, file_id in enumerate(payload.file_ids):
                stored = session.scalar(
                    select(StoredFile).where(
                        StoredFile.id == file_id,
                        StoredFile.user_id == owner,
                        StoredFile.status == FileStatus.READY,
                    )
                )
                if stored is None:
                    raise ListingBridgeError("file_not_found", "照片不存在或已失效", 404)
                suffix = Path(stored.stored_name).suffix.lower()
                if suffix not in SUFFIX_MIME:
                    raise ListingBridgeError(
                        "material_invalid", PLATFORM_IMAGE_INPUT_MESSAGE, 422)
                try:
                    path = file_store.resolve(stored)
                except FileStoreError as error:
                    raise ListingBridgeError(
                        "file_not_found", "照片内容已缺失，请重新上传", 404) from error
                # 平台会在保存时按它自己的规则拦下不合格的图。宁可在建任务前就拒绝，
                # 也不要让执行器把字段写完一半才发现存不下去。
                if ordinal + 1 in main_ordinals:
                    role = "main"
                elif ordinal + 1 in detail_ordinals:
                    role = "detail"
                else:
                    role = "sku"
                issues = _platform_image_issues(path, role, ordinal + 1)
                if issues:
                    raise ListingBridgeError("image_unsuitable", "；".join(issues), 422)
                hashes.append(hashlib.sha256(path.read_bytes()).hexdigest())
                media.append({
                    "id": f"upload-{ordinal + 1}",
                    "role": role,
                    "sha256": hashes[-1],
                    "original_name": stored.original_name,
                })

            product["media"] = media
            if payload.platform_binding is not None:
                product["platform_binding"] = payload.platform_binding
            skus = product.get("skus") or []
            if len(skus) == 1 and isinstance(skus[0], dict) and not skus[0].get("image_id"):
                # SKU 图跟着**第一张主图**走，不是"上传列表里的第一张" ——
                # 人可能把第 3 张选成首图，这时指错就是悄悄换了主图。
                first_main = next((item for item in media if item["role"] == "main"), None)
                skus[0]["image_id"] = (first_main or media[0])["id"]

            bundle, bundle_created = store.create_bundle(session, owner, payload.file_ids)
            task, task_created = store.create_task(
                session, owner, bundle["id"], _bind_media_to_bundle(bundle, product))

        if not bundle_created or not task_created:
            response.status_code = status.HTTP_200_OK
        return store.project_task(task)
    except FileStoreError as error:
        raise_bridge_error(ListingBridgeError(error.code, str(error), error.status_code))
    except ListingBridgeError as error:
        raise_bridge_error(error)


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request):
    try:
        store = request.app.state.listing_offline_store
        return store.project_task(store.get_task(request.state.user_id, task_id))
    except ListingBridgeError as error:
        raise_bridge_error(error)


@router.post("/tasks/{task_id}/revalidate")
def revalidate_task(task_id: str, payload: EmptyInput, request: Request):
    try:
        with request.app.state.session_factory() as session:
            task = request.app.state.listing_offline_store.revalidate_task(
                session, request.state.user_id, task_id
            )
        return request.app.state.listing_offline_store.project_task(task)
    except ListingBridgeError as error:
        raise_bridge_error(error)


@router.get("/tasks/{task_id}/preview")
def get_preview(task_id: str, request: Request):
    try:
        store = request.app.state.listing_offline_store
        with request.app.state.session_factory() as session:
            task = store.revalidate_task(session, request.state.user_id, task_id)
        projected = store.project_task(task)
        if projected["preview_url"] is None:
            raise ListingBridgeError(
                "preview_unavailable", "当前资料无法提供离线预览", 409
            )
        return Response(
            content=task["preview_html"],
            media_type="text/html",
            headers={
                "Content-Security-Policy": CSP,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )
    except ListingBridgeError as error:
        raise_bridge_error(error)
