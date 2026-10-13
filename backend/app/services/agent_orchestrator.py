from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from hashlib import sha256
import json
from typing import Annotated, Any
from uuid import NAMESPACE_URL, uuid5

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.agent_schemas import AgentIntent, AgentState, AgentStepState, AgentTurnResult
from app.domain.enums import ModelMode, RiskLevel, RunStatus, TaskStatus
from app.domain.models import ConfirmationRequest, SkillRun, Task, TaskRun, utc_now
from app.domain.schemas import ModelRunRequest, ReasoningEffort
from app.repositories.conversations import ConversationRepository
from app.repositories.tasks import TaskRepository
from app.services.confirmation_gate import (
    ConfirmationGate,
    parse_confirmation_command,
    parse_rejection_reason,
)
from app.services.agent_image_handler import (
    AgentImageHandler,
    IMAGE_EXECUTION_CLAIM_KEY,
    ImageApprovalRequired,
    ImageCallBeforeResponseError,
    ImageExecutionClaimInFlight,
)
from app.services.skill_registry import (
    AGENT_EXECUTION_METADATA_KEY,
    DedicatedSkillHandlerRequired,
    InvalidSkillOutput,
    SkillContext,
    SkillExecutor,
    UnknownSkillError,
    create_default_registry,
)
from app.services.image_service import ImageResponsePersistenceError
from app.services.workflow_registry import WorkflowDefinition, WorkflowTemplateRegistry
from app.skills.intent_extract import VERSION as INTENT_SKILL_VERSION


MAX_STEPS_PER_TURN = 5
RESUMABLE_TASK_STATUSES = {
    TaskStatus.QUEUED,
    TaskStatus.NEEDS_ATTENTION,
    TaskStatus.INTERRUPTED,
    TaskStatus.RUNNING,
}

# product_data_prepare 这类“以原始资料为输入”的步骤：执行后若输出仍带缺项
# （如“品牌”“容量”尚无法从资料确认），就把它当作一组“商品事实”逐轮追问。
# 用户一次补一部分时，补充内容追加回原始资料并重新执行该步骤，直到缺项收敛；
# 无法提供的项可明确回复跳过，用当前可确认结果收尾。
PRODUCT_FACTS_ASK_KIND = "product_source_facts"
PRODUCT_FACTS_SKILLS = frozenset({"product_data_prepare"})
PRODUCT_FACTS_SKIP_MARKERS = (
    "跳过这些缺失项",
    "跳过缺失项",
    "不补充了",
    "不用补了",
    "没有更多信息",
    "没有其他信息",
    "无法提供",
    "提供不了",
    "就这些",
    "先这样",
    "跳过",
)

# 将 Pydantic 校验错误中的英文 schema 键名映射为中文，避免在确认卡里显示英文
_FIELD_LABELS: dict[str, str] = {
    "product": "商品",
    "product_name": "商品名称",
    "attributes": "属性",
    "evidence": "证据",
    "missing_fields": "缺失字段",
    "items": "采购清单",
    "quantity_summary": "数量汇总",
    "target_price": "目标价格",
    "supplier_constraints": "供应商约束",
    "requirements": "需求",
    "requirement": "需求",
    "suppliers": "供应商",
    "category": "类目",
    "brand": "品牌",
    "model": "型号",
    "material": "材质",
    "color": "颜色",
    "size": "尺寸",
    "weight": "重量",
    "quantity": "数量",
    "price": "价格",
    "unit_price": "单价",
    "moq": "起订量",
    "supplier": "供应商",
    "delivery_time": "交期",
    "delivery_address": "发货地址",
    "shipping_address": "收货地址",
    "address": "地址",
    "contact": "联系人",
    "phone": "联系电话",
    "payment_terms": "付款方式",
    "specifications": "规格",
    "capacity": "容量",
    "voltage": "电压",
    "power": "功率",
    "electric_power": "电功率",
    "certification": "认证",
    "warranty": "质保",
    "origin": "产地",
    "packaging": "包装",
    "title": "标题",
    "selling_points": "卖点",
    "description_sections": "描述",
    "compliance_warnings": "合规风险",
    "images": "图片",
    "image": "图片",
    "file_ids": "文件",
    "existing_data": "已有数据",
    "text": "文本内容",
    "required_information": "必填信息",
    "goal": "目标",
    "scenario": "场景",
    "recipient": "收件人",
    "deadline": "截止日期",
    "expected_delivery": "期望交期",
    "budget": "预算",
    "remark": "备注",
    "description": "描述",
}

# ---- 主导模型上下文 / 自由对话 / 完成总结相关配置 ----
MAX_CONTEXT_MESSAGES = 8
CONTEXT_SUMMARY_MAX_CHARS = 1200
COMPLETION_OUTPUT_MAX_CHARS = 2000

CONVERSATIONAL_SYSTEM_PROMPT = (
    "你是在 1688 电商工作台为用户服务的业务 Agent，可以用中文做四类业务："
    "整理商品资料（基础信息、规格属性）、比较供应商（价格、起订量、交期、资质）、"
    "编制采购清单、店铺经营诊断。"
    "针对用户这条消息："
    "若是寒暄、闲聊、询问你是谁等，用自然、友好、口语化的中文直接回复，"
    "可以顺带问一句是否需要处理上面这些电商业务；"
    "若是补充某笔业务的缺失信息（如数量、收货地址、材质要求），"
    "确认信息并简要告知已记下；"
    "若是想做某类业务但还缺关键信息，用一两句话追问最必要的信息。"
    "不要机械地逐条罗列能力，不要复述本段说明，不要输出 JSON，直接给出回复正文。"
)

COMPLETION_SUMMARY_PROMPT = (
    "你是 1688 电商业务 Agent。系统刚刚为用户完成了一项业务任务，"
    "下面是该任务的目标与结构化结果。"
    "请用 1-3 句自然、口语化的中文总结给用户：点明完成的事项、关键结论或数据，"
    "并给出一句下一步可做的建议。只依据提供的结果内容总结，"
    "不要编造结果之外的任何信息，不要输出 JSON。"
)


