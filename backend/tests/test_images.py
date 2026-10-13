from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"generated-pilot-image"
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"generated-pilot-image"


class FakeImages:
    def __init__(self) -> None:
        self.generate_requests = []
        self.edit_requests = []

    def generate(self, **kwargs):
        self.generate_requests.append(kwargs)
        return SimpleNamespace(
            created=1_788_000_000,
            data=[SimpleNamespace(b64_json=base64.b64encode(PNG_BYTES).decode())],
            usage=SimpleNamespace(model_dump=lambda mode=None: {"input_tokens": 12, "output_tokens": 100}),
        )

    def edit(self, **kwargs):
        self.edit_requests.append(kwargs)
        return self.generate(**kwargs)


class RetryableImageError(RuntimeError):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"image endpoint returned {status_code}")
        self.status_code = status_code


class FlakyImages(FakeImages):
    def __init__(self, failures: list[Exception]) -> None:
        super().__init__()
        self.failures = failures

    def generate(self, **kwargs):
        self.generate_requests.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        return SimpleNamespace(
            id="img-response-1",
            data=[SimpleNamespace(b64_json=base64.b64encode(PNG_BYTES).decode())],
            usage={"input_tokens": 12, "output_tokens": 100},
        )


def build_service(tmp_path: Path):
    try:
        from app.services.image_service import ImageService
    except ModuleNotFoundError:
        ImageService = None
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.enums import TaskStatus
    from app.domain.models import Base, Task, User

    assert ImageService is not None, "image service is missing"
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    session = session_factory()
    session.add(User(id="pilot", display_name="试用用户"))
    task = Task(user_id="pilot", title="生成商品主图", status=TaskStatus.RUNNING)
    session.add(task)
    session.commit()
    images = FakeImages()
    return ImageService(SimpleNamespace(images=images), settings, session), session, task, images


def test_generations_are_versioned_and_new_acceptance_replaces_old(tmp_path: Path) -> None:
    from app.domain.models import ImageCall, StoredFile
    from app.services.image_service import ImageGenerateRequest

    service, session, task, images = build_service(tmp_path)
    request = ImageGenerateRequest(
        task_id=task.id,
        prompt="白底保温杯主图，保持真实商品结构",
        size="1024x1024",
        quality="medium",
        reference_file_ids=[],
        slot_key="main-1",
    )
    first = service.generate(request, actor_id="pilot")
    second = service.generate(request, actor_id="pilot")
    service.accept(first.image_call_id, actor_id="pilot")
    service.accept(second.image_call_id, actor_id="pilot")
    session.commit()

    calls = list(session.scalars(select(ImageCall).order_by(ImageCall.version)))
    output_file = session.get(StoredFile, second.file_id)
    assert first.version == 1 and second.version == 2
    assert [item.accepted for item in calls] == [False, True]
    assert output_file is not None
    assert (service.file_store.resolve(output_file)).read_bytes() == PNG_BYTES
    assert images.generate_requests[0]["model"] == "doubao-seedream-5-0-260128"
    assert images.generate_requests[0]["response_format"] == "b64_json"
    assert images.generate_requests[0]["size"] == "2048x2048"
    assert "quality" not in images.generate_requests[0]
    session.close()


def test_seedream_jpeg_response_is_stored_with_matching_extension_and_mime(tmp_path: Path) -> None:
    from app.domain.models import StoredFile
    from app.services.image_service import ImageGenerateRequest

    service, session, task, images = build_service(tmp_path)
    images.generate = lambda **_: SimpleNamespace(
        data=[SimpleNamespace(b64_json=base64.b64encode(JPEG_BYTES).decode())],
        usage={"generated_images": 1},
    )

    result = service.generate(ImageGenerateRequest(
        task_id=task.id,
        prompt="白底商品主图",
        size="1024x1024",
        quality="low",
        slot_key="main-jpeg",
    ), actor_id="pilot")

    output_file = session.get(StoredFile, result.file_id)
    assert output_file is not None
    assert output_file.original_name.endswith(".jpg")
    assert output_file.stored_name.endswith(".jpg")
    assert output_file.mime_type == "image/jpeg"
    assert service.file_store.resolve(output_file).read_bytes() == JPEG_BYTES
    session.close()


def test_image_api_generates_lists_and_accepts_version(tmp_path: Path) -> None:
    from app.config import Settings
    from app.domain.enums import TaskStatus
    from app.domain.models import Task
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    images = FakeImages()
    app = create_app(
        settings,
        model_gateway_factory=lambda _: None,
        image_client=SimpleNamespace(images=images),
    )
    with TestClient(app) as client:
        with app.state.session_factory() as session:
            task = Task(user_id="pilot", title="生成主图", status=TaskStatus.RUNNING)
            session.add(task)
            session.commit()
            task_id = task.id
        generated = client.post("/api/images/generate", json={
            "task_id": task_id,
            "prompt": "白底保温杯主图",
            "size": "1024x1024",
            "quality": "low",
            "reference_file_ids": [],
            "slot_key": "main-1",
        })
        accepted = client.post(f"/api/images/{generated.json()['image_call_id']}/accept")
        listed = client.get(f"/api/images?task_id={task_id}&slot_key=main-1")

    assert generated.status_code == 201
    assert generated.json()["file_url"].endswith("/content")
    assert accepted.status_code == 200
    assert accepted.json()["review_status"] == "accepted"
    assert listed.json()[0]["accepted"] is True


