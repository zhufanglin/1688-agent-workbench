from types import SimpleNamespace as NS
from app.config import Settings
from app.domain.schemas import ModelRunRequest
from app.services.model_gateway import ModelGateway

def test_glm_uses_chat_protocol_and_records_usage():
    calls=[];saved=[]
    def create(**kw):
        calls.append(kw)
        return NS(id='glm-test',choices=[NS(message=NS(content='已了解'),finish_reason='stop')],usage=NS(prompt_tokens=10,completion_tokens=4,total_tokens=14))
    gateway=ModelGateway(client=NS(chat=NS(completions=NS(create=create))),settings=Settings(_env_file=None,internal_access_token="test",safety_hash_secret="test"),usage_recorder=NS(record_success=lambda r,v:saved.append(v),record_failure=lambda *a,**k:None))
    result=gateway.run(ModelRunRequest(conversation_id='c',model_mode='manual-glm',reasoning_effort='low',input_items=[{'role':'user','content':'你好'}],safety_identifier='test'))
    assert calls[0]['model']=='glm-5-3-flash-260828'
    assert 'messages' in calls[0] and 'input' not in calls[0]
    assert result.output_text=='已了解' and saved[0].usage.total_tokens==14

def test_unpriced_unlimited_usage_is_explicit_and_limited_mode_still_blocks(tmp_path):
    import pytest
    from app.services.budget_guard import BudgetGuard,BudgetBlocked
    guard=BudgetGuard(tmp_path/'budget.db',{},enforce_limits=False)
    guard.reserve('text','glm-5-3-flash-260828','c')
    assert guard.status()['unpriced_requests']==1
    assert guard.status()['cost_complete'] is False
    with pytest.raises(BudgetBlocked):BudgetGuard(tmp_path/'limited.db',{}).reserve('text','glm','c')