class AgentOrchestrator:
    """Run persisted workflow templates while backend code owns every transition."""

    def __init__(
        self,
        session: Session,
        model_gateway,
        skill_executor: SkillExecutor,
        workflow_registry: WorkflowTemplateRegistry,
        confirmation_gate: ConfirmationGate,
        *,
        image_handler: AgentImageHandler | None = None,
        safety_identifier_factory: Callable[[str], str] | None = None,
    ) -> None:
        self.session = session
        self.model_gateway = model_gateway
        self.skill_executor = skill_executor
        self.workflow_registry = workflow_registry
        self.confirmation_gate = confirmation_gate
        self.image_handler = image_handler or AgentImageHandler(
            session,
            skill_registry=skill_executor.registry,
        )
        self.conversations = ConversationRepository(session)
        self.tasks = TaskRepository(session)
        self.intent_registry = create_default_registry()
        self.safety_identifier_factory = safety_identifier_factory or self._default_safety_identifier

    def handle_message(
        self,
        conversation_id: str,
        user_id: str,
        content: str,
        model_mode: ModelMode,
        reasoning_effort: ReasoningEffort,
    ) -> AgentTurnResult:
        if self.conversations.get_for_user(conversation_id, user_id) is None:
            raise LookupError(f"conversation {conversation_id} was not found")
        request_fingerprint = self._intent_request_fingerprint(conversation_id, content)
        admission = self.tasks.intent_attempt_admission_snapshot(
            user_id=user_id,
            conversation_id=conversation_id,
            request_fingerprint=request_fingerprint,
        )
        if admission.open_attempt is not None:
            return self._stop_open_intent_attempt(admission.open_attempt)

        attempt_ordinal = admission.next_terminal_ordinal
        provisional_task_id = self._provisional_task_id(
            user_id,
            conversation_id,
            request_fingerprint,
            attempt_ordinal,
        )
        # 组装多轮上下文（用户消息此时已由 API 层先落库；失败兜底分支也会复用）
        recent_turns, previous_summary = self._conversation_context(
            conversation_id, content
        )
        intent_input = {"text": content, "scene": None}
        if recent_turns:
            intent_input["history"] = recent_turns
        if previous_summary:
            intent_input["previous_summary"] = previous_summary
        provisional_step_key = "intent-route"
        provisional_idempotency_key = (
            f"{provisional_task_id}:{provisional_step_key}:v1"
        )
        try:
            task = self.tasks.create(
                user_id=user_id,
                conversation_id=conversation_id,
                title="识别用户意图",
                skill_name="__intent_route__",
                task_id=provisional_task_id,
                input_data={
                    "intent_route": {
                        "status": "running",
                        "request_fingerprint": request_fingerprint,
                        "attempt_ordinal": attempt_ordinal,
                        "step_key": provisional_step_key,
                        "idempotency_key": provisional_idempotency_key,
                        "skill_version": INTENT_SKILL_VERSION,
                        "input": intent_input,
                    },
                    "execution": {
                        "model_mode": model_mode.value,
                        "reasoning_effort": reasoning_effort,
                    },
                },
            )
            task_run = self.tasks.start_run(task.id)
            # This is the durable paid-call barrier. Nothing after it may be replayed
            # automatically if the transaction containing the result is lost.
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            winner = self.tasks.get_for_user(provisional_task_id, user_id)
            winner_route = (winner.input_json or {}).get("intent_route") if winner else None
            if (
                winner is None
                or winner.conversation_id != conversation_id
                or not isinstance(winner_route, dict)
                or winner_route.get("request_fingerprint") != request_fingerprint
                or winner_route.get("attempt_ordinal") != attempt_ordinal
            ):
                raise RuntimeError(
                    "deterministic provisional Task collision has no matching winner"
                ) from error
            return self._stop_open_intent_attempt(winner)

        intent_executor = SkillExecutor(self.session, self.intent_registry, self.model_gateway)
        try:
            intent_result = intent_executor.execute_in_task(
                "intent_extract",
                SkillContext(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    safety_identifier=self.safety_identifier_factory(user_id),
                    model_mode=None,
                    reasoning_effort="low",
                ),
                intent_input,
                task=task,
                task_run=task_run,
                agent_execution_metadata={
                    "step_key": provisional_step_key,
                    "idempotency_key": provisional_idempotency_key,
                    "skill_version": INTENT_SKILL_VERSION,
                },
            )
            intent = AgentIntent.model_validate(intent_result.output)
        except (ValidationError, ValueError) as error:
            self._finish_intent_audit_failure(task, task_run, error)
            self.session.commit()
            return self._conversational_fallback_result(
                task,
                user_id=user_id,
                conversation_id=conversation_id,
                content=content,
                history=recent_turns,
                previous_summary=previous_summary,
                model_mode=model_mode,
                reasoning_effort=reasoning_effort,
                diagnostic={"code": "invalid_intent_output", "message": str(error)},
            )
        workflow = self._suggested_workflow(intent.suggested_skill)
        if workflow is None:
            if intent.suggested_skill is not None:
                # 无法路由的自由文本建议归一化为 null，审计记录空值并走自然对话兜底
                intent.suggested_skill = None
            self._finish_intent_audit_success(task, task_run, intent)
            self.session.commit()
            return self._conversational_fallback_result(
                task,
                user_id=user_id,
                conversation_id=conversation_id,
                content=content,
                history=recent_turns,
                previous_summary=previous_summary,
                model_mode=model_mode,
                reasoning_effort=reasoning_effort,
            )
        task.title = intent.goal
        task.skill_name = workflow.key
        state, executed_steps = self._new_state(task, workflow, intent, content)
        self._bind_intent_evidence(intent_result.skill_run_id, state)
        self._mark_intent_route_completed(task, intent)
        self._stage_state(task, state, model_mode=model_mode, reasoning_effort=reasoning_effort)
        request_fields = self._schema_request_fields(state, include_required=False)
        if request_fields:
            state.missing_fields = request_fields
            self._mark_current_waiting(state)
            self._stage_state(task, state)
            confirmation = self._request_information(task, user_id, state)
            self.tasks.finish_run(task_run.id, RunStatus.COMPLETED, update_task=False)
            self.session.commit()
            return self._turn_result(
                task,
                state,
                executed_steps,
                confirmation=confirmation,
                needs_clarification=True,
                text="请补充继续执行所需的信息。",
            )
        return self._execute(
            task,
            state,
            user_id=user_id,
            model_mode=model_mode,
            reasoning_effort=reasoning_effort,
            explicit_resume=False,
            executed_steps=executed_steps,
            step_budget=MAX_STEPS_PER_TURN - 1,
            workflow=workflow,
        )

    def resume(self, task_id: str, user_id: str) -> AgentTurnResult:
        task = self.tasks.get_for_user(task_id, user_id)
        if task is None:
            raise LookupError(f"task {task_id} was not found")
        intent_route = (task.input_json or {}).get("intent_route")
        if (
            isinstance(intent_route, dict)
            and intent_route.get("status") in {"running", "possibly_billed"}
        ):
            return self._stop_open_intent_attempt(task)
        try:
            state = AgentState.model_validate(task.input_json.get("agent_state"))
        except ValidationError as error:
            return self._invalid_state_failure(task, None, error)

        execution = task.input_json.get("execution", {})
        try:
            raw_model_mode = execution.get("model_mode", ModelMode.MANUAL_GLM.value)
            try:
                model_mode = ModelMode(raw_model_mode)
            except ValueError:
                # 历史步骤快照（tasks.input_json）里可能还嵌着已废弃的豆包三档
                # （manual-luna/terra/sol）。旧数据不删，读的时候归一到 GLM。
                model_mode = ModelMode.MANUAL_GLM
            reasoning_effort: ReasoningEffort = execution.get("reasoning_effort", "low")
            workflow = self.workflow_registry.get(state.workflow_key)
            self._validate_persisted_plan(task, state, workflow)
        except (KeyError, ValueError, ValidationError) as error:
            return self._invalid_state_failure(task, state, error)
        if state.next_step_index >= len(state.steps) and task.status == TaskStatus.COMPLETED:
            return self._turn_result(task, state, [])
        if state.next_step_index < len(state.steps):
            current_step = state.steps[state.next_step_index]
            if current_step.status == "waiting_confirmation" and not state.missing_fields:
                try:
                    definition = self.skill_executor.registry.get(current_step.skill_name)
                    if definition.handler_type == "image":
                        self.image_handler.consume_approved_confirmation(
                            task,
                            current_step,
                            actor_id=user_id,
                        )
                        current_step.status = "queued"
                        self._stage_state(task, state)
                        self.session.commit()
                except ImageApprovalRequired:
                    pass
        if task.status == TaskStatus.WAITING_CONFIRMATION or state.missing_fields:
            self._mark_current_waiting(state)
            task.status = TaskStatus.WAITING_CONFIRMATION
            self._stage_state(task, state)
            self.session.commit()
            return self._turn_result(
                task,
                state,
                [],
                needs_clarification=bool(state.missing_fields),
                text="任务仍在等待确认或补充信息。",
            )
        if task.status not in RESUMABLE_TASK_STATUSES:
            raise ValueError(f"task {task_id} cannot be resumed from {task.status.value}")
        return self._execute(
            task,
            state,
            user_id=user_id,
            model_mode=model_mode,
            reasoning_effort=reasoning_effort,
            explicit_resume=True,
            executed_steps=[],
            step_budget=MAX_STEPS_PER_TURN,
            workflow=workflow,
        )

    def handle_pending_turn(
        self,
        conversation_id: str,
        user_id: str,
        content: str,
        *,
        user_message_id: str,
    ) -> AgentTurnResult:
        """Resolve only an unambiguous, literal confirmation command in one conversation."""
        if self.conversations.get_for_user(conversation_id, user_id) is None:
            raise LookupError(f"conversation {conversation_id} was not found")
        pending = self.confirmation_gate.repository.list_pending_for_conversation(
            conversation_id,
            user_id,
        )
        if len(pending) != 1:
            return self._pending_clarification_result(
                "当前会话没有唯一待处理确认，请使用确认卡片选择具体操作。"
            )
        confirmation = pending[0]
        command = parse_confirmation_command(content)
        idempotency_key = f"{user_message_id}:{confirmation.id}"
        if command == "reject":
            self.confirmation_gate.reject(
                confirmation.id,
                version=confirmation.version,
                actor_id=user_id,
                idempotency_key=idempotency_key,
                reason=parse_rejection_reason(content) or "",
            )
            self.session.commit()
            task = self.tasks.get_for_user(confirmation.task_id, user_id)
            return AgentTurnResult(
                task=task,
                confirmation=confirmation,
                message={"type": "status", "text": "确认已拒绝。"},
            )
        if confirmation.action_type == "provide_information":
            payload = confirmation.payload_json
            if isinstance(payload, dict) and payload.get("kind") == PRODUCT_FACTS_ASK_KIND:
                return self._handle_product_facts_turn(
                    confirmation,
                    user_id=user_id,
                    content=content,
                    user_message_id=user_message_id,
                )
            return self._handle_information_turn(
                confirmation,
                user_id=user_id,
                content=content,
                user_message_id=user_message_id,
            )
        if command is None:
            return self._pending_clarification_result(
                "请使用“确认执行”或“拒绝执行：原因”。"
            )
        self.confirmation_gate.approve(
            confirmation.id,
            version=confirmation.version,
            actor_id=user_id,
            idempotency_key=idempotency_key,
        )
        self.session.commit()
        task = self.tasks.get_for_user(confirmation.task_id, user_id)
        if task is None:
            raise LookupError(f"task {confirmation.task_id} was not found")
        return self._turn_result(
            task,
            self._agent_state(task),
            [],
            confirmation=confirmation,
            text="确认已批准，任务已排队等待受控恢复。",
        )

    def _wants_product_facts_completion(self, state: AgentState) -> bool:
        """当前步骤是否应在输出带缺项时走“逐轮补齐商品信息”流程。

        只对 product_data_prepare 这类文本型原始资料整理步骤生效，
        其它工作流/步骤仍走旧的 schema 字段补全或直接完成逻辑。
        """
        if state.next_step_index >= len(state.steps):
            return False
        step = state.steps[state.next_step_index]
        if step.skill_name not in PRODUCT_FACTS_SKILLS:
            return False
        try:
            definition = self.skill_executor.registry.get(step.skill_name)
        except UnknownSkillError:
            return False
        return definition.handler_type == "text"

    def _ask_product_facts(
        self,
        task: Task,
        task_run: TaskRun,
        state: AgentState,
        step: AgentStepState,
        executed_steps: list[str],
        labels: list[str],
    ) -> AgentTurnResult:
        """商品整理步骤执行完毕但仍缺部分信息：把缺项作为待补充确认挂起等待。"""
        state.missing_fields = labels
        step.status = "waiting_confirmation"
        self._stage_state(task, state)
        confirmation = self._request_product_facts(task, task.user_id, state, labels)
        task.status = TaskStatus.WAITING_CONFIRMATION
        self.tasks.finish_run(task_run.id, RunStatus.COMPLETED, update_task=False)
        self.session.commit()
        return self._turn_result(
            task,
            state,
            executed_steps,
            confirmation=confirmation,
            needs_clarification=True,
            text=self._product_facts_prompt(labels),
        )

    def _request_product_facts(
        self,
        task: Task,
        user_id: str,
        state: AgentState,
        labels: list[str],
    ) -> ConfirmationRequest:
        return self.confirmation_gate.request(
            task_id=task.id,
            user_id=user_id,
            action_type="provide_information",
            risk_level=RiskLevel.LOW,
            summary=f"请补充以下 {len(labels)} 项商品信息",
            payload={
                "kind": PRODUCT_FACTS_ASK_KIND,
                "known_entities": state.entities,
                "missing_asked": labels,
            },
            expires_at=utc_now() + timedelta(hours=24),
            missing_fields=labels,
        )

    @staticmethod
    def _product_facts_prompt(labels: list[str]) -> str:
        numbered = "\n".join(f"{index}. {label}" for index, label in enumerate(labels, start=1))
        return (
            "整理商品资料时，以下信息还无法从现有资料中确认：\n"
            f"{numbered}\n\n"
            "请补充你掌握的内容（可以一次只补一部分，我会继续提示还缺哪些）；"
            "若某些项确实提供不了，请回复：跳过这些缺失项。"
        )

    @staticmethod
    def _is_product_facts_skip(content: str) -> bool:
        stripped = content.strip().strip("。.!！ ")
        if not stripped:
            return False
        if any(marker in content for marker in PRODUCT_FACTS_SKIP_MARKERS):
            return True
        return stripped in {"跳过", "不补", "没了", "没有了", "没别的", "没有"}

    def _handle_product_facts_turn(
        self,
        confirmation: ConfirmationRequest,
        *,
        user_id: str,
        content: str,
        user_message_id: str,
    ) -> AgentTurnResult:
        """用户对商品缺项确认的回复：逐轮补一部分，或明确跳过。

        普通补充不经过字段提取模型（避免逐属性 JSON 归并的不确定性），而是把
        原文追加回商品原始资料后重新执行 product_data_prepare，让模型以最新
        资料重新收敛缺项清单；无法识别的项会再次出现在新确认里。
        """
        task = self.tasks.get_for_user(confirmation.task_id, user_id)
        if task is None:
            raise LookupError(f"task {confirmation.task_id} was not found")
        state = self._agent_state(task)
        if state.next_step_index >= len(state.steps):
            # 状态异常时回退到普通字段补全路径（通常不会发生）
            return self._handle_information_turn(
                confirmation,
                user_id=user_id,
                content=content,
                user_message_id=user_message_id,
            )
        step = state.steps[state.next_step_index]
        if step.skill_name not in PRODUCT_FACTS_SKILLS:
            return self._handle_information_turn(
                confirmation,
                user_id=user_id,
                content=content,
                user_message_id=user_message_id,
            )
        labels = [str(item) for item in confirmation.missing_fields_json]
        raw = content.strip()
        if not raw:
            return self._pending_clarification_result(
                "请直接补充商品信息，或回复“跳过这些缺失项”。"
            )
        if self._is_product_facts_skip(raw):
            return self._finish_product_facts_skipped(
                task, confirmation, state, labels, user_id, user_message_id
            )
        # 把本轮补充内容追回原始资料，随后重新执行商品整理步骤收敛缺项
        base = state.entities.get("text")
        if not isinstance(base, str) or not base:
            previous_input = step.input if isinstance(step.input, dict) else {}
            base = str(previous_input.get("text") or "")
        added = raw
        appended = f"{base.rstrip()}\n【补充信息】{added}" if base.strip() else f"【补充信息】{added}"
        state.entities = {**state.entities, "text": appended}
        state.missing_fields = []
        confirmation.missing_fields_json = []
        self.confirmation_gate.complete_missing_information(
            confirmation.id,
            version=confirmation.version,
            actor_id=user_id,
            idempotency_key=f"{user_message_id}:{confirmation.id}:product-facts",
        )
        self._mark_current_queued(state)
        task.status = TaskStatus.QUEUED
        self._stage_state(task, state)
        self.session.commit()
        return self.resume(task.id, user_id)

    def _finish_product_facts_skipped(
        self,
        task: Task,
        confirmation: ConfirmationRequest,
        state: AgentState,
        labels: list[str],
        user_id: str,
        user_message_id: str,
    ) -> AgentTurnResult:
        """用户表示不再补充：用当前已确认的资料收尾。

        商品整理是最后一步时直接落终态并明确列出未能确认的项；
        还有后续步骤（文案/素材工作流）则按完成本步骤继续执行。
        """
        confirmation.missing_fields_json = []
        self.confirmation_gate.complete_missing_information(
            confirmation.id,
            version=confirmation.version,
            actor_id=user_id,
            idempotency_key=f"{user_message_id}:{confirmation.id}:product-facts-skip",
        )
        state.missing_fields = []
        step = state.steps[state.next_step_index]
        step.status = "completed"
        state.next_step_index += 1
        self._stage_state(task, state)
        if state.next_step_index < len(state.steps):
            task.status = TaskStatus.QUEUED
            self.session.commit()
            return self.resume(task.id, user_id)
        # 商品整理流程收尾：直接落终态并明确告知未能确认的项
        output = self._last_output(state)
        task.status = TaskStatus.COMPLETED
        task.output_json = output
        task.error_json = None
        self.session.commit()
        note = "、".join(labels) if labels else "无"
        return self._turn_result(
            task,
            state,
            [],
            text=f"已按现有资料完成商品资料整理，以下信息仍未能确认：{note}。"
            "如后续拿到新资料，可再次发起整理补全。",
        )

    def _handle_information_turn(
        self,
        confirmation: ConfirmationRequest,
        *,
        user_id: str,
        content: str,
        user_message_id: str,
    ) -> AgentTurnResult:
        task = self.tasks.get_for_user(confirmation.task_id, user_id)
        if task is None:
            raise LookupError(f"task {confirmation.task_id} was not found")
        required_fields = list(confirmation.missing_fields_json)
        if not required_fields:
            return self._pending_clarification_result("该确认不再需要补充信息。")
        # 兼容历史确认卡：早期确认可能携带的是意图模型的自由语义标签（如
        # “需整理资料的商品名称”），它们不是当前步骤 Skill 的真实入参字段，
        # 直接提取会被拒绝。在发起提取前把缺失项归一化为真实字段名。
        # 并非每个待确认任务都带有工作流状态，缺失时保持原样按旧路径处理。
        try:
            state_for_normalization = self._agent_state(task)
        except (ValueError, ValidationError):
            state_for_normalization = None
        if (
            state_for_normalization is not None
            and state_for_normalization.next_step_index < len(state_for_normalization.steps)
        ):
            try:
                step_definition = self.skill_executor.registry.get(
                    state_for_normalization.steps[
                        state_for_normalization.next_step_index
                    ].skill_name
                )
            except UnknownSkillError:
                step_definition = None
            if step_definition is not None and any(
                name not in step_definition.input_model.model_fields
                for name in required_fields
            ):
                original_missing = list(state_for_normalization.missing_fields)
                state_for_normalization.missing_fields = required_fields
                normalized = self._schema_request_fields(
                    state_for_normalization, include_required=False
                )
                state_for_normalization.missing_fields = original_missing
                if normalized and normalized != required_fields:
                    required_fields = normalized
                    confirmation.missing_fields_json = normalized
        input_data = dict(task.input_json or {})
        attempt = input_data.get("information_extract")
        if (
            isinstance(attempt, dict)
            and attempt.get("status") == "running"
            and attempt.get("confirmation_id") == confirmation.id
            and attempt.get("user_message_id") == user_message_id
        ):
            attempt["status"] = "possibly_billed"
            input_data["information_extract"] = attempt
            self.tasks.update_input(task, input_data)
            task.status = TaskStatus.NEEDS_ATTENTION
            task.error_json = {
                "code": "information_extract_possibly_billed",
                "message": "字段提取可能已完成，已停止自动重放。",
            }
            self.session.commit()
            return self._turn_result(
                task,
                self._agent_state(task),
                [],
                text="字段提取可能已产生调用费用，已停止自动重放。",
            )

        input_data["information_extract"] = {
            "status": "running",
            "confirmation_id": confirmation.id,
            "user_message_id": user_message_id,
            "required_fields": required_fields,
        }
        self.tasks.update_input(task, input_data)
        self.session.commit()
        try:
            values = self._extract_missing_values(
                task=task,
                user_id=user_id,
                content=content,
                required_fields=required_fields,
            )
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            input_data = dict(task.input_json or {})
            input_data["information_extract"] = {
                **input_data["information_extract"],
                "status": "failed",
                "error": str(error),
            }
            self.tasks.update_input(task, input_data)
            self.session.commit()
            return self._pending_clarification_result("未能识别所需信息，请按提示重新补充。")

        confirmation = self.confirmation_gate.update_missing_information(
            confirmation.id,
            version=confirmation.version,
            values=values,
            actor_id=user_id,
        )
        state = self._agent_state(task)
        state.entities = {**state.entities, **values}
        state.missing_fields = list(confirmation.missing_fields_json)
        input_data = dict(task.input_json or {})
        input_data["information_extract"] = {
            **input_data["information_extract"],
            "status": "completed",
            "values": values,
        }
        task.input_json = input_data
        self._stage_state(task, state)
        if state.missing_fields:
            self.session.commit()
            return self._turn_result(
                task,
                state,
                [],
                confirmation=confirmation,
                needs_clarification=True,
                text="仍需补充其余字段。",
            )
        self.confirmation_gate.complete_missing_information(
            confirmation.id,
            version=confirmation.version,
            actor_id=user_id,
            idempotency_key=f"{user_message_id}:{confirmation.id}:information",
        )
        self._mark_current_queued(state)
        task.status = TaskStatus.QUEUED
        self._stage_state(task, state)
        self.session.commit()
        return self.resume(task.id, user_id)

    def _extract_missing_values(
        self,
        *,
        task: Task,
        user_id: str,
        content: str,
        required_fields: list[str],
    ) -> dict[str, Any]:
        request = ModelRunRequest(
            conversation_id=task.conversation_id or "",
            model_mode=ModelMode.MANUAL_GLM,
            reasoning_effort="low",
            input_items=[
                {
                    "role": "system",
                    "content": (
                        "只提取所列字段并返回 JSON 对象；不要确认、拒绝或执行任何操作。"
                        f"字段：{json.dumps(required_fields, ensure_ascii=False)}"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {"text": content, "required_fields": required_fields},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                },
            ],
            safety_identifier=self.safety_identifier_factory(user_id),
        )
        response = self.model_gateway.run(request)
        parsed = json.loads(response.output_text)
        if not isinstance(parsed, dict):
            raise ValueError("field extraction output must be a JSON object")
        unknown = set(parsed).difference(required_fields)
        if unknown:
            raise ValueError("field extraction output includes unrequested fields")
        values = {key: value for key, value in parsed.items() if value is not None}
        if not values:
            raise ValueError("field extraction output has no usable values")
        return self._validate_extracted_values(task, required_fields, values)

    def _validate_extracted_values(
        self,
        task: Task,
        required_fields: list[str],
        values: dict[str, Any],
    ) -> dict[str, Any]:
        state = self._agent_state(task)
        if state.next_step_index >= len(state.steps):
            raise ValueError("missing-information task has no current workflow step")
        definition = self.skill_executor.registry.get(
            state.steps[state.next_step_index].skill_name
        )
        model_fields = definition.input_model.model_fields
        validated: dict[str, Any] = {}
        for name, value in values.items():
            if name not in required_fields or name not in model_fields:
                raise ValueError(f"missing field {name} is not accepted by the current Skill")
            field = model_fields[name]
            annotation = field.annotation
            if field.metadata:
                annotation = Annotated[annotation, *field.metadata]
            validated[name] = TypeAdapter(annotation).validate_python(value)
        return validated

    @staticmethod
    def _agent_state(task: Task) -> AgentState:
        return AgentState.model_validate((task.input_json or {}).get("agent_state"))

    def _new_state(
        self,
        task: Task,
        workflow: WorkflowDefinition,
        intent: AgentIntent,
        content: str,
    ) -> tuple[AgentState, list[str]]:
        steps = [
            AgentStepState(
                step_key=item.step_key,
                skill_name=item.skill_name,
                status="queued",
                idempotency_key=f"{task.id}:{item.step_key}:v{item.step_version}",
            )
            for item in workflow.steps
        ]
        next_step_index = 0
        executed_steps: list[str] = []
        if steps and steps[0].skill_name == "intent_extract":
            steps[0].status = "completed"
            steps[0].input = {"text": content, "scene": None}
            steps[0].output = intent.model_dump(mode="json")
            next_step_index = 1
            executed_steps.append(steps[0].step_key)
        return AgentState(
            goal=intent.goal,
            scenario=intent.scenario,
            entities=intent.entities,
            missing_fields=intent.missing_fields,
            workflow_key=workflow.key,
            steps=steps,
            next_step_index=next_step_index,
        ), executed_steps

    def _execute(
        self,
        task: Task,
        state: AgentState,
        *,
        user_id: str,
        model_mode: ModelMode,
        reasoning_effort: ReasoningEffort,
        explicit_resume: bool,
        executed_steps: list[str],
        step_budget: int,
        workflow: WorkflowDefinition | None = None,
    ) -> AgentTurnResult:
        try:
            workflow = workflow or self.workflow_registry.get(state.workflow_key)
            self._validate_persisted_plan(task, state, workflow)
        except (KeyError, ValueError) as error:
            return self._invalid_state_failure(task, state, error)

        active_run = self.tasks.get_running_run(task.id)
        reconciled = self._reconcile_current_state(
            task,
            state,
            active_run,
            explicit_resume=explicit_resume,
            executed_steps=executed_steps,
        )
        if reconciled is not None:
            return reconciled
        if state.next_step_index >= len(state.steps):
            return self._complete_task(task, state, active_run, executed_steps)

        task_run = active_run or self.tasks.start_run(task.id)
        context = SkillContext(
            user_id=user_id,
            conversation_id=task.conversation_id,
            safety_identifier=self.safety_identifier_factory(user_id),
            model_mode=None if model_mode == ModelMode.AUTO_PREVIEW else model_mode,
            reasoning_effort=reasoning_effort,
        )
        processed = 0
        while state.next_step_index < len(state.steps) and processed < step_budget:
            step = state.steps[state.next_step_index]
            if step.status == "completed":
                state.next_step_index += 1
                self._stage_state(task, state)
                if state.next_step_index >= len(state.steps):
                    return self._complete_task(task, state, task_run, executed_steps)
                self.session.commit()
                continue
            if step.status == "failed_retryable" and explicit_resume:
                step.status = "queued"
            try:
                definition = self.skill_executor.registry.get(step.skill_name)
            except UnknownSkillError as error:
                return self._fatal_failure(task, task_run, state, step, executed_steps, error)
            payload = self._payload_for_step(state, step)
            if definition.handler_type == "image":
                payload = self.image_handler.prepare_step_input(task, step, payload)
            elif definition.handler_type == "text":
                # Persist the same validated business payload that SkillExecutor
                # records in its audit evidence.  Extra workflow context is useful
                # while composing a step, but must not make a completed step fail
                # its exact-evidence check during a later controlled resume.
                try:
                    payload = definition.input_model.model_validate(payload).model_dump(
                        mode="json", exclude_unset=True
                    )
                except ValidationError:
                    # Keep the raw payload here so execute_in_task can convert the
                    # validation failure into the existing missing-information flow.
                    pass
            step.input = payload

            if definition.handler_type == "image":
                try:
                    self.image_handler.consume_approved_confirmation(
                        task,
                        step,
                        actor_id=user_id,
                    )
                except ImageApprovalRequired:
                    step.status = "waiting_confirmation"
                    self._stage_state(task, state)
                    confirmation = self.confirmation_gate.request(
                        task_id=task.id,
                        user_id=user_id,
                        action_type="generate_paid_assets",
                        risk_level=definition.risk_level,
                        summary=definition.title,
                        payload={
                            "step_key": step.step_key,
                            "idempotency_key": step.idempotency_key,
                            "slot_idempotency_key": self.image_handler.slot_idempotency_key(
                                step, payload
                            ),
                            "input": payload,
                        },
                        expires_at=utc_now() + timedelta(hours=24),
                    )
                    self.tasks.finish_run(task_run.id, RunStatus.COMPLETED, update_task=False)
                    self.session.commit()
                    return self._turn_result(
                        task, state, executed_steps, confirmation=confirmation,
                        text="该步骤需要确认后才能继续。",
                    )
            elif definition.handler_type != "text":
                return self._fatal_failure(
                    task,
                    task_run,
                    state,
                    step,
                    executed_steps,
                    DedicatedSkillHandlerRequired(
                        f"{step.skill_name} has no supported dedicated handler"
                    ),
                )

            step.status = "running"
            self._stage_state(task, state)
            self.session.commit()
            try:
                if definition.handler_type == "image":
                    step_output = self.image_handler.generate_step(
                        task,
                        task_run,
                        step,
                        user_id,
                    )
                    result = None
                else:
                    result = self.skill_executor.execute_in_task(
                        step.skill_name,
                        context,
                        payload,
                        task=task,
                        task_run=task_run,
                        agent_execution_metadata={
                            "step_key": step.step_key,
                            "idempotency_key": step.idempotency_key,
                            "skill_version": definition.version,
                        },
                    )
                    step_output = result.output or {}
            except ValidationError as error:
                state.missing_fields = self._schema_request_fields(
                    state, include_required=True
                )
                if not state.missing_fields:
                    state.missing_fields = self._validation_fields(error)
                step.status = "waiting_confirmation"
                self._stage_state(task, state)
                confirmation = self._request_information(task, user_id, state)
                self.tasks.finish_run(task_run.id, RunStatus.COMPLETED, update_task=False)
                self.session.commit()
                return self._turn_result(
                    task, state, executed_steps, confirmation=confirmation,
                    needs_clarification=True, text="请补充继续执行所需的信息。",
                )
            except ImageResponsePersistenceError as error:
                return self._image_possibly_billed_failure(
                    task.id,
                    task_run.id,
                    executed_steps,
                    error,
                )
            except ImageExecutionClaimInFlight as error:
                return self._image_possibly_billed_failure(
                    task.id,
                    task_run.id,
                    executed_steps,
                    error,
                )
            except ImageCallBeforeResponseError as error:
                if error.retryable:
                    return self._retryable_failure(
                        task, task_run, state, step, executed_steps, error
                    )
                return self._fatal_failure(
                    task, task_run, state, step, executed_steps, error
                )
            except InvalidSkillOutput as error:
                return self._retryable_failure(task, task_run, state, step, executed_steps, error)
            except (UnknownSkillError, DedicatedSkillHandlerRequired) as error:
                return self._fatal_failure(task, task_run, state, step, executed_steps, error)
            except Exception as error:
                return self._retryable_failure(task, task_run, state, step, executed_steps, error)

            step.output = step_output
            executed_steps.append(step.step_key)
            processed += 1
            if result is not None and result.confirmation_request_id:
                step.status = "waiting_confirmation"
                self._stage_state(task, state)
                confirmation = self.session.get(ConfirmationRequest, result.confirmation_request_id)
                task.status = TaskStatus.WAITING_CONFIRMATION
                self.tasks.finish_run(task_run.id, RunStatus.COMPLETED, update_task=False)
                self.session.commit()
                return self._turn_result(task, state, executed_steps, confirmation=confirmation)
            output_missing = step.output.get("missing_fields")
            if isinstance(output_missing, list) and output_missing:
                if self._wants_product_facts_completion(state):
                    # 商品整理步骤输出仍缺部分信息：挂起并逐条追问，补齐后重跑收敛
                    return self._ask_product_facts(
                        task,
                        task_run,
                        state,
                        step,
                        executed_steps,
                        [str(field) for field in output_missing],
                    )
                state.missing_fields = [str(field) for field in output_missing]
                request_fields = self._schema_request_fields(
                    state, include_required=False
                )
                if request_fields:
                    state.missing_fields = request_fields
                    step.status = "waiting_confirmation"
                    self._stage_state(task, state)
                    confirmation = self._request_information(task, user_id, state)
                    self.tasks.finish_run(task_run.id, RunStatus.COMPLETED, update_task=False)
                    self.session.commit()
                    return self._turn_result(
                        task, state, executed_steps, confirmation=confirmation,
                        needs_clarification=True,
                    )
                state.missing_fields = []

            step.status = "completed"
            state.next_step_index += 1
            self._stage_state(task, state)
            if state.next_step_index >= len(state.steps):
                return self._complete_task(task, state, task_run, executed_steps)
            if processed >= step_budget:
                task.status = TaskStatus.QUEUED
                self.tasks.finish_run(task_run.id, RunStatus.COMPLETED, update_task=False)
                self.session.commit()
                return self._turn_result(
                    task, state, executed_steps,
                    text="本轮已达到五步上限，可继续恢复任务。",
                )
            self.session.commit()

        task.status = TaskStatus.QUEUED
        self._stage_state(task, state)
        self.tasks.finish_run(task_run.id, RunStatus.COMPLETED, update_task=False)
        self.session.commit()
        return self._turn_result(task, state, executed_steps)

    def _image_possibly_billed_failure(
        self,
        task_id: str,
        task_run_id: str,
        executed_steps: list[str],
        error: ImageResponsePersistenceError | ImageExecutionClaimInFlight,
    ) -> AgentTurnResult:
        """Recover the durable pre-call barrier without replaying a billed response."""
        self.session.rollback()
        task = self.session.get(Task, task_id)
        if task is None:
            raise LookupError(f"task {task_id} was not found")
        state = self._agent_state(task)
        if state.next_step_index >= len(state.steps):
            raise ValueError("possibly billed image step is missing from Agent state")
        step = state.steps[state.next_step_index]
        step.status = "possibly_billed"
        failure = {
            "code": "image_possibly_billed",
            "step_key": step.step_key,
            "response_id": error.response_id,
            "message": str(error),
        }
        task.status = TaskStatus.NEEDS_ATTENTION
        task.error_json = failure
        self._stage_state(task, state)
        if not (
            isinstance(error, ImageExecutionClaimInFlight)
            and error.claim_task_run_id == task_run_id
        ):
            self.tasks.finish_run(
                task_run_id,
                RunStatus.INTERRUPTED,
                error=failure,
                update_task=False,
            )
        self.session.commit()
        return self._turn_result(
            task,
            state,
            executed_steps,
            text="图片响应可能已经产生费用，已停止自动重放。",
        )

    def _reconcile_current_state(
        self,
        task: Task,
        state: AgentState,
        active_run: TaskRun | None,
        *,
        explicit_resume: bool,
        executed_steps: list[str],
    ) -> AgentTurnResult | None:
        while state.next_step_index < len(state.steps):
            step = state.steps[state.next_step_index]
            if step.status == "completed":
                state.next_step_index += 1
                self._stage_state(task, state)
                continue
            if step.status in {"running", "possibly_billed"}:
                step.status = "possibly_billed"
                task.status = TaskStatus.NEEDS_ATTENTION
                self._stage_state(task, state)
                if active_run is not None:
                    self.tasks.finish_run(active_run.id, RunStatus.INTERRUPTED, update_task=False)
                self.session.commit()
                return self._turn_result(
                    task, state, executed_steps,
                    text="该步骤可能已经产生费用，已停止自动重放。",
                )
            if step.status == "failed_retryable" and not explicit_resume:
                task.status = TaskStatus.NEEDS_ATTENTION
                self._stage_state(task, state)
                self.session.commit()
                return self._turn_result(task, state, executed_steps)
            if step.status in {"waiting_confirmation", "needs_attention"}:
                return self._turn_result(task, state, executed_steps)
            if step.status == "failed":
                run = active_run or self.tasks.start_run(task.id)
                return self._fatal_failure(
                    task, run, state, step, executed_steps,
                    RuntimeError("persisted step is unrecoverable"),
                )
            break
        return None

    # ---- 模型主导：建议归一化 / 多轮上下文 / 自由对话兜底 / 完成态总结 ----

    def _suggested_workflow(self, suggested_skill: str | None) -> WorkflowDefinition | None:
        workflow = self.workflow_registry.for_suggested_skill(suggested_skill)
        if workflow is None and isinstance(suggested_skill, str):
            normalized = self._normalize_skill_suggestion(suggested_skill)
            if normalized and normalized != suggested_skill:
                workflow = self.workflow_registry.for_suggested_skill(normalized)
        return workflow

    @staticmethod
    def _normalize_skill_suggestion(value: str) -> str | None:
        cleaned = value.strip().strip("\"'“”‘’").lower()
        return cleaned or None

    def _conversation_context(
        self,
        conversation_id: str,
        current_content: str,
        *,
        max_messages: int = MAX_CONTEXT_MESSAGES,
    ) -> tuple[list[dict[str, str]], str | None]:
        """返回（最近对话轮次原文，上一轮工作流产出摘要）。只读查询，不改任何状态。"""
        messages = self.conversations.list_messages(conversation_id)
        items: list[dict[str, str]] = []
        previous_summary: str | None = None
        for message in reversed(messages):
            raw = message.content_json
            content = raw if isinstance(raw, dict) else {}
            role = message.role.value
            if role == "assistant":
                if content.get("type") == "result":
                    # 完成卡文本（如“任务已完成。”）不进上下文，产出摘要单独提取
                    if previous_summary is None and content.get("task_id"):
                        task = self.session.get(Task, content["task_id"])
                        if task is not None and task.output_json:
                            previous_summary = self._compact_json(
                                task.output_json, CONTEXT_SUMMARY_MAX_CHARS
                            )
                    continue
                text = content.get("text")
                if not isinstance(text, str) or not text.strip():
                    continue
            else:
                text = content.get("text")
                if not isinstance(text, str) or not text.strip():
                    continue
            items.append({"role": role, "content": text})
            if len(items) >= max_messages:
                break
        items.reverse()
        if (
            items
            and items[-1]["role"] == "user"
            and items[-1]["content"] == current_content
        ):
            # 剔除刚落库的本条用户消息，其正文会单独作为当前输入进入模型
            items.pop()
        return items, previous_summary

    @staticmethod
    def _compact_json(value: dict[str, Any], max_chars: int) -> str:
        dumped = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        return dumped if len(dumped) <= max_chars else dumped[:max_chars]

    def _conversational_fallback_result(
        self,
        task: Task | None,
        *,
        user_id: str,
        conversation_id: str,
        content: str,
        history: list[dict[str, str]],
        previous_summary: str | None,
        model_mode: ModelMode,
        reasoning_effort: ReasoningEffort,
        diagnostic: dict[str, str] | None = None,
    ) -> AgentTurnResult:
        """未命中工作流或意图解析失败：尝试让模型自然回复，失败则降级固定引导文案。"""
        reply = self._conversational_reply(
            user_id=user_id,
            conversation_id=conversation_id,
            content=content,
            history=history,
            previous_summary=previous_summary,
            model_mode=model_mode,
            reasoning_effort=reasoning_effort,
        )
        if reply is not None:
            return AgentTurnResult(
                task=task,
                needs_clarification=True,
                message={"type": "question", "text": reply},
            )
        return self._clarification_result(task, diagnostic)

    def _conversational_reply(
        self,
        *,
        user_id: str,
        conversation_id: str,
        content: str,
        history: list[dict[str, str]],
        previous_summary: str | None,
        model_mode: ModelMode,
        reasoning_effort: ReasoningEffort,
    ) -> str | None:
        """做一次自由对话模型调用；异常或空输出返回 None，由调用方降级。"""
        try:
            user_tail = content
            if previous_summary:
                user_tail = (
                    f"{content}\n\n（参考：你上一轮完成的业务结果摘要）{previous_summary}"
                )
            input_items: list[dict[str, str]] = [
                {"role": "system", "content": CONVERSATIONAL_SYSTEM_PROMPT}
            ]
            for item in history:
                input_items.append({"role": item["role"], "content": item["content"]})
            input_items.append({"role": "user", "content": user_tail})
            response = self.model_gateway.run(
                ModelRunRequest(
                    conversation_id=conversation_id,
                    model_mode=model_mode,
                    reasoning_effort=reasoning_effort,
                    input_items=input_items,
                    safety_identifier=self.safety_identifier_factory(user_id),
                )
            )
            text = response.output_text
            if isinstance(text, str) and text.strip():
                return text.strip()
        except Exception:
            return None
        return None

    def _completion_summary(self, task: Task, state: AgentState) -> str | None:
        """任务成功后用模型把结构化结果总结成自然语言；异常/空输出返回 None 降级。"""
        output = self._last_output(state)
        if not output:
            return None
        try:
            request = ModelRunRequest(
                conversation_id=task.conversation_id or "",
                model_mode=ModelMode.MANUAL_GLM,
                reasoning_effort="low",
                input_items=[
                    {"role": "system", "content": COMPLETION_SUMMARY_PROMPT},
                    {
                        "role": "user",
                        "content": json.dumps(
                            {
                                "goal": state.goal,
                                "workflow_key": state.workflow_key,
                                "result": output,
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )[:COMPLETION_OUTPUT_MAX_CHARS],
                    },
                ],
                safety_identifier=self.safety_identifier_factory(task.user_id),
            )
            response = self.model_gateway.run(request)
            text = response.output_text
            if isinstance(text, str) and text.strip():
                return text.strip()
        except Exception:
            return None
        return None

    def _complete_task(
        self,
        task: Task,
        state: AgentState,
        active_run: TaskRun | None,
        executed_steps: list[str],
    ) -> AgentTurnResult:
        output = self._last_output(state)
        # 只有「任务首次产出终态结果」才生成自然语言总结；
        # 已完成任务的再次 resume（含被外部改回非终态的复核场景）不再重复付费调用。
        fresh_completion = task.output_json is None
        self._stage_state(task, state)
        if active_run is not None:
            self.tasks.finish_run(active_run.id, RunStatus.COMPLETED, output=output)
        else:
            task.status = TaskStatus.COMPLETED
            task.output_json = output
            task.error_json = None
        self.session.commit()
        # 任务已进入终态，再让模型总结；失败仅影响文案，不影响已完成任务
        summary = self._completion_summary(task, state) if fresh_completion else None
        return self._turn_result(task, state, executed_steps, text=summary or "任务已完成。")

    def _retryable_failure(
        self,
        task: Task,
        task_run: TaskRun,
        state: AgentState,
        step: AgentStepState,
        executed_steps: list[str],
        error: Exception,
    ) -> AgentTurnResult:
        step.status = "failed_retryable"
        task.status = TaskStatus.NEEDS_ATTENTION
        task.error_json = {
            "code": "agent_step_retryable",
            "step_key": step.step_key,
            "message": str(error),
        }
        self._stage_state(task, state)
        self.tasks.finish_run(
            task_run.id, RunStatus.FAILED, error=task.error_json, update_task=False
        )
        self.session.commit()
        return self._turn_result(task, state, executed_steps, text="步骤失败，需要明确恢复。")

    def _fatal_failure(
        self,
        task: Task,
        task_run: TaskRun,
        state: AgentState,
        step: AgentStepState,
        executed_steps: list[str],
        error: Exception,
    ) -> AgentTurnResult:
        step.status = "failed"
        self._stage_state(task, state)
        failure = {
            "code": "agent_step_failed",
            "step_key": step.step_key,
            "message": str(error),
        }
        self.tasks.finish_run(task_run.id, RunStatus.FAILED, error=failure)
        self.session.commit()
        return self._turn_result(task, state, executed_steps, text="任务无法继续执行。")

    def _invalid_state_failure(
        self,
        task: Task,
        state: AgentState | None,
        error: Exception,
    ) -> AgentTurnResult:
        if state is not None and state.steps:
            state.steps[min(state.next_step_index, len(state.steps) - 1)].status = "failed"
            self._stage_state(task, state)
        run = self.tasks.get_running_run(task.id) or self.tasks.start_run(task.id)
        self.tasks.finish_run(
            run.id,
            RunStatus.FAILED,
            error={"code": "invalid_agent_state", "message": str(error)},
        )
        self.session.commit()
        if state is None:
            return AgentTurnResult(
                task=task,
                message={"type": "error", "text": "持久化 Agent 状态无效。"},
            )
        return self._turn_result(task, state, [], text="持久化 Agent 状态无效。")

    def _validate_persisted_plan(
        self,
        task: Task,
        state: AgentState,
        workflow: WorkflowDefinition,
    ) -> None:
        if task.skill_name != state.workflow_key:
            raise ValueError("task workflow binding does not match Agent state")
        if state.next_step_index > len(state.steps):
            raise ValueError("Agent next_step_index is out of range")
        expected = [
            (item.step_key, item.skill_name, f"{task.id}:{item.step_key}:v{item.step_version}")
            for item in workflow.steps
        ]
        actual = [(step.step_key, step.skill_name, step.idempotency_key) for step in state.steps]
        if actual != expected:
            raise ValueError("persisted Agent plan does not match the allow-listed workflow")
        for index, step in enumerate(state.steps):
            if index < state.next_step_index and step.status != "completed":
                raise ValueError("a step before the cursor is not completed")
            if index > state.next_step_index and step.status != "queued":
                raise ValueError("a future step is not queued")
            if step.status == "completed":
                if not step.output:
                    raise ValueError("a completed step has no durable output")
                if not self._has_skill_evidence(task.id, step):
                    raise ValueError("a completed step has no matching SkillRun")

    def _has_skill_evidence(self, task_id: str, step: AgentStepState) -> bool:
        try:
            definition = (
                self.intent_registry.get(step.skill_name)
                if step.skill_name == "intent_extract"
                else self.skill_executor.registry.get(step.skill_name)
            )
        except UnknownSkillError:
            return False
        statement = (
            select(SkillRun)
            .join(TaskRun, SkillRun.task_run_id == TaskRun.id)
            .where(
                TaskRun.task_id == task_id,
                SkillRun.skill_name == step.skill_name,
                SkillRun.status == RunStatus.COMPLETED,
            )
        )
        expected_metadata = {
            "step_key": step.step_key,
            "idempotency_key": step.idempotency_key,
            "skill_version": definition.version,
        }
        identity_matches: list[SkillRun] = []
        for run in self.session.scalars(statement):
            persisted_input = dict(run.input_json or {})
            metadata = persisted_input.pop(AGENT_EXECUTION_METADATA_KEY, None)
            persisted_input.pop(IMAGE_EXECUTION_CLAIM_KEY, None)
            # intent-route 阶段注入的多轮上下文只用于让模型还原指代，不属于该步骤的
            # 业务载荷：step.input 仅持久化 text/scene。比对证据前剔除 history 与
            # previous_summary，否则多轮对话后路由到工作流时，
            # 已完成的 intent 步骤会因“无匹配 SkillRun”被判为无效状态。
            persisted_input.pop("history", None)
            persisted_input.pop("previous_summary", None)
            if (
                run.skill_version == definition.version
                and persisted_input == step.input
                and metadata == expected_metadata
            ):
                identity_matches.append(run)
        return (
            len(identity_matches) == 1
            and identity_matches[0].output_json == step.output
        )

    @staticmethod
    def _intent_request_fingerprint(conversation_id: str, content: str) -> str:
        return sha256(f"{conversation_id}\0{content}".encode("utf-8")).hexdigest()

    @staticmethod
    def _provisional_task_id(
        user_id: str,
        conversation_id: str,
        request_fingerprint: str,
        attempt_ordinal: int,
    ) -> str:
        material = "\0".join(
            (user_id, conversation_id, request_fingerprint, str(attempt_ordinal))
        )
        return str(uuid5(NAMESPACE_URL, material))

    def _stop_open_intent_attempt(self, task: Task) -> AgentTurnResult:
        input_data = dict(task.input_json or {})
        route = dict(input_data.get("intent_route") or {})
        route["status"] = "possibly_billed"
        input_data["intent_route"] = route
        self.tasks.update_input(task, input_data)
        failure = {
            "code": "intent_possibly_billed",
            "message": "Intent extraction may already have completed; automatic replay is disabled.",
        }
        task.status = TaskStatus.NEEDS_ATTENTION
        task.error_json = failure
        active_run = self.tasks.get_running_run(task.id)
        if active_run is not None:
            self.tasks.finish_run(
                active_run.id,
                RunStatus.INTERRUPTED,
                error=failure,
                update_task=False,
            )
        self.session.commit()
        return AgentTurnResult(
            task=task,
            message={
                "type": "error",
                "text": "意图识别可能已产生调用费用，已停止自动重放。",
            },
        )

    def _mark_intent_route_completed(self, task: Task, intent: AgentIntent) -> None:
        input_data = dict(task.input_json or {})
        route = dict(input_data.get("intent_route") or {})
        route["status"] = "completed"
        route["output"] = intent.model_dump(mode="json")
        input_data["intent_route"] = route
        self.tasks.update_input(task, input_data)

    def _finish_intent_audit_success(
        self,
        task: Task,
        task_run: TaskRun,
        intent: AgentIntent,
    ) -> None:
        self._mark_intent_route_completed(task, intent)
        self.tasks.finish_run(
            task_run.id,
            RunStatus.COMPLETED,
            output=intent.model_dump(mode="json"),
        )

    def _finish_intent_audit_failure(
        self,
        task: Task,
        task_run: TaskRun,
        error: Exception,
    ) -> None:
        input_data = dict(task.input_json or {})
        route = dict(input_data.get("intent_route") or {})
        route["status"] = "failed"
        input_data["intent_route"] = route
        self.tasks.update_input(task, input_data)
        self.tasks.finish_run(
            task_run.id,
            RunStatus.FAILED,
            error={"code": "invalid_intent_output", "message": str(error)},
        )

    def _bind_intent_evidence(self, skill_run_id: str, state: AgentState) -> None:
        if not state.steps or state.steps[0].skill_name != "intent_extract":
            return
        step = state.steps[0]
        run = self.session.get(SkillRun, skill_run_id)
        if run is None:
            raise ValueError("intent SkillRun disappeared before workflow binding")
        persisted_input = dict(run.input_json or {})
        persisted_input[AGENT_EXECUTION_METADATA_KEY] = {
            "step_key": step.step_key,
            "idempotency_key": step.idempotency_key,
            "skill_version": run.skill_version,
        }
        run.input_json = persisted_input
        self.session.flush()

    def _stage_state(
        self,
        task: Task,
        state: AgentState,
        *,
        model_mode: ModelMode | None = None,
        reasoning_effort: ReasoningEffort | None = None,
    ) -> None:
        input_data = dict(task.input_json or {})
        input_data["agent_state"] = state.model_dump(mode="json")
        if model_mode is not None and reasoning_effort is not None:
            input_data["execution"] = {
                "model_mode": model_mode.value,
                "reasoning_effort": reasoning_effort,
            }
        self.tasks.update_input(task, input_data)

    @staticmethod
    def _mark_current_waiting(state: AgentState) -> None:
        if state.next_step_index < len(state.steps):
            state.steps[state.next_step_index].status = "waiting_confirmation"

    @staticmethod
    def _mark_current_queued(state: AgentState) -> None:
        if state.next_step_index < len(state.steps):
            state.steps[state.next_step_index].status = "queued"

    def _schema_request_fields(self, state: AgentState, *, include_required: bool) -> list[str]:
        """Normalize free-form missing-field names into the real input-field names
        that the next workflow step's Skill can actually consume.

        Free-form semantic labels (e.g. “需整理资料的商品名称”) are rarely valid Skill
        input fields.  Askable fields are:
        * names that equal an input-field name of the next step's Skill,
        * input fields that the Skill schema marks as required but are not yet
          satisfied by entities / earlier completed step outputs — only used when
          the workflow actually reached a validation error (``include_required``),
        * a raw source field (``text``) when the Skill only accepts source content
          (e.g. product_data_prepare) and no real source has been provided yet.
        """
        if state.next_step_index >= len(state.steps):
            return [str(field) for field in state.missing_fields]
        step = state.steps[state.next_step_index]
        try:
            definition = self.skill_executor.registry.get(step.skill_name)
        except UnknownSkillError:
            return [str(field) for field in state.missing_fields]
        fields = definition.input_model.model_fields

        satisfied: set[str] = set()
        for name, value in state.entities.items():
            if value not in (None, ""):
                satisfied.add(name)
        for completed in state.steps:
            if completed.status != "completed" or not isinstance(completed.output, dict):
                continue
            for name, value in completed.output.items():
                if value not in (None, ""):
                    satisfied.add(name)

        resolved: list[str] = []
        for name in state.missing_fields:
            name = str(name)
            if name in fields and name not in resolved:
                resolved.append(name)
        if include_required:
            for name, field in fields.items():
                if (
                    field.is_required()
                    and name not in satisfied
                    and name not in resolved
                ):
                    resolved.append(name)
        if not resolved and state.missing_fields:
            # Only when something was already flagged as missing do we fall back to a
            # raw source field; otherwise the flow is allowed to run and validation
            # (or the Skill's own output) drives the next request.
            source_field = next(
                (name for name in ("text", "file_ids") if name in fields), None
            )
            if source_field is not None and source_field not in satisfied:
                resolved.append(source_field)
        return resolved

    def _payload_for_step(self, state: AgentState, current_step: AgentStepState) -> dict[str, Any]:
        payload: dict[str, Any] = {"text": state.goal}
        payload.update(state.entities)
        for step in state.steps:
            if step is current_step:
                break
            if step.status == "completed":
                payload.update(step.output)

        # product_data_prepare 这类“以原始资料为输入”的 Skill 只认 text/file_ids 等
        # 入参字段；意图阶段抽取到的语义实体（品牌/杯高/容量/包装…）如果不并入 text，
        # 入参校验时会被整批丢弃，导致“用户明明提供了信息，商品整理却逐一追问缺项”。
        # 只有还没有可靠原文来源（entities.text 未由商品事实补全流程写入）时才拼装，
        # 避免与“原文追补→重跑”的收敛文本重复。
        if current_step.skill_name in PRODUCT_FACTS_SKILLS:
            source_text = str(state.entities.get("text") or "").strip()
            if not source_text:
                facts = {
                    str(name): value
                    for name, value in state.entities.items()
                    if name != "text" and value not in (None, "")
                }
                if facts:
                    lines = "\n".join(f"- {name}：{value}" for name, value in facts.items())
                    base = payload.get("text")
                    base = str(base).strip() if isinstance(base, str) else ""
                    payload["text"] = (
                        f"{base}\n\n【已提取信息】\n{lines}".strip()
                        if base
                        else f"【已提取信息】\n{lines}"
                    )
        return payload

    def _request_information(
        self, task: Task, user_id: str, state: AgentState
    ) -> ConfirmationRequest:
        return self.confirmation_gate.request(
            task_id=task.id,
            user_id=user_id,
            action_type="provide_information",
            risk_level=RiskLevel.LOW,
            summary="补充工作流所需信息",
            payload={"known_entities": state.entities},
            expires_at=utc_now() + timedelta(hours=24),
            missing_fields=state.missing_fields,
        )

    @staticmethod
    def _validation_fields(error: ValidationError) -> list[str]:
        fields: list[str] = []
        for item in error.errors():
            location = item.get("loc", ())
            name = str(location[-1]) if location else "required_information"
            name = _FIELD_LABELS.get(name, name)
            if name not in fields:
                fields.append(name)
        return fields or ["required_information"]

    @staticmethod
    def _last_output(state: AgentState) -> dict:
        for step in reversed(state.steps):
            if step.status == "completed" and step.output:
                return step.output
        return {}

    @staticmethod
    def _default_safety_identifier(user_id: str) -> str:
        return sha256(f"agent-orchestrator:{user_id}".encode("utf-8")).hexdigest()

    def _turn_result(
        self,
        task: Task,
        state: AgentState,
        executed_steps: list[str],
        *,
        confirmation: ConfirmationRequest | None = None,
        needs_clarification: bool = False,
        text: str | None = None,
    ) -> AgentTurnResult:
        return AgentTurnResult(
            task=task,
            workflow_key=state.workflow_key,
            executed_steps=executed_steps,
            agent_state=state,
            message={"type": "status", "text": text} if text else None,
            confirmation=confirmation,
            needs_clarification=needs_clarification,
        )

    @staticmethod
    def _clarification_result(
        task: Task | None = None,
        diagnostic: dict[str, str] | None = None,
    ) -> AgentTurnResult:
        capabilities = (
            "我可以帮你处理以下电商业务，请告诉我你想做哪个：\n\n"
            "**1. 采集同行** — 抓取同行商品信息、价格档、发货时效，形成采集归档\n"
            "  例：\"帮我看看同行这款保温杯卖多少钱\"、\"采集一下这个店铺的商品\"\n\n"
            "**2. 出上架策略** — 基于采集结果生成标题、属性、卖点的改进建议\n"
            "  例：\"给这款商品出个上架策略\"、\"帮我想个标题\"\n\n"
            "**3. 准备商品素材** — 整理商品资料、生成素材脚本、规划主图与详情素材\n"
            "  例：\"帮我整理这个商品的资料\"、\"给这款杯子准备素材\"\n\n"
            "**4. 写商品草稿** — 把确认过的内容写成 1688 商品草稿（发布始终需人工确认）\n"
            "  例：\"把刚才确认的内容写成草稿\"、\"帮我写个商品草稿\"\n\n"
            "直接描述你的需求，或者上传商品资料/截图即可开始。"
        )
        message: dict[str, Any] = {
            "type": "question",
            "text": capabilities,
        }
        if diagnostic is not None:
            message["diagnostic"] = diagnostic
        return AgentTurnResult(task=task, needs_clarification=True, message=message)

    @staticmethod
    def _pending_clarification_result(text: str) -> AgentTurnResult:
        return AgentTurnResult(
            needs_clarification=True,
            message={"type": "question", "text": text},
        )
