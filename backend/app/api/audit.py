from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from app.domain.models import AuditLog


router = APIRouter()


def utc_value(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


@router.get("")
def list_audit_logs(
    request: Request,
    action: str | None = None,
    target_type: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
    with request.app.state.session_factory() as session:
        filters = []
        if action:
            filters.append(AuditLog.action.contains(action))
        if target_type:
            filters.append(AuditLog.target_type == target_type)
        if start:
            filters.append(AuditLog.created_at >= start)
        if end:
            filters.append(AuditLog.created_at < end)
        total = session.scalar(select(func.count(AuditLog.id)).where(*filters)) or 0
        statement = select(AuditLog).where(*filters).order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        items = [{
            "id": item.id,
            "actor_id": item.actor_id,
            "action": item.action,
            "target_type": item.target_type,
            "target_id": item.target_id,
            "details": item.details_json,
            "created_at": utc_value(item.created_at),
        } for item in session.scalars(statement)]
        return {"items": items, "page": page, "page_size": page_size, "total": total}
