"""租户与账号管理命令行（W3-B）—— 接入新客户的硬动作就这三条命令。

用法（在 backend/ 目录，用 .venv 的 python）：

    .venv/Scripts/python.exe -m app.tenancy_admin create-tenant <slug> <名称>
    .venv/Scripts/python.exe -m app.tenancy_admin create-user <租户slug> <用户ID> <显示名> [--username 登录名 --password 密码]
    .venv/Scripts/python.exe -m app.tenancy_admin list

说明：
* create-user 带 --username/--password 时，会**打印一段 LOGIN_USERS 的 JSON 片段**——
  把它拼进 backend/.env 的 LOGIN_USERS 里并重启服务，这个账号才能登录
  （凭据放 .env 不进数据库，泄露面最小）；
* 数据库位置取自 .env 的 DATABASE_URL，和线上服务同一份。
"""
from __future__ import annotations

import argparse
import json
import sys

from app.config import Settings
from app.database import create_engine_and_session
from app.domain.models import Tenant, User
from app.services.session_service import _extra_login_users
from app.services.tenancy import DEFAULT_TENANT_ID, ensure_tenant_column, ensure_default_tenant


def _session(args):
    if getattr(args, "database_url", None):
        # CLI 只碰 tenants/users 两张表，凭据字段给占位值（Settings 必填项）
        settings = Settings(
            _env_file=None, database_url=args.database_url,
            internal_access_token="cli-placeholder", safety_hash_secret="cli-placeholder",
        )
    else:
        settings = Settings(_env_file=None) if args.no_env else Settings()
    engine, session_factory = create_engine_and_session(settings)
    return session_factory(), settings


def _slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in value.strip())
    if not cleaned:
        raise SystemExit("slug 不能为空")
    return cleaned


def cmd_create_tenant(args) -> None:
    slug = _slug(args.slug)
    with _session(args)[0] as session:
        ensure_tenant_column(session.get_bind())
        ensure_default_tenant(session.get_bind())
        if session.get(Tenant, slug) is not None:
            raise SystemExit(f"租户已存在：{slug}")
        session.add(Tenant(id=slug, name=args.name))
        session.commit()
    print(f"租户已创建：{slug}（{args.name}）")


def cmd_create_user(args) -> None:
    tenant = _slug(args.tenant)
    with _session(args)[0] as session:
        ensure_tenant_column(session.get_bind())
        if session.get(Tenant, tenant) is None:
            raise SystemExit(f"租户不存在：{tenant} —— 先 create-tenant")
        if session.get(User, args.user_id) is not None:
            raise SystemExit(f"用户已存在：{args.user_id}")
        session.add(User(id=args.user_id, display_name=args.display_name, tenant_id=tenant))
        session.commit()
    print(f"用户已创建：{args.user_id}（{args.display_name}）→ 租户 {tenant}")
    if args.username and args.password:
        entry = [{"username": args.username, "password": args.password, "user_id": args.user_id}]
        print("\n把这个账号加进 backend/.env 的 LOGIN_USERS（与已有条目合并成一个 JSON 数组），然后重启服务：")
        print(f'LOGIN_USERS={json.dumps(entry, ensure_ascii=False)}')
    else:
        print("（未提供 --username/--password，此账号暂不能登录 —— 凭据在 .env 的 LOGIN_USERS 里配置）")


def cmd_list(args) -> None:
    with _session(args)[0] as session:
        for tenant in session.query(Tenant).order_by(Tenant.id).all():
            users = session.query(User).filter(User.tenant_id == tenant.id).all()
            print(f"[租户] {tenant.id}  {tenant.name}  （{len(users)} 个用户）")
            for user in users:
                print(f"    - {user.id}  {user.display_name}")
        extras = _extra_login_users(Settings(_env_file=None) if args.no_env else Settings())
        print(f"LOGIN_USERS 已配置 {len(extras)} 个登录凭据：")
        for entry in extras:
            print(f"    - {entry['username']} → {entry['user_id']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tenancy_admin", description="租户与账号管理")
    parser.add_argument("--no-env", action="store_true", help="不读 .env（测试用）")
    parser.add_argument("--database-url", default=None, help="覆盖 DATABASE_URL（测试用）")
    sub = parser.add_subparsers(dest="command", required=True)
    p_tenant = sub.add_parser("create-tenant")
    p_tenant.add_argument("slug")
    p_tenant.add_argument("name")
    p_user = sub.add_parser("create-user")
    p_user.add_argument("tenant")
    p_user.add_argument("user_id")
    p_user.add_argument("display_name")
    p_user.add_argument("--username", default=None)
    p_user.add_argument("--password", default=None)
    sub.add_parser("list")
    args = parser.parse_args(argv)
    {"create-tenant": cmd_create_tenant, "create-user": cmd_create_user, "list": cmd_list}[args.command](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
