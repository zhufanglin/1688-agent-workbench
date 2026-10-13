"""Validated user-entered fields, never model-extracted approval authority."""
from fastapi import HTTPException
from pydantic import ValidationError
import json
from app.domain.models import utc_now

ALIASES = {'材质':'material','产品材质':'material','材质成分':'material','商品名称':'name','名称':'name',
           '产品名称':'name','品牌':'brand','容量':'capacity','颜色':'color','杯身颜色':'color','产品颜色':'color',
           '尺寸':'dimensions','产品尺寸':'dimensions','重量':'weight','规格':'specifications','风格':'style','画面风格':'style','类目':'category'}


def product_projection(output, updates):
    if not updates:
        return output
    canonical={ALIASES.get(key,key):value for key,value in updates.items()}
    product=dict(output.get('product',{}))
    for key,value in canonical.items():
        if key in product or key in {'name','brand','category'}:
            product[key]=value
    return {**output,'product':product,'attributes':{**output.get('attributes',{}),**updates,**canonical},
            'missing_fields':[key for key in output.get('missing_fields',[]) if ALIASES.get(key,key) not in canonical],
            'evidence':[*output.get('evidence',[]),'用户通过版本绑定的结构化表单补充：'+', '.join(updates)]}


def validate_submission(orchestrator, pending, submission, user_id):
    if len(pending) != 1 or pending[0].id != submission.confirmation_id:
        raise HTTPException(409, '补参任务已变化，请刷新后重新填写')
    confirmation = pending[0]
    if (confirmation.action_type != 'provide_information' or confirmation.version != submission.version
            or confirmation.expires_at.replace(tzinfo=utc_now().tzinfo) <= utc_now()):
        raise HTTPException(409, '当前卡片不是有效的补参卡或版本已变化，请刷新')
    values = submission.values
    if not set(values) <= set(confirmation.missing_fields_json):
        raise HTTPException(422, '包含本任务未要求补充的字段')
    if any(key in {'file_ids','reference_file_ids'} for key in values):
        raise HTTPException(422, '文件请通过附件上传，不能填写文件ID')
    if any(value is None or value == '' or (isinstance(value,str) and (not value.strip() or len(value)>4000)) or value == [] or value == {} for value in values.values()):
        raise HTTPException(422, '补充内容不能为空或超过4000字符')
    task = orchestrator.tasks.get_for_user(confirmation.task_id, user_id)
    if task is None:
        raise HTTPException(404, '任务不存在')
    # The constant is shared with the original product-facts flow.
    from app.services.agent_orchestrator import PRODUCT_FACTS_ASK_KIND
    product_facts = confirmation.payload_json.get('kind') == PRODUCT_FACTS_ASK_KIND
    if product_facts:
        if any(not isinstance(value,str) for value in values.values()) or any(key.startswith('_') or key in {'text','memory_sources','file_ids','reference_file_ids','steps','workflow_key'} for key in values):
            raise HTTPException(422, '商品描述字段必须填写文本')
        return confirmation, {key:value.strip() for key,value in values.items()}, True
    try:
        validated = orchestrator._validate_extracted_values(task, list(confirmation.missing_fields_json), values)
    except (ValueError, TypeError, ValidationError):
        try:
            parsed={key:json.loads(value) if isinstance(value,str) and value.lstrip().startswith(('[','{')) else value for key,value in values.items()}
            validated=orchestrator._validate_extracted_values(task,list(confirmation.missing_fields_json),parsed)
        except (ValueError,TypeError,ValidationError):
            raise HTTPException(422, '字段格式不符合当前任务要求；列表/对象请填写有效JSON')
    return confirmation, validated, False


def apply_submission(orchestrator, confirmation, values, product_facts, user_id, message_id, files=()):
    task = orchestrator.tasks.get_for_user(confirmation.task_id,user_id)
    state = orchestrator._agent_state(task)
    previous_files=list(state.entities.get('file_ids') or [])
    previous_refs=list(state.entities.get('reference_file_ids') or [])
    if files:
        values=dict(values)
        if 'file_ids' in confirmation.missing_fields_json: values['file_ids']=[item.id for item in files]
        refs=[item.id for item in files if item.mime_type.startswith('image/')]
        if refs and 'reference_file_ids' in confirmation.missing_fields_json: values['reference_file_ids']=refs
    confirmation = orchestrator.confirmation_gate.update_missing_information(
        confirmation.id,version=confirmation.version,values=values,actor_id=user_id)
    state.entities = {**state.entities, **values}
    if product_facts:
        for key,value in values.items():
            state.entities[ALIASES.get(key,key)] = value
    changed_keys={key for key in values}
    canonical_changes={ALIASES.get(key,key) for key in changed_keys}
    changed_keys.update(canonical_changes)
    changed_keys.update(alias for alias,canonical in ALIASES.items() if canonical in canonical_changes)
    state.entities['field_sources']={key:source for key,source in state.entities.get('field_sources',{}).items() if key not in changed_keys}
    if files:
        state.entities['file_ids'] = list(dict.fromkeys([*previous_files,*(item.id for item in files)]))
        state.entities['reference_file_ids'] = list(dict.fromkeys([*previous_refs,*(item.id for item in files if item.mime_type.startswith('image/'))]))
    confirmation.missing_fields_json=[key for key in confirmation.missing_fields_json if key not in values]
    state.missing_fields = list(confirmation.missing_fields_json)
    if product_facts:
        step = state.steps[state.next_step_index]
        # Keep original SkillRun evidence immutable; project user amendments only
        # for downstream inputs/final output, not into the recorded model output.
        updates=dict(state.entities.get('_structured_product_updates',{}))
        updates[step.step_key]={**updates.get(step.step_key,{}),**values}
        state.entities['_structured_product_updates']=updates
    orchestrator._stage_state(task,state)
    if state.missing_fields:
        orchestrator.session.commit()
        return orchestrator._turn_result(task,state,[],confirmation=confirmation,needs_clarification=True,text='已保存本次填写的信息，请继续补充剩余字段。')
    if product_facts:
        result = orchestrator._finish_product_facts_skipped(task,confirmation,state,[],user_id,message_id)
        if result.task.status.value == 'completed':
            result.message = {'type':'result','text':'商品资料已补齐，已保留原有资料和本次补充的信息。'}
        return result
    orchestrator.confirmation_gate.complete_missing_information(confirmation.id,version=confirmation.version,
        actor_id=user_id,idempotency_key=f'{message_id}:{confirmation.id}:structured')
    orchestrator._mark_current_queued(state)
    orchestrator._stage_state(task,state)
    orchestrator.session.commit()
    return orchestrator.resume(task.id,user_id)
