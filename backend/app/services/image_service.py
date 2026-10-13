from __future__ import annotations

import base64
from time import perf_counter, sleep as default_sleep
from typing import Callable, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.enums import FileStatus, RunStatus
from app.domain.models import AuditLog, ImageCall, StoredFile
from app.repositories.tasks import TaskRepository
from app.services.file_store import FileStore, signature_matches


class ImageGenerateRequest(BaseModel):
    task_id: str
    prompt: str = Field(min_length=1)
    size: Literal["1024x1024", "1536x1024", "1024x1536"]
    quality: Literal["low", "medium", "high"]
    reference_file_ids: list[str] = Field(default_factory=list)
    slot_key: str = Field(min_length=1)
    parent_image_call_id: str | None = None


class ImageRunResult(BaseModel):
    image_call_id: str
    file_id: str
    slot_key: str
    version: int
    accepted: bool
    usage: dict


class ImageResponsePersistenceError(ValueError):
    """The provider returned a response, so retrying could incur another charge."""

    def __init__(self, message: str, *, response_id: str | None = None) -> None:
        super().__init__(message)
        self.response_id = response_id


class ImageService:
    def __init__(
        self,
        client,
        settings: Settings,
        session: Session,
        sleep: Callable[[float], None] = default_sleep,
    ) -> None:
        self.client = client
        self.settings = settings
        self.session = session
        self.sleep = sleep
        self.file_store = FileStore(settings, session)

    def generate(
        self,
        request: ImageGenerateRequest,
        *,
        actor_id: str,
        task_run_id: str | None = None,
    ) -> ImageRunResult:
        if TaskRepository(self.session).get_for_user(request.task_id, actor_id) is None:
            raise LookupError(f"task {request.task_id} was not found")
        reference_files = self._owned_reference_files(request.reference_file_ids, actor_id)
        reference_images = [
            "data:"
            f"{stored.mime_type};base64,"
            f"{base64.b64encode(self.file_store.resolve(stored).read_bytes()).decode()}"
            for stored in reference_files
        ]
        version = (self.session.scalar(
            select(func.max(ImageCall.version)).where(
                ImageCall.task_id == request.task_id,
                ImageCall.slot_key == request.slot_key,
            )
        ) or 0) + 1
        started = perf_counter()
        response_id = None
        response, attempt = self._call_images_with_retry(request, reference_images)
        try:
            latency_ms = round((perf_counter() - started) * 1000)
            response_id = getattr(response, "id", None)
            if not response.data or not response.data[0].b64_json:
                raise ValueError("image response did not contain image bytes")
            image_bytes = base64.b64decode(response.data[0].b64_json, validate=True)
            suffix, mime_type = self._generated_image_format(image_bytes)
            stored = self.file_store.save_generated(
                image_bytes,
                user_id=actor_id,
                original_name=f"{request.slot_key}-v{version}{suffix}",
                suffix=suffix,
                mime_type=mime_type,
            )
            usage = self._usage_dict(getattr(response, "usage", None))
            image_call = ImageCall(
                task_id=request.task_id,
                task_run_id=task_run_id,
                response_id=response_id,
                model=self.settings.image_model,
                prompt=request.prompt,
                size=request.size,
                quality=request.quality,
                reference_file_ids_json=request.reference_file_ids,
                usage_json=usage,
                attempt=attempt,
                accepted=False,
                output_file_id=stored.id,
                slot_key=request.slot_key,
                version=version,
                parent_image_call_id=request.parent_image_call_id,
                latency_ms=latency_ms,
                status=RunStatus.COMPLETED,
                review_status="pending",
            )
            self.session.add(image_call)
            self.session.flush()
            return ImageRunResult(
                image_call_id=image_call.id,
                file_id=stored.id,
                slot_key=request.slot_key,
                version=version,
                accepted=False,
                usage=usage,
            )
        except Exception as error:
            raise ImageResponsePersistenceError(
                f"image response received but local persistence failed: {error}",
                response_id=response_id,
            ) from error

    def accept(self, image_call_id: str, *, actor_id: str) -> ImageCall:
        target = self.session.get(ImageCall, image_call_id)
        if target is None:
            raise LookupError(f"image call {image_call_id} was not found")
        siblings = self.session.scalars(
            select(ImageCall).where(
                ImageCall.task_id == target.task_id,
                ImageCall.slot_key == target.slot_key,
            )
        )
        for item in siblings:
            item.accepted = False
            if item.review_status == "accepted":
                item.review_status = "pending"
        target.accepted = True
        target.review_status = "accepted"
        self.session.add(AuditLog(actor_id=actor_id, action="image.accepted", target_type="image_call", target_id=target.id, details_json={"slot_key": target.slot_key, "version": target.version}))
        self.session.flush()
        return target

    def reject(self, image_call_id: str, *, actor_id: str) -> ImageCall:
        target = self.session.get(ImageCall, image_call_id)
        if target is None:
            raise LookupError(f"image call {image_call_id} was not found")
        target.accepted = False
        target.review_status = "rejected"
        self.session.add(AuditLog(actor_id=actor_id, action="image.rejected", target_type="image_call", target_id=target.id, details_json={"slot_key": target.slot_key, "version": target.version}))
        self.session.flush()
        return target

    def _call_images_with_retry(
        self,
        request: ImageGenerateRequest,
        reference_images: list[str],
    ):
        delays = (0.5, 1.5)
        for attempt in range(1, len(delays) + 2):
            try:
                return self._call_images(request, reference_images), attempt
            except Exception as error:
                if attempt > len(delays) or not self.is_retryable_error(error):
                    raise
                self.sleep(delays[attempt - 1])
        raise RuntimeError("unreachable image retry state")

    def _call_images(
        self,
        request: ImageGenerateRequest,
        reference_images: list[str],
    ):
        size_map = {
            "1024x1024": "2048x2048",
            "1536x1024": "2304x1536",
            "1024x1536": "1536x2304",
        }
        kwargs = {
            "model": self.settings.image_model,
            "prompt": request.prompt,
            "size": size_map[request.size],
            "response_format": "b64_json",
            "extra_body": {"watermark": False},
        }
        if not reference_images:
            return self.client.images.generate(**kwargs)
        kwargs["extra_body"]["image"] = reference_images
        return self.client.images.generate(**kwargs)

    def _owned_reference_files(
        self,
        reference_file_ids: list[str],
        actor_id: str,
    ) -> list[StoredFile]:
        if not reference_file_ids:
            return []
        unique_ids = set(reference_file_ids)
        statement = select(StoredFile).where(
            StoredFile.id.in_(unique_ids),
            StoredFile.user_id == actor_id,
            StoredFile.status == FileStatus.READY,
        )
        by_id = {stored.id: stored for stored in self.session.scalars(statement)}
        for file_id in reference_file_ids:
            if file_id not in by_id:
                raise LookupError(f"reference file {file_id} was not found")
        return [by_id[file_id] for file_id in reference_file_ids]

    @staticmethod
    def is_retryable_error(error: Exception) -> bool:
        status_code = getattr(error, "status_code", None)
        if status_code in {408, 409, 429}:
            return True
        if isinstance(status_code, int) and status_code >= 500:
            return True
        return isinstance(error, (ConnectionError, TimeoutError))

    @staticmethod
    def _usage_dict(usage) -> dict:
        if usage is None:
            return {}
        if isinstance(usage, dict):
            return usage
        model_dump = getattr(usage, "model_dump", None)
        return model_dump(mode="json") if model_dump else {}

    @staticmethod
    def _generated_image_format(data: bytes) -> tuple[str, str]:
        for suffix, mime_type in (
            (".png", "image/png"),
            (".jpg", "image/jpeg"),
            (".webp", "image/webp"),
        ):
            if signature_matches(suffix, data[:32]):
                return suffix, mime_type
        raise ValueError("generated image format is unsupported")
