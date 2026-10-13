from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timezone
from decimal import Decimal
from statistics import median
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import RunStatus
from app.domain.models import ImageCall, ModelCall, PriceSnapshot, SkillRun, Task, TaskRun


GroupBy = Literal["model", "skill", "task", "day"]


def parse_day(value: str, *, end: bool = False) -> datetime:
    parsed = datetime.strptime(value, "%Y-%m-%d").date()
    return datetime.combine(parsed, time.min, tzinfo=timezone.utc)


class UsageService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def summary(
        self,
        *,
        start: str,
        end: str,
        group_by: GroupBy = "model",
        user_id: str | None = None,
    ) -> dict:
        start_at, end_at = parse_day(start), parse_day(end)
        text_statement = select(ModelCall).where(
            ModelCall.created_at >= start_at,
            ModelCall.created_at < end_at,
        )
        image_statement = select(ImageCall).where(
            ImageCall.created_at >= start_at,
            ImageCall.created_at < end_at,
        )
        if user_id is not None:
            # Calls without an owning Task cannot be safely attributed to a user.
            text_statement = (
                text_statement
                .join(TaskRun, ModelCall.task_run_id == TaskRun.id)
                .join(Task, TaskRun.task_id == Task.id)
                .where(Task.user_id == user_id)
            )
            image_statement = (
                image_statement
                .join(Task, ImageCall.task_id == Task.id)
                .where(Task.user_id == user_id)
            )
        text_calls = list(self.session.scalars(text_statement))
        image_calls = list(self.session.scalars(image_statement))
        text_calls = [
            item for item in text_calls
            if self._model_call_has_consistent_chain(item, user_id=user_id)
        ]
        image_calls = [
            item for item in image_calls
            if self._image_call_has_consistent_chain(item, user_id=user_id)
        ]
        return self._aggregate(text_calls, image_calls, group_by=group_by, start=start, end=end)

    def task_detail(self, task_id: str, *, user_id: str | None = None) -> dict:
        task_statement = select(Task).where(Task.id == task_id)
        if user_id is not None:
            task_statement = task_statement.where(Task.user_id == user_id)
        task = self.session.scalar(task_statement)
        if task is None:
            raise LookupError(f"task {task_id} was not found")
        run_ids = list(self.session.scalars(select(TaskRun.id).where(TaskRun.task_id == task_id)))
        text_calls = list(self.session.scalars(
            select(ModelCall).where(ModelCall.task_run_id.in_(run_ids))
        )) if run_ids else []
        image_calls = list(self.session.scalars(select(ImageCall).where(ImageCall.task_id == task_id)))
        text_calls = [
            item for item in text_calls
            if self._model_call_has_consistent_chain(
                item,
                user_id=user_id,
                task_id=task_id,
            )
        ]
        image_calls = [
            item for item in image_calls
            if self._image_call_has_consistent_chain(
                item,
                user_id=user_id,
                task_id=task_id,
            )
        ]
        result = self._aggregate(text_calls, image_calls, group_by="model", start=None, end=None)
        result.update({"task_id": task.id, "title": task.title, "skill_name": task.skill_name})
        return result

    def _aggregate(self, text_calls: list[ModelCall], image_calls: list[ImageCall], *, group_by: GroupBy, start: str | None, end: str | None) -> dict:
        text_estimate = sum((self._text_cost(item) for item in text_calls), Decimal("0"))
        image_estimate = sum((self._image_cost(item) for item in image_calls), Decimal("0"))
        total_calls = len(text_calls) + len(image_calls)
        failed_calls = sum(item.status == RunStatus.FAILED for item in [*text_calls, *image_calls])
        latencies = [item.latency_ms for item in [*text_calls, *image_calls] if item.latency_ms is not None]
        grouped = defaultdict(lambda: {"call_count": 0, "failed_calls": 0, "text_tokens": 0, "images": 0, "estimated_cost": Decimal("0")})

        for item in text_calls:
            bucket = grouped[self._group_key(item, group_by, is_image=False)]
            bucket["call_count"] += 1
            bucket["failed_calls"] += item.status == RunStatus.FAILED
            bucket["text_tokens"] += item.total_tokens or 0
            bucket["estimated_cost"] += self._text_cost(item)
        for item in image_calls:
            bucket = grouped[self._group_key(item, group_by, is_image=True)]
            bucket["call_count"] += 1
            bucket["failed_calls"] += item.status == RunStatus.FAILED
            bucket["images"] += item.status == RunStatus.COMPLETED
            bucket["estimated_cost"] += self._image_cost(item)

        groups = [
            {"key": key, **{name: self._money(value) if name == "estimated_cost" else value for name, value in values.items()}}
            for key, values in sorted(grouped.items(), key=lambda pair: pair[0])
        ]
        return {
            "period": {"start": start, "end": end},
            "group_by": group_by,
            "total_calls": total_calls,
            "failed_calls": failed_calls,
            "failure_rate": failed_calls / total_calls if total_calls else 0,
            "median_latency_ms": float(median(latencies)) if latencies else 0,
            "text": {
                "call_count": len(text_calls),
                "input_tokens": sum(item.input_tokens or 0 for item in text_calls),
                "cached_input_tokens": sum(item.cached_input_tokens or 0 for item in text_calls),
                "output_tokens": sum(item.output_tokens or 0 for item in text_calls),
                "reasoning_tokens": sum(item.reasoning_tokens or 0 for item in text_calls),
                "total_tokens": sum(item.total_tokens or 0 for item in text_calls),
                "estimated_cost": self._money(text_estimate),
            },
            "images": {
                "call_count": len(image_calls),
                "generated_count": sum(item.status == RunStatus.COMPLETED for item in image_calls),
                "estimated_cost": self._money(image_estimate),
            },
            "estimated_cost": {
                "text": self._money(text_estimate),
                "images": self._money(image_estimate),
                "total": self._money(text_estimate + image_estimate),
                "currency": "usd",
                "is_invoice_total": False,
            },
            "groups": groups,
        }

    def _group_key(self, item, group_by: GroupBy, *, is_image: bool) -> str:
        if group_by == "model":
            return item.model
        if group_by == "day":
            return item.created_at.date().isoformat()
        if is_image:
            task = self.session.get(Task, item.task_id) if item.task_id else None
        else:
            task_run = self.session.get(TaskRun, item.task_run_id) if item.task_run_id else None
            task = self.session.get(Task, task_run.task_id) if task_run else None
        if group_by == "task":
            return task.id if task else "unassigned"
        if is_image:
            skill_name = self._image_skill_name(item)
            return skill_name or (task.skill_name if task and task.skill_name else "product_image_generate")
        skill_run = self.session.get(SkillRun, item.skill_run_id) if item.skill_run_id else None
        return skill_run.skill_name if skill_run else (task.skill_name if task and task.skill_name else "chat")

    def _image_skill_name(self, item: ImageCall) -> str | None:
        if item.task_run_id is None:
            return None
        candidates = list(self.session.scalars(
            select(SkillRun).where(SkillRun.task_run_id == item.task_run_id)
        ))
        exact = [
            run.skill_name
            for run in candidates
            if isinstance(run.output_json, dict)
            and run.output_json.get("image_call_id") == item.id
        ]
        if len(exact) == 1:
            return exact[0]
        image_runs = [run.skill_name for run in candidates if run.skill_name == "product_image_generate"]
        return image_runs[0] if len(image_runs) == 1 else None

    def _model_call_has_consistent_chain(
        self,
        item: ModelCall,
        *,
        user_id: str | None,
        task_id: str | None = None,
    ) -> bool:
        if item.task_run_id is None:
            return user_id is None and task_id is None and item.skill_run_id is None
        task_run = self.session.get(TaskRun, item.task_run_id)
        if task_run is None:
            return False
        task = self.session.get(Task, task_run.task_id)
        if task is None:
            return False
        if user_id is not None and task.user_id != user_id:
            return False
        if task_id is not None and task.id != task_id:
            return False
        if item.skill_run_id is None:
            return True
        skill_run = self.session.get(SkillRun, item.skill_run_id)
        return skill_run is not None and skill_run.task_run_id == task_run.id

    def _image_call_has_consistent_chain(
        self,
        item: ImageCall,
        *,
        user_id: str | None,
        task_id: str | None = None,
    ) -> bool:
        if item.task_id is None:
            return user_id is None and task_id is None and item.task_run_id is None
        task = self.session.get(Task, item.task_id)
        if task is None:
            return False
        if user_id is not None and task.user_id != user_id:
            return False
        if task_id is not None and task.id != task_id:
            return False
        if item.task_run_id is None:
            return True
        task_run = self.session.get(TaskRun, item.task_run_id)
        return task_run is not None and task_run.task_id == task.id

    def _text_cost(self, item: ModelCall) -> Decimal:
        price = self._price_for(item.model, item.created_at)
        if price is None:
            return Decimal("0")
        uncached = max((item.input_tokens or 0) - (item.cached_input_tokens or 0), 0)
        return (
            Decimal(uncached) * price.input_price
            + Decimal(item.cached_input_tokens or 0) * price.cached_input_price
            + Decimal(item.output_tokens or 0) * price.output_price
        ) / Decimal("1000000")

    def _image_cost(self, item: ImageCall) -> Decimal:
        price = self._price_for(item.model, item.created_at)
        if price is None:
            return Decimal("0")
        value = price.image_price_json.get(f"{item.quality}:{item.size}", 0)
        return Decimal(str(value)) if item.status == RunStatus.COMPLETED else Decimal("0")

    def _price_for(self, model: str, called_at: datetime) -> PriceSnapshot | None:
        return self.session.scalar(
            select(PriceSnapshot)
            .where(PriceSnapshot.model == model, PriceSnapshot.effective_from <= called_at)
            .order_by(PriceSnapshot.effective_from.desc())
            .limit(1)
        )

    @staticmethod
    def _money(value: Decimal) -> float:
        return float(value.quantize(Decimal("0.00000001")))
