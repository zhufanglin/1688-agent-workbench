from __future__ import annotations

from time import perf_counter, sleep as default_sleep
from types import SimpleNamespace
from typing import Callable
import json

from app.config import Settings
from app.domain.enums import ModelMode
from app.domain.schemas import ModelRunRequest, ModelRunResult, ToolCall, UsageBreakdown
from app.services.usage_recorder import UsageRecorder


#: 中立对话条目里**允许出现**的键。工具往返（要工具 / 工具结果）也算"纯文本"这一档 ——
#: 图片仍然不许走这条路（那是独立生图流程）。原来那句判断只放行 `role`+`content`，
#: 一带上 `tool_calls` 就会被当成"非纯文本"拒掉。
ALLOWED_INPUT_KEYS = {"role", "content", "tool_calls", "tool_call_id", "name"}


def _arguments_text(value: object) -> str:
    if value is None:
        return "{}"
    if isinstance(value, str):
        return value or "{}"
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return "{}"


def _chat_tools(tools: list[dict]) -> list[dict] | None:
    """`tools` → **chat.completions 风格**（GLM 走这条）：外面多包一层 `function`。"""
    if not tools:
        return None
    return [
        {"type": "function",
         "function": {"name": str(tool.get("name") or ""),
                      "description": str(tool.get("description") or ""),
                      "parameters": tool.get("parameters")
                      or {"type": "object", "properties": {}}}}
        for tool in tools if tool.get("name")
    ] or None


def _chat_messages(items: list[dict]) -> list[dict]:
    """中立对话条目 → **chat.completions 的 messages**。

    ★ 形状是真接口量出来的：assistant 那条要带上 `tool_calls`
      （`{"id","type":"function","function":{"name","arguments"}}`），
      工具结果那条是 `{"role":"tool","tool_call_id":...,"content":...}`。
    """
    out: list[dict] = []
    for item in items:
        role = item.get("role")
        if role == "tool":
            out.append({"role": "tool",
                        "tool_call_id": str(item.get("tool_call_id") or ""),
                        "content": str(item.get("content") or "")})
            continue
        tool_calls = item.get("tool_calls")
        if role == "assistant" and tool_calls:
            out.append({"role": "assistant", "content": item.get("content") or None,
                        "tool_calls": [
                            {"id": str(call.get("id") or ""), "type": "function",
                             "function": {"name": str(call.get("name") or ""),
                                          "arguments": _arguments_text(call.get("arguments"))}}
                            for call in tool_calls]})
            continue
        out.append({"role": role, "content": item.get("content") or ""})
    return out


def _tool_calls_from_chat(message) -> list[ToolCall]:
    """chat.completions 返回里 `message.tool_calls`（`finish_reason` 会是 `tool_calls`）。"""
    calls: list[ToolCall] = []
    for call in (getattr(message, "tool_calls", None) or []):
        function = getattr(call, "function", None)
        calls.append(ToolCall(
            id=str(getattr(call, "id", None) or ""),
            name=str(getattr(function, "name", None) or ""),
            arguments=_arguments_text(getattr(function, "arguments", None)),
        ))
    return calls


