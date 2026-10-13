from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select

from app.domain.models import UsageReconciliation
from app.services.usage_reconciler import UsageReconciler
from app.services.usage_service import UsageService


router = APIRouter()


class ReconcileRequest(BaseModel):
    start: str
    end: str


def serialize_reconciliation(item: UsageReconciliation) -> dict:
    costs = item.official_json.get("costs", {})
    return {
        "id": item.id,
        "period_start": item.period_start,
        "period_end": item.period_end,
        "status": item.status,
        "local_estimate_usd": item.local_json.get("estimated_cost", {}).get("total", 0),
        "official_cost_usd": UsageReconciler._sum_costs(costs),
        "difference": item.difference_json,
        "created_at": item.created_at,
    }


@router.get("/summary")
def usage_summary(
    request: Request,
    start: str,
    end: str,
    group_by: Literal["model", "skill", "task", "day"] = Query(default="model"),
):
    with request.app.state.session_factory() as session:
        try:
            return UsageService(session).summary(
                start=start,
                end=end,
                group_by=group_by,
                user_id=request.state.user_id,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail={"code": "invalid_date_range", "message": str(error), "retryable": False, "details": {}}) from error


@router.get("/tasks/{task_id}")
def task_usage(task_id: str, request: Request):
    with request.app.state.session_factory() as session:
        try:
            return UsageService(session).task_detail(
                task_id,
                user_id=request.state.user_id,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail={"code": "task_not_found", "message": str(error), "retryable": False, "details": {}}) from error


@router.post("/reconcile")
def reconcile_usage(payload: ReconcileRequest, request: Request):
    with request.app.state.session_factory() as session:
        return UsageReconciler(request.app.state.settings, session).reconcile(payload.start, payload.end)


@router.get("/reconciliations")
def list_reconciliations(request: Request):
    with request.app.state.session_factory() as session:
        rows = session.scalars(select(UsageReconciliation).order_by(UsageReconciliation.created_at.desc()).limit(30))
        return [serialize_reconciliation(item) for item in rows]