def test_image_generation_retries_only_transient_failures(tmp_path: Path) -> None:
    from app.services.image_service import ImageGenerateRequest, ImageService

    service, session, task, _ = build_service(tmp_path)
    delays: list[float] = []
    images = FlakyImages([RetryableImageError(429), RetryableImageError(503)])
    service = ImageService(
        SimpleNamespace(images=images),
        service.settings,
        session,
        sleep=delays.append,
    )
    result = service.generate(ImageGenerateRequest(
        task_id=task.id,
        prompt="白底商品主图",
        size="1024x1024",
        quality="low",
        slot_key="main-1",
    ), actor_id="pilot")

    assert result.version == 1
    assert len(images.generate_requests) == 3
    assert delays == [0.5, 1.5]
    session.close()


def test_image_edit_uses_uploaded_references_with_high_fidelity(tmp_path: Path) -> None:
    from app.services.image_service import ImageGenerateRequest

    service, session, task, images = build_service(tmp_path)
    reference = service.file_store.save_generated(
        PNG_BYTES,
        user_id="pilot",
        original_name="reference.png",
    )
    session.commit()
    service.generate(ImageGenerateRequest(
        task_id=task.id,
        prompt="保持杯身结构，改为自然厨房背景",
        size="1024x1024",
        quality="medium",
        reference_file_ids=[reference.id],
        slot_key="main-2",
    ), actor_id="pilot")

    assert len(images.edit_requests) == 0
    assert len(images.generate_requests) == 1
    assert len(images.generate_requests[0]["extra_body"]["image"]) == 1
    assert images.generate_requests[0]["extra_body"]["image"][0].startswith("data:image/png;base64,")
    session.close()


def test_image_generation_rejects_foreign_reference_before_provider_call(
    tmp_path: Path,
) -> None:
    """An owned task must not disclose another user's private file to the provider."""
    from app.domain.models import User
    from app.services.image_service import ImageGenerateRequest

    service, session, task, images = build_service(tmp_path)
    session.add(User(id="other", display_name="另一位用户"))
    session.flush()
    foreign = service.file_store.save_generated(
        PNG_BYTES,
        user_id="other",
        original_name="private-reference.png",
    )
    session.commit()

    with pytest.raises(LookupError, match=f"reference file {foreign.id} was not found"):
        service.generate(
            ImageGenerateRequest(
                task_id=task.id,
                prompt="使用私有参考图生成商品主图",
                size="1024x1024",
                quality="medium",
                reference_file_ids=[foreign.id],
                slot_key="main-private",
            ),
            actor_id="pilot",
        )

    assert images.generate_requests == []
    session.close()


def test_image_response_without_bytes_fails_without_saving_output(tmp_path: Path) -> None:
    from app.domain.models import ImageCall, StoredFile
    from app.services.image_service import (
        ImageGenerateRequest,
        ImageResponsePersistenceError,
        ImageService,
    )

    service, session, task, _ = build_service(tmp_path)
    empty_images = SimpleNamespace(
        generate=lambda **_: SimpleNamespace(data=[], usage={}),
        edit=lambda **_: SimpleNamespace(data=[], usage={}),
    )
    service = ImageService(SimpleNamespace(images=empty_images), service.settings, session)

    try:
        service.generate(ImageGenerateRequest(
            task_id=task.id,
            prompt="不完整响应",
            size="1024x1024",
            quality="low",
            slot_key="main-3",
        ), actor_id="pilot")
    except ValueError as error:
        assert isinstance(error, ImageResponsePersistenceError)
        assert "did not contain image bytes" in str(error)
    else:
        raise AssertionError("missing image bytes should fail")

    assert session.scalar(select(ImageCall)) is None
    assert session.scalar(select(StoredFile)) is None
    session.close()


def test_images_are_listed_and_reviewed_only_by_the_task_owner(tmp_path: Path) -> None:
    from app.config import Settings
    from app.domain.enums import RunStatus, TaskStatus
    from app.domain.models import ImageCall, Task, User
    from app.main import create_app
    from app.services.session_service import COOKIE_NAME, create_session_cookie

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=True,
    )
    images = FakeImages()
    app = create_app(settings, model_gateway_factory=lambda _: None, image_client=SimpleNamespace(images=images))
    with TestClient(app) as client:
        with app.state.session_factory() as session:
            session.add(User(id="other", display_name="另一位用户"))
            owned_task = Task(user_id="other", title="我的图片", status=TaskStatus.RUNNING)
            foreign_task = Task(user_id="pilot", title="他人的图片", status=TaskStatus.RUNNING)
            session.add_all([owned_task, foreign_task])
            session.flush()
            owned = ImageCall(
                task_id=owned_task.id,
                model="test-image-model",
                prompt="我的图片",
                size="1024x1024",
                quality="low",
                status=RunStatus.COMPLETED,
            )
            foreign = ImageCall(
                task_id=foreign_task.id,
                model="test-image-model",
                prompt="他人的图片",
                size="1024x1024",
                quality="low",
                status=RunStatus.COMPLETED,
            )
            session.add_all([owned, foreign])
            session.commit()
            owned_task_id, foreign_task_id, foreign_id = owned_task.id, foreign_task.id, foreign.id

        client.cookies.set(COOKIE_NAME, create_session_cookie(settings, "other"))
        listed = client.get(f"/api/images?task_id={owned_task_id}")
        generated = client.post("/api/images/generate", json={
            "task_id": foreign_task_id,
            "prompt": "Foreign image request",
            "size": "1024x1024",
            "quality": "low",
            "reference_file_ids": [],
            "slot_key": "main-1",
        })
        accepted = client.post(f"/api/images/{foreign_id}/accept")
        rejected = client.post(f"/api/images/{foreign_id}/reject")

    assert len(listed.json()) == 1
    assert generated.status_code == 404
    assert images.generate_requests == []
    assert accepted.status_code == 404
    assert rejected.status_code == 404
