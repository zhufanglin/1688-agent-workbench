from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select


class FakeChatMessage:
    """chat.completions 返回里 `choices[0].message` 的形状。"""

    def __init__(self, content: str, tool_calls=None) -> None:
        self.content = content
        self.tool_calls = tool_calls or []


class FakeChatCompletions:
    def __init__(self, failures: list[Exception] | None = None, message=None) -> None:
        self.requests: list[dict] = []
        self.failures = list(failures or [])
        self.message = message

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        message = self.message or FakeChatMessage(content="已提取采购需求")
        return SimpleNamespace(
            id="resp_123",
            model=kwargs["model"],
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=SimpleNamespace(
                prompt_tokens=100,
                completion_tokens=40,
                total_tokens=150,
                prompt_tokens_details=SimpleNamespace(cached_tokens=20),
                completion_tokens_details=SimpleNamespace(reasoning_tokens=10),
            ),
        )


class FakeOpenAI:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=FakeChatCompletions())


class GatewayError(Exception):
    def __init__(self, message: str, status_code: int, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def _settings(tmp_path: Path):
    from app.config import Settings
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
    )


def _request(model_mode: str = "manual-glm", reasoning_effort: str = "low",
             content: object = "提取采购需求"):
    from app.domain.schemas import ModelRunRequest
    return ModelRunRequest(
        conversation_id="conversation-1",
        model_mode=model_mode,
        reasoning_effort=reasoning_effort,
        input_items=[{"role": "user", "content": content}],
        safety_identifier="safe-user-1",
    )


def _gateway(client, settings, session):
    from app.repositories.usage import UsageRepository
    from app.services.model_gateway import ModelGateway
    from app.services.usage_recorder import UsageRecorder
    return ModelGateway(
        client=client,
        settings=settings,
        usage_recorder=UsageRecorder(UsageRepository(session)),
        sleep=lambda _: None,
    )


def test_manual_mode_maps_model_and_records_raw_usage(tmp_path: Path) -> None:
    from app.database import create_engine_and_session
    from app.domain.models import Base, ModelCall

    settings = _settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    fake_openai = FakeOpenAI()

    with session_factory() as session:
        gateway = _gateway(fake_openai, settings, session)
        result = gateway.run(_request())
        session.commit()
        saved_call = session.scalar(select(ModelCall))

    request = fake_openai.chat.completions.requests[0]
    assert request["model"] == "glm-5-3-flash-260828"
    # GLM 走方舟 chat 协议：用 messages，不是 responses 的 input。
    assert "messages" in request and "input" not in request
    assert request["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning" not in request
    assert "safety_identifier" not in request
    assert result.model == "glm-5-3-flash-260828"
    assert result.output_text == "已提取采购需求"
    assert result.tool_calls == []
    assert result.usage.model_dump() == {
        "input_tokens": 100,
        "cached_input_tokens": 20,
        "output_tokens": 40,
        "reasoning_tokens": 10,
        "total_tokens": 150,
    }
    assert saved_call is not None
    assert saved_call.response_id == "resp_123"
    assert saved_call.total_tokens == 150


def test_retryable_failure_uses_two_bounded_retries(tmp_path: Path) -> None:
    from app.database import create_engine_and_session
    from app.domain.models import Base

    settings = _settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    completions = FakeChatCompletions(
        [
            GatewayError("rate limited", 429, "rate_limit"),
            GatewayError("server unavailable", 503, "server_error"),
        ]
    )
    delays: list[float] = []

    with session_factory() as session:
        gateway = _gateway(SimpleNamespace(chat=SimpleNamespace(completions=completions)),
                           settings, session)
        gateway.sleep = delays.append
        result = gateway.run(_request())

    assert result.output_text == "已提取采购需求"
    assert len(completions.requests) == 3
    assert delays == [0.5, 1.5]


def test_non_retryable_failure_is_recorded_once_and_reraised(tmp_path: Path) -> None:
    from app.database import create_engine_and_session
    from app.domain.enums import RunStatus
    from app.domain.models import Base, ModelCall

    settings = _settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    completions = FakeChatCompletions([GatewayError("invalid request", 400, "bad_request")])
    slept: list[float] = []

    with session_factory() as session:
        gateway = _gateway(SimpleNamespace(chat=SimpleNamespace(completions=completions)),
                           settings, session)
        gateway.sleep = slept.append
        with pytest.raises(GatewayError, match="invalid request"):
            gateway.run(_request())
        session.commit()
        saved_call = session.scalar(select(ModelCall))

    assert len(completions.requests) == 1
    assert slept == []
    assert saved_call is not None
    assert saved_call.status == RunStatus.FAILED
    assert saved_call.error_code == "bad_request"


def test_unsupported_reasoning_effort_is_rejected_before_paid_call(tmp_path: Path) -> None:
    from app.database import create_engine_and_session
    from app.domain.models import Base

    settings = _settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    fake_openai = FakeOpenAI()

    with session_factory() as session:
        gateway = _gateway(fake_openai, settings, session)
        with pytest.raises(ValueError, match="manual-glm.*ultra"):
            gateway.run(_request(reasoning_effort="ultra"))

    assert fake_openai.chat.completions.requests == []


def test_oversized_text_input_is_rejected_before_paid_call(tmp_path: Path) -> None:
    from app.database import create_engine_and_session
    from app.domain.models import Base

    settings = _settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    fake_openai = FakeOpenAI()

    with session_factory() as session:
        gateway = _gateway(fake_openai, settings, session)
        with pytest.raises(ValueError, match="32 KiB"):
            gateway.run(_request(content="长" * 12000))

    assert fake_openai.chat.completions.requests == []


def test_image_input_is_rejected_on_text_gateway(tmp_path: Path) -> None:
    from app.database import create_engine_and_session
    from app.domain.models import Base

    settings = _settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    fake_openai = FakeOpenAI()
    payload = [{"role": "user", "content": [{"type": "input_image",
                                            "image_url": "https://example.com/i.png"}]}]

    with session_factory() as session:
        gateway = _gateway(fake_openai, settings, session)
        with pytest.raises(ValueError, match="纯文本"):
            gateway.run(_request(content=payload))

    assert fake_openai.chat.completions.requests == []
