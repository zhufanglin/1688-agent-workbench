from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, inspect, select
from fastapi.testclient import TestClient


def test_task_and_audit_survive_new_session(tmp_path: Path) -> None:
    try:
        from app.config import Settings
        from app.database import create_engine_and_session
        from app.domain.enums import TaskStatus
        from app.domain.models import AuditLog, Base, Task
    except ModuleNotFoundError:
        AuditLog = Base = Task = TaskStatus = None

    assert all(item is not None for item in (AuditLog, Base, Task, TaskStatus)), (
        "persistent domain models are missing"
    )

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

    with session_factory() as first:
        task = Task(
            user_id="pilot",
            title="整理保温杯资料",
            status=TaskStatus.RUNNING,
            input_json={"sku": "CUP-001"},
        )
        first.add(task)
        first.flush()
        task_id = task.id
        first.add(
            AuditLog(
                actor_id="pilot",
                action="task.created",
                target_type="task",
                target_id=task.id,
                details_json={"source": "test"},
            )
        )
        first.commit()

    with session_factory() as second:
        saved = second.get(Task, task_id)
        audit_count = second.scalar(select(func.count(AuditLog.id)))

    assert saved is not None
    assert saved.title == "整理保温杯资料"
    assert saved.input_json == {"sku": "CUP-001"}
    assert audit_count == 1


def test_schema_creates_every_pilot_table(tmp_path: Path) -> None:
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.models import Base

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    engine, _ = create_engine_and_session(settings)
    Base.metadata.create_all(engine)

    assert set(inspect(engine).get_table_names()) == {
        "audit_logs",
        "confirmation_requests",
        "conversations",
        "files",
        "image_calls",
        "messages",
        "model_calls",
        "price_snapshots",
        "skill_runs",
        "task_runs",
        "tasks",
        "usage_reconciliations",
        "users",
    }


def test_application_startup_creates_schema_and_seeds_pilot_user(tmp_path: Path) -> None:
    from app.config import Settings
    from app.domain.models import User
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    app = create_app(settings)

    with TestClient(app):
        pass

    with app.state.session_factory() as session:
        user = session.get(User, "pilot")

    assert user is not None
    assert user.display_name == "试用用户"


def test_conversation_repository_stages_messages_without_committing(tmp_path: Path) -> None:
    try:
        from app.repositories.conversations import ConversationRepository
    except ModuleNotFoundError:
        ConversationRepository = None
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.enums import MessageRole, ModelMode
    from app.domain.models import Base, Conversation, User

    assert ConversationRepository is not None, "conversation repository is missing"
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
    with session_factory() as setup:
        setup.add(User(id="pilot", display_name="试用用户"))
        setup.commit()

    with session_factory() as staged:
        repository = ConversationRepository(staged)
        conversation = repository.create(
            user_id="pilot",
            title="供应商比较",
            model_mode=ModelMode.MANUAL_GLM,
        )
        repository.append_message(
            conversation.id,
            MessageRole.USER,
            {"text": "比较三家供应商"},
        )
        assert [item.content_json for item in repository.list_messages(conversation.id)] == [
            {"text": "比较三家供应商"}
        ]

    with session_factory() as check:
        assert check.get(Conversation, conversation.id) is None


def test_task_repository_increments_attempts_and_finishes_task(tmp_path: Path) -> None:
    try:
        from app.repositories.tasks import TaskRepository
    except ModuleNotFoundError:
        TaskRepository = None
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.enums import RunStatus, TaskStatus
    from app.domain.models import Base, User

    assert TaskRepository is not None, "task repository is missing"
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
    with session_factory() as session:
        session.add(User(id="pilot", display_name="试用用户"))
        session.commit()

        repository = TaskRepository(session)
        task = repository.create(
            user_id="pilot",
            title="整理商品资料",
            skill_name="product_data_prepare",
            input_data={"file_ids": ["f1"]},
        )
        first_run = repository.start_run(task.id)
        repository.finish_run(
            first_run.id,
            RunStatus.FAILED,
            error={"code": "temporary_failure"},
        )
        second_run = repository.start_run(task.id)
        repository.finish_run(
            second_run.id,
            RunStatus.COMPLETED,
            output={"product": {"name": "保温杯"}},
        )
        session.commit()

    assert first_run.attempt == 1
    assert second_run.attempt == 2
    assert task.status == TaskStatus.COMPLETED
    assert task.output_json == {"product": {"name": "保温杯"}}


def test_confirmation_repository_reads_pending_snapshot(tmp_path: Path) -> None:
    try:
        from app.repositories.confirmations import ConfirmationRepository
    except ModuleNotFoundError:
        ConfirmationRepository = None
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.enums import ConfirmationStatus, RiskLevel, TaskStatus
    from app.domain.models import Base, ConfirmationRequest, Task, User

    assert ConfirmationRepository is not None, "confirmation repository is missing"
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
    with session_factory() as session:
        session.add(User(id="pilot", display_name="试用用户"))
        task = Task(user_id="pilot", title="发布商品", status=TaskStatus.WAITING_CONFIRMATION)
        session.add(task)
        session.flush()
        pending = ConfirmationRequest(
            task_id=task.id,
            action_type="listing.publish",
            risk_level=RiskLevel.HIGH,
            summary="发布一条商品信息",
            payload_json={"title": "保温杯"},
            status=ConfirmationStatus.PENDING,
            version=1,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        session.add(pending)
        session.commit()

        saved = ConfirmationRepository(session).get_for_update(pending.id)

    assert saved is not None
    assert saved.payload_json == {"title": "保温杯"}
    assert saved.version == 1


def test_usage_repository_records_raw_text_and_image_usage(tmp_path: Path) -> None:
    try:
        from app.repositories.usage import UsageRepository
    except ModuleNotFoundError:
        UsageRepository = None
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.enums import RunStatus
    from app.domain.models import Base

    assert UsageRepository is not None, "usage repository is missing"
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
    with session_factory() as session:
        repository = UsageRepository(session)
        text_call = repository.record_model_call(
            model="gpt-5.6-luna",
            reasoning_effort="low",
            response_id="resp_123",
            status=RunStatus.COMPLETED,
            input_tokens=100,
            cached_input_tokens=20,
            output_tokens=40,
            reasoning_tokens=10,
            total_tokens=150,
            latency_ms=800,
        )
        image_call = repository.record_image_call(
            model="gpt-image-2",
            prompt="白底保温杯主图",
            size="1024x1024",
            quality="medium",
            response_id="img_123",
            usage={"images": 1},
        )

    assert text_call.total_tokens == 150
    assert text_call.cached_input_tokens == 20
    assert image_call.usage_json == {"images": 1}
