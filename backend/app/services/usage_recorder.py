from app.domain.enums import RunStatus
from app.domain.schemas import ModelRunRequest, ModelRunResult
from app.repositories.usage import UsageRepository


class UsageRecorder:
    def __init__(self, repository: UsageRepository) -> None:
        self.repository = repository

    def record_success(
        self,
        request: ModelRunRequest,
        result: ModelRunResult,
    ):
        usage = result.usage
        return self.repository.record_model_call(
            task_run_id=request.task_run_id,
            skill_run_id=request.skill_run_id,
            response_id=result.response_id,
            model=result.model,
            reasoning_effort=request.reasoning_effort,
            input_tokens=usage.input_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            output_tokens=usage.output_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            total_tokens=usage.total_tokens,
            latency_ms=result.latency_ms,
            status=RunStatus.COMPLETED,
        )

    def record_failure(
        self,
        request: ModelRunRequest,
        *,
        model: str,
        latency_ms: int,
        error_code: str,
    ):
        return self.repository.record_model_call(
            task_run_id=request.task_run_id,
            skill_run_id=request.skill_run_id,
            model=model,
            reasoning_effort=request.reasoning_effort,
            latency_ms=latency_ms,
            status=RunStatus.FAILED,
            error_code=error_code,
        )
