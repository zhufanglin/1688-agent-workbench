from __future__ import annotations

from sqlalchemy.orm import Session

from app.domain.enums import RunStatus
from app.domain.models import ImageCall, ModelCall


class UsageRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def record_model_call(
        self,
        *,
        model: str,
        reasoning_effort: str,
        status: RunStatus,
        response_id: str | None = None,
        task_id: str | None = None,
        task_run_id: str | None = None,
        skill_run_id: str | None = None,
        input_tokens: int = 0,
        cached_input_tokens: int = 0,
        output_tokens: int = 0,
        reasoning_tokens: int = 0,
        total_tokens: int = 0,
        latency_ms: int = 0,
        error_code: str | None = None,
    ) -> ModelCall:
        call = ModelCall(
            task_run_id=task_run_id,
            skill_run_id=skill_run_id,
            response_id=response_id,
            model=model,
            reasoning_effort=reasoning_effort,
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            status=status,
            error_code=error_code,
        )
        self.session.add(call)
        self.session.flush()
        return call

    def record_image_call(
        self,
        *,
        model: str,
        prompt: str,
        size: str,
        quality: str,
        response_id: str | None = None,
        task_id: str | None = None,
        task_run_id: str | None = None,
        reference_file_ids: list[str] | None = None,
        usage: dict | None = None,
        attempt: int = 1,
        accepted: bool = False,
    ) -> ImageCall:
        call = ImageCall(
            task_id=task_id,
            task_run_id=task_run_id,
            response_id=response_id,
            model=model,
            prompt=prompt,
            size=size,
            quality=quality,
            reference_file_ids_json=reference_file_ids or [],
            usage_json=usage or {},
            attempt=attempt,
            accepted=accepted,
        )
        self.session.add(call)
        self.session.flush()
        return call
