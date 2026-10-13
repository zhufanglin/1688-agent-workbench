"""W3-A 服务器端补丁：与本地 commit d376c36 相同的三处编辑（幂等，锚点断言）。"""
import io
from pathlib import Path

BASE = Path("/opt/1688-agent/backend")

# ---- 1) models.py ----
p = BASE / "app/domain/models.py"
s = io.open(p, encoding="utf-8").read()
if "class Tenant(Base)" not in s:
    old = '''class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)'''
    new = '''class Tenant(Base):
    """租户 = 一家客户公司。数据边界（档案库/采集台账/文件）按它切分。"""

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120))
    tenant_id: Mapped[str | None] = mapped_column(
        ForeignKey("tenants.id"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)'''
    assert s.count(old) == 1, "models.py User 锚点不匹配"
    s = s.replace(old, new)
    io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("models.py ok")

# ---- 2) collector.py ----
p = BASE / "app/api/collector.py"
s = io.open(p, encoding="utf-8").read()
if "from app.services import tenancy" not in s:
    old_imp = "from app.services.collector import runs as runs_mod"
    assert s.count(old_imp) == 1
    s = s.replace(old_imp, old_imp + "\nfrom app.services import tenancy")

old_path = '''def _archive_path(request: Request) -> Path:
    return Path(request.app.state.settings.storage_dir) / archive.ARCHIVE_FILENAME'''
new_path = '''def _tenant_id(request: Request) -> str:
    """当前请求的租户；查询失败回落默认租户（= 改造前的全局行为）。"""
    try:
        with request.app.state.session_factory() as session:
            return tenancy.tenant_id_for(session, request.state.user_id)
    except Exception:
        return tenancy.DEFAULT_TENANT_ID


def _archive_path(request: Request) -> Path:
    """档案库按租户分文件（W3-A 数据边界）。"""
    return tenancy.tenant_dir(request.app.state.settings, _tenant_id(request)) / archive.ARCHIVE_FILENAME'''
assert s.count(old_path) == 1, "collector.py _archive_path 锚点不匹配"
s = s.replace(old_path, new_path)

old_mgr = '''    manager = getattr(request.app.state, "collector_runs", None)
    if manager is None:
        manager = runs_mod.RunManager(request.app.state.settings.storage_dir)
        request.app.state.collector_runs = manager
    return manager'''
new_mgr = '''    tenant = _tenant_id(request)
    managers = getattr(request.app.state, "collector_runs_by_tenant", None)
    if managers is None:
        managers = {}
        request.app.state.collector_runs_by_tenant = managers
    manager = managers.get(tenant)
    if manager is None:
        manager = runs_mod.RunManager(
            tenancy.tenant_dir(request.app.state.settings, tenant)
        )
        managers[tenant] = manager
    return manager'''
assert s.count(old_mgr) == 1, "collector.py _manager 锚点不匹配"
s = s.replace(old_mgr, new_mgr)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("collector.py ok")

# ---- 3) main.py ----
p = BASE / "app/main.py"
s = io.open(p, encoding="utf-8").read()
if "ensure_tenant_backfill" not in s:
    old_imp = "from app.services.recovery import recover_interrupted_work"
    assert s.count(old_imp) == 1
    s = s.replace(old_imp, old_imp + "\nfrom app.services import tenancy")
    old = '''            recover_interrupted_work(resolved_settings, session)'''
    new = '''            # W3-A 租户迁移：建默认租户/补列/存量用户归组/旧文件搬进租户目录。
            tenancy.ensure_tenant_backfill(session, resolved_settings)
            recover_interrupted_work(resolved_settings, session)'''
    assert s.count(old) == 1, "main.py lifespan 锚点不匹配"
    s = s.replace(old, new)
    io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("main.py ok")
print("PATCH_DONE")
