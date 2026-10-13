"""上传页要用的几个"帮用户填对"的接口。

放在一起是因为它们服务的是同一件事：**让用户不用手打那些打错了很贵的字段**。

  * 平台类目：手打一串层级路径（`包装 > 纸类包装容器 > 纸盒`）太容易错，
    而类目错了整套发布表单都跟着错。所以类目**只从平台的类目搜索页取**，
    用户从查出来的路径里选。
  * 商品标题：给两条 AI 路（润色 / 识图），都只**返回候选**，不自动填。
  * 平台绑定：草稿编号 / 类目编号 / 类目名称本来就长在草稿页上，
    让人从地址栏里抠字符既慢又容易抠错，所以**从已经打开的那条草稿页上读**。

三者都不写平台、不碰草稿内容。最后一条会连浏览器，但只读。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.services.file_store import FileStore, FileStoreError
from app.services.listing_categories import CategorySource
from app.services.listing_draft_binding import DraftBindingReader
from app.services.listing_offline.http_bridge import ListingBridgeError
from app.services.listing_title_assist import TitleAssist

router = APIRouter()


def _raise(error: ListingBridgeError):
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": str(error), "retryable": False, "details": {}},
    )


def _categories(request: Request) -> CategorySource:
    source = getattr(request.app.state, "listing_categories", None)
    if source is None:
        source = CategorySource(request.app.state.settings)
        request.app.state.listing_categories = source
    return source


def _assist(request: Request) -> TitleAssist:
    assist = getattr(request.app.state, "listing_title_assist", None)
    if assist is None:
        assist = TitleAssist(request.app.state.settings)
        request.app.state.listing_title_assist = assist
    return assist


def _draft_binding(request: Request) -> DraftBindingReader:
    reader = getattr(request.app.state, "listing_draft_binding", None)
    if reader is None:
        reader = DraftBindingReader(request.app.state.settings)
        request.app.state.listing_draft_binding = reader
    return reader


class CategorySearch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keyword: str = Field(min_length=1, max_length=40)


class TitleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = Field(pattern="^(polish|from_images)$")
    title: str | None = Field(default=None, max_length=200)
    # 用已上传照片的 id：图片怎么存由 files 那套管，这里只管取出来送模型。
    file_ids: list[str] | None = Field(default=None, max_length=3)
    facts: dict | None = None


@router.get("/categories")
def list_categories(request: Request, q: str | None = None):
    """不带关键词时给**已经查到过的**路径（含缓存），带关键词就去平台上查。"""
    source = _categories(request)
    if q and q.strip():
        return source.search(q)
    return {"items": source.cached(), "cached": True, "notes": []}


@router.post("/categories/search")
def search_categories(payload: CategorySearch, request: Request):
    """去 1688 的类目选择页搜一个关键词，返回平台给出的完整路径。

    这一步会开浏览器（命中缓存则不会），所以要允许它慢一点。
    """
    return _categories(request).search(payload.keyword)


@router.get("/categories/tree")
def category_tree(request: Request):
    """平台的全类目级联列。关键词都不知道该写什么时的兜底。"""
    return _categories(request).tree()


@router.get("/draft-binding")
def draft_binding(request: Request):
    """读**当前已经打开的**草稿页，返回「平台绑定」要填的三个值。

    只读：不开新页、不导航、不动页面。没开着草稿页时返回空列表 + 一句说明，
    而不是报错 —— "还没打开"是用法问题，不是故障。

    `category_id` 常常是 `null`（平台保存草稿后会跳转、把地址里的 catId 洗掉），
    这不是异常，所以不报错，界面上留空即可。
    """
    return _draft_binding(request).read()


@router.get("/title/status")
def title_status(request: Request):
    ok, reason = _assist(request).available()
    return {"available": ok, "reason": reason}


@router.post("/title")
def suggest_title(payload: TitleRequest, request: Request):
    assist = _assist(request)
    try:
        if payload.mode == "polish":
            if not (payload.title or "").strip():
                raise ListingBridgeError("title_required", "请先写一个标题再润色", 422)
            return assist.polish(title=payload.title, facts=payload.facts)
        return assist.from_images(
            image_paths=_uploaded_paths(request, payload.file_ids or []),
            facts=payload.facts,
        )
    except ListingBridgeError as error:
        _raise(error)


def _uploaded_paths(request: Request, file_ids: list[str]) -> list:
    """把上传得到的 file id 还原成本地文件路径。

    只用 `FileStore` 的解析结果，**不接受调用方传路径** ——
    否则这个接口就成了"读服务器上任意文件"的入口。
    查库时带上 `user_id` 与 `READY` 两个条件，和上传接口同一套口径。
    """
    from sqlalchemy import select

    from app.domain.enums import FileStatus
    from app.domain.models import StoredFile

    if not file_ids:
        raise ListingBridgeError("no_image", "还没有可用的照片：先上传商品照片再用识图", 422)
    owner = request.state.user_id
    paths = []
    with request.app.state.session_factory() as session:
        store = FileStore(request.app.state.settings, session)
        for file_id in file_ids:
            stored = session.scalar(
                select(StoredFile).where(
                    StoredFile.id == file_id,
                    StoredFile.user_id == owner,
                    StoredFile.status == FileStatus.READY,
                )
            )
            if stored is None:
                raise ListingBridgeError("file_not_found", "照片不存在或已失效", 404)
            try:
                paths.append(store.resolve(stored))
            except FileStoreError as error:
                raise ListingBridgeError(
                    "file_not_found", "照片内容已缺失，请重新上传", 404) from error
    return paths
