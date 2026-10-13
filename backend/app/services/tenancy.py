"""租户解析与存储边界（W3-A）。

## 为什么需要这一层

系统从"给羊城印品定制的一个工具"变成"可承接多家客户的服务体系"之后，
数据边界成了硬前提：**同行业两家客户，供应商档案、采集台账、补录预算
绝不能互相看见**。这层负责两件事：

1. **回答"当前请求属于哪个租户"**（`tenant_id_for`）——业务层一律经由它取租户，
   不许自己查 users 表拼逻辑；
2. **给每个租户一块自己的存储目录**（`tenant_dir`）——档案库、采集台账这些
   文件型存储按目录天然隔离，比在行上加列更干净：查询、备份、删除都是整目录的事。

## 隔离口径（2026-10-10 决策）

同行业客户**完全隔离，不做共享**。行业包（关键词/类目模板）是系统级资产，
不算客户数据，仍然全租户共享。

## 启动迁移的顺序（踩过一次坑）

**列迁移必须发生在任何 ORM 查询 users 之前**：模型加了 tenant_id 后，
第一句 `session.get(User, ...)` 的 SELECT 就会带上这列 —— 列还没补，
查询直接炸，服务进 crash-loop（2026-10-10 实测，ecom 因此 502 过一次）。
所以 `ensure_tenant_column` 用裸连接跑 PRAGMA + ALTER，排在一切 ORM 之前。
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.domain.models import User

DEFAULT_TENANT_ID = "yangcheng"
DEFAULT_TENANT_NAME = "羊城印品"
TENANTS_DIRNAME = "tenants"


def tenant_dir(settings, tenant_id: str) -> Path:
    """某租户的存储目录。**必须用解析后的租户 id**，不接受空值。"""
    if not tenant_id or not str(tenant_id).strip():
        raise ValueError("tenant_id 不能为空 —— 存储边界不允许落到共享目录")
    return Path(settings.storage_dir) / TENANTS_DIRNAME / str(tenant_id).strip()


def tenant_id_for(session: Session, user_id: str | None) -> str:
    """用户 → 租户。用户不存在/没绑定租户时回落默认租户（试用/pilot 形态）。"""
    if user_id:
        user = session.get(User, user_id)
        if user is not None and user.tenant_id:
            return user.tenant_id
    return DEFAULT_TENANT_ID


def ensure_tenant_column(engine: Engine) -> None:
    """users.tenant_id 列不存在就补（create_all 只建表不加列）。裸连接、无 ORM。"""
    with engine.begin() as conn:
        columns = {
            row[1] for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()
        }
        if "tenant_id" not in columns:
            conn.execute(text(
                "ALTER TABLE users ADD COLUMN tenant_id VARCHAR(64) "
                "REFERENCES tenants(id)"
            ))


def ensure_default_tenant(engine: Engine) -> None:
    """默认租户不存在就创建（tenants 表由 create_all 建立）。"""
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO tenants (id, name, created_at) "
            "SELECT :id, :name, CURRENT_TIMESTAMP "
            "WHERE NOT EXISTS (SELECT 1 FROM tenants WHERE id = :id)"
        ), {"id": DEFAULT_TENANT_ID, "name": DEFAULT_TENANT_NAME})


def backfill_users(session: Session) -> None:
    """所有没租户的用户归入默认租户（并入 lifespan 的事务，由外层 commit）。"""
    session.execute(text(
        "UPDATE users SET tenant_id = :t WHERE tenant_id IS NULL"
    ), {"t": DEFAULT_TENANT_ID})


def migrate_legacy_files(settings) -> None:
    """旧的共享文件（档案库/采集台账）**rename** 进默认租户目录。

    只处理默认租户：新租户天生就在自己的目录里，不存在历史文件。
    rename 不是复制 —— 原数据一个字节不动。
    """
    tdir = tenant_dir(settings, DEFAULT_TENANT_ID)
    tdir.mkdir(parents=True, exist_ok=True)
    from app.services.collector import archive as archive_mod
    from app.services.collector import runs as runs_mod

    for legacy_name in (archive_mod.ARCHIVE_FILENAME, runs_mod.RUNS_FILENAME):
        legacy = Path(settings.storage_dir) / legacy_name
        target = tdir / legacy_name
        if legacy.exists() and not target.exists():
            legacy.rename(target)


def run_startup_migration(engine: Engine, session: Session, settings) -> None:
    """lifespan 启动迁移的总入口。**必须在任何 ORM 查询 users 之前调用。**"""
    ensure_tenant_column(engine)
    ensure_default_tenant(engine)
    backfill_users(session)
    migrate_legacy_files(settings)
