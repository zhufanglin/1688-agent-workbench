from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import warnings
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from PIL import Image, UnidentifiedImageError
from sqlalchemy import select

from app.domain.enums import FileStatus
from app.domain.models import StoredFile
from app.services.file_store import FileStore, FileStoreError
from app.services.listing_offline.core import (
    build_plan,
    canonical,
    render_preview,
    validate_product,
)


IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/webp"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
MAX_IMAGE_PIXELS = 40_000_000
READ_CHUNK_BYTES = 1024 * 1024
CSP = (
    "default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; "
    "img-src 'none'; connect-src 'none'; base-uri 'none'; object-src 'none'; "
    "frame-ancestors 'none'; form-action 'none'; sandbox"
)


class ListingBridgeError(ValueError):
    def __init__(self, code: str, message: str, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _promote_staging(staging: Path, final_dir: Path, *, attempts: int = 6) -> None:
    """把临时资料包目录搬到最终位置。

    为什么不是一句 `staging.replace(final_dir)`：**Windows 上刚写出来的一批文件
    常被 Defender / 搜索索引器短暂占用**，这时 `MoveFileEx` 返回
    `PermissionError: [WinError 5]`。实测它把整条"上传照片建资料任务"挡死了
    （15:0x 起，界面只能看到一句"请求未完成，请刷新核对"）—— 而同一个操作
    换个时间点跑就过，说明是**瞬时**占用，不是权限配置错。
    所以：先重试几次；重试仍不行就退化成"复制 + 删临时目录"——
    重命名要求整棵树没人碰，复制只要求"能读"，能过的情况多得多。
    """
    last_error: OSError | None = None
    for attempt in range(attempts):
        try:
            os.replace(staging, final_dir)
            return
        except OSError as error:
            last_error = error
            time.sleep(0.12 * (attempt + 1))
    try:
        shutil.copytree(staging, final_dir)
    except OSError as error:
        raise ListingBridgeError(
            "bundle_staging_failed",
            f"资料包落盘失败（临时目录搬不进去：{last_error}）；"
            f"复制兜底也失败：{error}。请重试一次。",
            500,
        ) from error


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_file(path: Path, limit: int) -> str:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        while chunk := source.read(READ_CHUNK_BYTES):
            size += len(chunk)
            if size > limit:
                raise ListingBridgeError(
                    "material_invalid", "素材超过允许大小", 422
                )
            digest.update(chunk)
    return digest.hexdigest()


def _verify_image(path: Path) -> None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                if image.format not in {"PNG", "JPEG", "WEBP"}:
                    raise ValueError("unsupported image format")
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValueError("image dimensions exceed limit")
                image.verify()
            with Image.open(path) as image:
                image.load()
    except (
        OSError,
        ValueError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        raise ListingBridgeError(
            "material_invalid", "素材图片损坏或格式不受支持", 422
        ) from error


def _safe_issue(message: object) -> str:
    text = str(message)[:500]
    text = re.sub(r"[A-Za-z]:[\\/][^\s,;，；]+", "[路径已隐藏]", text)
    text = re.sub(r"(?<![\w.])/(?:[^/\s]+/)+[^\s,;，；]*", "[路径已隐藏]", text)
    return text


class ListingOfflineHttpStore:
    def __init__(self, settings, browser_runs=None) -> None:
        self.settings = settings
        # 只读回调 `(owner_id, task_id) -> 执行器摘要`。离线模块不 import 执行器，
        # 由 main.py 注入，免得两个模块互相依赖。
        self.browser_runs = browser_runs or (lambda owner_id, task_id: None)
        self.root = settings.storage_dir.resolve() / "listing-offline"
        self.bundle_root = self.root / "bundles"
        self.temp_root = self.root / "tmp"
        self.database_path = self.root / "http-ledger.sqlite3"
        self.bundle_root.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS listing_material_bundles (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    file_set_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(owner_id, file_set_hash)
                );
                CREATE TABLE IF NOT EXISTS listing_material_files (
                    bundle_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    file_id TEXT NOT NULL,
                    relative_path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    PRIMARY KEY(bundle_id, ordinal),
                    UNIQUE(bundle_id, file_id),
                    UNIQUE(bundle_id, relative_path),
                    FOREIGN KEY(bundle_id) REFERENCES listing_material_bundles(id)
                );
                CREATE TABLE IF NOT EXISTS listing_http_tasks (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    bundle_id TEXT NOT NULL,
                    snapshot_hash TEXT NOT NULL,
                    snapshot TEXT NOT NULL,
                    status TEXT NOT NULL,
                    validation_status TEXT NOT NULL,
                    checked_at TEXT NOT NULL,
                    issues TEXT NOT NULL,
                    plan TEXT,
                    preview_html TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(owner_id, bundle_id, snapshot_hash),
                    FOREIGN KEY(bundle_id) REFERENCES listing_material_bundles(id)
                );
                CREATE INDEX IF NOT EXISTS ix_listing_http_tasks_owner_created
                    ON listing_http_tasks(owner_id, created_at DESC);
                """
            )

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _bundle_from_row(self, db, row) -> dict:
        files = [
            dict(item)
            for item in db.execute(
                """SELECT file_id, relative_path, sha256, mime_type, size_bytes
                   FROM listing_material_files
                   WHERE bundle_id=? ORDER BY ordinal""",
                (row["id"],),
            )
        ]
        return {
            "id": row["id"],
            "owner_id": row["owner_id"],
            "created_at": row["created_at"],
            "files": files,
        }

    def get_bundle(self, owner_id: str, bundle_id: str) -> dict:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM listing_material_bundles WHERE id=? AND owner_id=?",
                (bundle_id, owner_id),
            ).fetchone()
            if row is None:
                raise ListingBridgeError(
                    "material_bundle_not_found", "资料包不存在", 404
                )
            return self._bundle_from_row(db, row)

    def project_bundle(self, bundle: dict) -> dict:
        return {
            "id": bundle["id"],
            "media": [
                {
                    "file_id": item["file_id"],
                    "path": item["relative_path"],
                    "sha256": item["sha256"],
                }
                for item in bundle["files"]
            ],
        }

    def create_bundle(self, session, owner_id: str, file_ids: list[str]) -> tuple[dict, bool]:
        sources: list[tuple[StoredFile, Path]] = []
        file_store = FileStore(self.settings, session)
        for file_id in file_ids:
            stored = session.scalar(
                select(StoredFile).where(
                    StoredFile.id == file_id,
                    StoredFile.user_id == owner_id,
                    StoredFile.status == FileStatus.READY,
                )
            )
            if stored is None:
                raise ListingBridgeError("file_not_found", "素材文件不存在", 404)
            suffix = Path(stored.stored_name).suffix.lower()
            if stored.mime_type not in IMAGE_MIME_TYPES or suffix not in IMAGE_SUFFIXES:
                raise ListingBridgeError(
                    "material_invalid", "资料包只接受 PNG、JPEG 或 WebP 图片", 422
                )
            if stored.size_bytes < 1 or stored.size_bytes > self.settings.max_upload_bytes:
                raise ListingBridgeError(
                    "material_invalid", "素材超过允许大小", 422
                )
            try:
                source_path = file_store.resolve(stored)
            except FileStoreError as error:
                raise ListingBridgeError(
                    "file_not_found", "素材文件不存在", 404
                ) from error
            actual_sha = _hash_file(source_path, self.settings.max_upload_bytes)
            if actual_sha != stored.sha256:
                raise ListingBridgeError(
                    "material_invalid", "素材内容已变化，请重新上传", 422
                )
            _verify_image(source_path)
            sources.append((stored, source_path))

        file_set_hash = hashlib.sha256(canonical(sorted(file_ids)).encode()).hexdigest()
        bundle_id = str(uuid4())
        staging = Path(tempfile.mkdtemp(prefix=f"bundle-{bundle_id}-", dir=self.temp_root))
        assets = staging / "assets"
        assets.mkdir()
        prepared = []
        try:
            for ordinal, (stored, source_path) in enumerate(sources):
                suffix = Path(stored.stored_name).suffix.lower()
                relative_path = Path("assets") / f"{uuid4().hex}{suffix}"
                destination = staging / relative_path
                shutil.copyfile(source_path, destination)
                copied_sha = _hash_file(destination, self.settings.max_upload_bytes)
                if copied_sha != stored.sha256:
                    raise ListingBridgeError(
                        "material_invalid", "素材复制校验失败，请重试", 422
                    )
                prepared.append(
                    {
                        "ordinal": ordinal,
                        "file_id": stored.id,
                        "relative_path": relative_path.as_posix(),
                        "sha256": stored.sha256,
                        "mime_type": stored.mime_type,
                        "size_bytes": stored.size_bytes,
                    }
                )

            created = False
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                existing = db.execute(
                    """SELECT * FROM listing_material_bundles
                       WHERE owner_id=? AND file_set_hash=?""",
                    (owner_id, file_set_hash),
                ).fetchone()
                if existing is not None:
                    bundle = self._bundle_from_row(db, existing)
                else:
                    final_dir = self.bundle_root / bundle_id
                    _promote_staging(staging, final_dir)
                    created_at = _now()
                    db.execute(
                        "INSERT INTO listing_material_bundles VALUES(?,?,?,?)",
                        (bundle_id, owner_id, file_set_hash, created_at),
                    )
                    db.executemany(
                        """INSERT INTO listing_material_files
                           (bundle_id,ordinal,file_id,relative_path,sha256,mime_type,size_bytes)
                           VALUES(?,?,?,?,?,?,?)""",
                        [
                            (
                                bundle_id,
                                item["ordinal"],
                                item["file_id"],
                                item["relative_path"],
                                item["sha256"],
                                item["mime_type"],
                                item["size_bytes"],
                            )
                            for item in prepared
                        ],
                    )
                    bundle = {
                        "id": bundle_id,
                        "owner_id": owner_id,
                        "created_at": created_at,
                        "files": prepared,
                    }
                    created = True
            return bundle, created
        finally:
            if staging.exists():
                try:
                    shutil.rmtree(staging)
                except OSError:
                    # 清理失败不能盖住真正的错误：之前 rmtree 抛错会把上面的异常替换掉，
                    # 排查时看到的是"删不掉临时目录"，而不是原始原因。残留目录无害。
                    pass

    def _bundle_availability_issues(self, session, bundle: dict) -> list[str]:
        issues: list[str] = []
        bundle_dir = (self.bundle_root / bundle["id"]).resolve()
        if not bundle_dir.is_relative_to(self.bundle_root.resolve()):
            return ["资料包当前不可用，请重新创建资料包"]
        file_store = FileStore(self.settings, session)
        for index, item in enumerate(bundle["files"], start=1):
            issue = f"资料包素材[{index}]当前不可用，请重新创建资料包"
            stored = session.scalar(
                select(StoredFile).where(
                    StoredFile.id == item["file_id"],
                    StoredFile.user_id == bundle["owner_id"],
                    StoredFile.status == FileStatus.READY,
                )
            )
            if stored is None or stored.sha256 != item["sha256"]:
                issues.append(issue)
                continue
            try:
                source_path = file_store.resolve(stored)
                if _hash_file(source_path, self.settings.max_upload_bytes) != item["sha256"]:
                    issues.append(issue)
                    continue
                _verify_image(source_path)
                relative = Path(item["relative_path"])
                if relative.is_absolute() or ".." in relative.parts:
                    issues.append(issue)
                    continue
                bundled_path = (bundle_dir / relative).resolve()
                if not bundled_path.is_relative_to(bundle_dir) or not bundled_path.is_file():
                    issues.append(issue)
                    continue
                if _hash_file(bundled_path, self.settings.max_upload_bytes) != item["sha256"]:
                    issues.append(issue)
                    continue
                _verify_image(bundled_path)
            except (FileStoreError, ListingBridgeError, OSError, ValueError):
                issues.append(issue)
        return issues

    def validate(self, session, owner_id: str, bundle_id: str, product: dict) -> tuple[dict, list[str]]:
        bundle = self.get_bundle(owner_id, bundle_id)
        issues = self._bundle_availability_issues(session, bundle)
        try:
            issues.extend(validate_product(product, self.bundle_root / bundle["id"]))
        except (OSError, TypeError, ValueError):
            issues.append("商品资料无法安全校验")
        return bundle, [_safe_issue(issue) for issue in issues]

    def create_task(
        self, session, owner_id: str, bundle_id: str, product: dict
    ) -> tuple[dict, bool]:
        try:
            snapshot = canonical(product)
        except (TypeError, ValueError) as error:
            raise ListingBridgeError(
                "validation_error", "商品资料不是有效 JSON 对象", 422
            ) from error
        snapshot_hash = hashlib.sha256(snapshot.encode()).hexdigest()
        _bundle, issues = self.validate(session, owner_id, bundle_id, product)
        checked_at = _now()
        validation_status = "INVALID" if issues else "VALID"
        status = "BLOCKED" if issues else "OFFLINE_READY"
        plan = None if issues else build_plan(product)
        preview_html = None if issues else render_preview(product, plan)

        created = False
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                """SELECT * FROM listing_http_tasks
                   WHERE owner_id=? AND bundle_id=? AND snapshot_hash=?""",
                (owner_id, bundle_id, snapshot_hash),
            ).fetchone()
            if existing is not None:
                db.execute(
                    """UPDATE listing_http_tasks
                       SET validation_status=?, checked_at=?, issues=? WHERE id=?""",
                    (validation_status, checked_at, canonical(issues), existing["id"]),
                )
                row = db.execute(
                    "SELECT * FROM listing_http_tasks WHERE id=?", (existing["id"],)
                ).fetchone()
            else:
                task_id = str(uuid4())
                created_at = _now()
                db.execute(
                    """INSERT INTO listing_http_tasks
                       (id,owner_id,bundle_id,snapshot_hash,snapshot,status,
                        validation_status,checked_at,issues,plan,preview_html,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        task_id,
                        owner_id,
                        bundle_id,
                        snapshot_hash,
                        snapshot,
                        status,
                        validation_status,
                        checked_at,
                        canonical(issues),
                        canonical(plan) if plan is not None else None,
                        preview_html,
                        created_at,
                    ),
                )
                row = db.execute(
                    "SELECT * FROM listing_http_tasks WHERE id=?", (task_id,)
                ).fetchone()
                created = True
        return dict(row), created

    def get_task(self, owner_id: str, task_id: str) -> dict:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM listing_http_tasks WHERE id=? AND owner_id=?",
                (task_id, owner_id),
            ).fetchone()
            if row is None:
                raise ListingBridgeError("task_not_found", "离线任务不存在", 404)
            return dict(row)

    def list_tasks(self, owner_id: str) -> list[dict]:
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT * FROM listing_http_tasks WHERE owner_id=?
                       ORDER BY created_at DESC, id DESC""",
                    (owner_id,),
                )
            ]

    def bind_draft(self, session, owner_id: str, task_id: str, draft_id: str) -> dict | None:
        """把平台刚分配的草稿号记到这条资料任务上。

        为什么需要它：走「新建草稿」时草稿号是**保存那一刻平台才给的**，资料侧
        事先不可能有。不回填的话，这条草稿在界面上就再也找不到 —— 平台没有
        "列出我的草稿"这种能力，人只能回 1688 后台翻。回填之后：
        任务卡显示草稿号、下次预演自动变成"写入已有草稿"、"已保存过草稿"的标记也对了。

        **只改 `snapshot`，不动 `snapshot_hash`。** 哈希是"同一批资料"的去重键，
        跟着草稿号一起变的话，同一份资料再提交一次就会多出一条重复任务。
        草稿号是这条任务**后来长出来的**属性，不是资料的固有内容。

        只由服务端在运行结束时调用（见 `ListingBrowserService` 的 `draft_binder`），
        不接受前端传值 —— 否则任何人都能把任务绑到别人的草稿上。
        """
        draft_id = str(draft_id or "").strip()
        if not draft_id or not re.fullmatch(r"[0-9A-Za-z_-]{4,100}", draft_id):
            raise ListingBridgeError("draft_id_invalid", "草稿编号格式不对，拒绝回填", 422)
        task = self.get_task(owner_id, task_id)
        product = json.loads(task["snapshot"])
        binding = product.get("platform_binding")
        if not isinstance(binding, dict):
            binding = {}
            product["platform_binding"] = binding
        if binding.get("draft_id") == draft_id:
            return dict(task)
        binding["draft_id"] = draft_id
        # 回填后仍然要过一遍资料校验：草稿号本身不构成发布授权，
        # 但快照是"可以被执行器读到的东西"，写坏了要在这一刻知道。
        _bundle, issues = self.validate(
            session, owner_id, task["bundle_id"], product
        )
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """UPDATE listing_http_tasks
                   SET snapshot=?, validation_status=?, checked_at=?, issues=?
                   WHERE id=? AND owner_id=?""",
                (canonical(product), "INVALID" if issues else "VALID", _now(),
                 canonical(issues), task_id, owner_id),
            )
            row = db.execute(
                "SELECT * FROM listing_http_tasks WHERE id=? AND owner_id=?",
                (task_id, owner_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def revalidate_task(self, session, owner_id: str, task_id: str) -> dict:
        task = self.get_task(owner_id, task_id)
        product = json.loads(task["snapshot"])
        _bundle, issues = self.validate(
            session, owner_id, task["bundle_id"], product
        )
        validation_status = "INVALID" if issues else "VALID"
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """UPDATE listing_http_tasks
                   SET validation_status=?, checked_at=?, issues=?
                   WHERE id=? AND owner_id=?""",
                (validation_status, _now(), canonical(issues), task_id, owner_id),
            )
            row = db.execute(
                "SELECT * FROM listing_http_tasks WHERE id=? AND owner_id=?",
                (task_id, owner_id),
            ).fetchone()
        return dict(row)

    def project_task(self, row: dict) -> dict:
        preview_available = (
            row["status"] == "OFFLINE_READY"
            and row["validation_status"] == "VALID"
            and bool(row["preview_html"])
        )
        task_id = row["id"]
        product = json.loads(row["snapshot"])
        binding = product.get("platform_binding")
        binding = binding if isinstance(binding, dict) else {}
        browser = self.browser_runs(row["owner_id"], task_id) or {}
        return {
            "task_id": task_id,
            "snapshot_hash": row["snapshot_hash"],
            "mode": "offline_only",
            "status": row["status"],
            "validation": {
                "status": row["validation_status"],
                "checked_at": row["checked_at"],
                "issues": json.loads(row["issues"]),
            },
            "preview_url": (
                f"/api/listing-offline/tasks/{task_id}/preview"
                if preview_available
                else None
            ),
            "store_connected": False,
            # 这两个值不能再写死：执行器会针对同一个任务真实执行，写死就等于对界面说谎。
            "browser_executed": bool(browser.get("browser_executed")),
            "platform_saved": bool(browser.get("platform_saved")),
            "published": False,
            "platform_binding": {
                "present": bool(binding),
                "draft_id": binding.get("draft_id"),
                "category_id": binding.get("category_id"),
                "category_name": binding.get("category_name"),
                "field_map_keys": sorted((binding.get("field_map") or {}).keys()),
                # 资料只携带绑定，永远不携带发布授权。
                "carries_publish_authority": any(
                    key in binding for key in ("publish", "publish_ready", "auto_publish")
                ),
            },
            "browser": browser,
            "product": product,
            "material_bundle_id": row["bundle_id"],
            "created_at": row["created_at"],
        }