class ModelGateway:
    def __init__(
        self,
        *,
        client,
        settings: Settings,
        usage_recorder: UsageRecorder,
        sleep: Callable[[float], None] = default_sleep,
        budget_guard=None,
    ) -> None:
        self.client = client
        self.settings = settings
        self.usage_recorder = usage_recorder
        self.sleep = sleep
        # W2 线调用方会传预算守卫；网关当前不做预算拦截（语义待 W2 定），先接住保持签名兼容。
        self.budget_guard = budget_guard

    def run(self, request: ModelRunRequest) -> ModelRunResult:
        self._validate_reasoning_effort(request)
        model = self._model_for_mode(request.model_mode)
        started = perf_counter()
        response = None
        tool_calls: list[ToolCall] = []
        retry_delays = (0.5, 1.5)
        if any(not isinstance(item.get("content", ""), str)
               or set(item) - ALLOWED_INPUT_KEYS
               for item in request.input_items):
            raise ValueError('本轮预算联调仅支持纯文本消息；图片请走独立生图流程。')
        if len(json.dumps(request.input_items, ensure_ascii=False).encode('utf-8')) > 32768:
            raise ValueError('本轮文本输入超过 32 KiB 安全上限，请缩短资料或开启新对话。')
        if self.budget_guard is not None:
            self.budget_guard.reserve('text', model, request.conversation_id or 'unassigned')
        for attempt in range(3):
            try:
                if request.model_mode != ModelMode.MANUAL_GLM:
                    # 豆包三档（luna/terra/sol）已连根拔掉，这里只剩 GLM 一条路。
                    raise ValueError(f'unsupported_model_mode:{request.model_mode.value}')
                # GLM 走方舟 chat 协议：chat.completions，不是 responses。
                raw = self.client.chat.completions.create(
                    model=model,
                    messages=_chat_messages(request.input_items),
                    max_tokens=4096,
                    **({'tools': _chat_tools(request.tools)} if request.tools else {}),
                    extra_body={'thinking': {'type': 'disabled'
                                             if request.reasoning_effort == 'low' else 'enabled'}},
                )
                message = raw.choices[0].message
                tool_calls = _tool_calls_from_chat(message)
                # ★ 只要工具调用、正文可能为空：原来这里直接判"GLM did not return text"会把它当失败。
                if not tool_calls and not message.content:
                    raise ValueError('GLM did not return text')
                u = raw.usage
                response = SimpleNamespace(
                    id=raw.id,
                    output_text=message.content or '',
                    status='completed' if raw.choices[0].finish_reason in ('stop', 'tool_calls')
                    else 'incomplete',
                    usage=SimpleNamespace(
                        input_tokens=u.prompt_tokens,
                        output_tokens=u.completion_tokens,
                        total_tokens=u.total_tokens,
                        input_tokens_details=getattr(u, 'prompt_tokens_details', None),
                    output_tokens_details=getattr(u, 'completion_tokens_details', None)),
                )
                break
            except Exception as error:
                can_retry = self._is_retryable(error) and attempt < len(retry_delays)
                if can_retry:
                    self.sleep(retry_delays[attempt])
                    continue
                latency_ms = round((perf_counter() - started) * 1000)
                self.usage_recorder.record_failure(
                    request,
                    model=model,
                    latency_ms=latency_ms,
                    error_code=str(getattr(error, "code", error.__class__.__name__)),
                )
                raise

        if response is None:
            raise RuntimeError("model call ended without a response")
        latency_ms = round((perf_counter() - started) * 1000)
        usage = response.usage
        input_details = getattr(usage, "input_tokens_details", None)
        output_details = getattr(usage, "output_tokens_details", None)
        result = ModelRunResult(
            response_id=response.id,
            model=model,
            output_text=response.output_text or '',
            usage=UsageBreakdown(
                input_tokens=usage.input_tokens,
                cached_input_tokens=getattr(input_details, "cached_tokens", 0) or 0,
                output_tokens=usage.output_tokens,
                reasoning_tokens=getattr(output_details, "reasoning_tokens", 0) or 0,
                total_tokens=usage.total_tokens,
            ),
            latency_ms=latency_ms,
            raw_status=response.status,
            tool_calls=tool_calls,
        )
        self.usage_recorder.record_success(request, result)
        return result

    def _model_for_mode(self, mode: ModelMode) -> str:
        models = {
            ModelMode.MANUAL_GLM: 'glm-5-3-flash-260828',
        }
        if mode not in models:
            raise ValueError("auto-preview does not execute a paid model call")
        return models[mode]

    @staticmethod
    def _validate_reasoning_effort(request: ModelRunRequest) -> None:
        supported = {
            ModelMode.MANUAL_GLM: {"low", "high"},
        }
        allowed = supported.get(request.model_mode)
        if allowed is not None and request.reasoning_effort not in allowed:
            raise ValueError(
                f"{request.model_mode.value} does not support {request.reasoning_effort} reasoning"
            )

    @staticmethod
    def _is_retryable(error: Exception) -> bool:
        status_code = getattr(error, "status_code", None)
        return status_code in {408, 429} or (
            isinstance(status_code, int) and status_code >= 500
        )
