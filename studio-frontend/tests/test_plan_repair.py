from types import SimpleNamespace
import pytest
from studio.providers import Providers
from test_service import client, prepare

def test_plan_repairs_copy_conflict_once():
    provider=Providers(None)
    replies=iter([({'prompt':'这是完整的商品摄影画面规划说明','copy':['错误叠字']},{}),
                  ({'prompt':'这是完整的商品摄影画面规划说明','copy':[]},{})])
    provider.json_call=lambda *args:next(replies)
    data,_=provider.plan('商品原图',[],SimpleNamespace(copy_mode='none',copy_text=''))
    assert data['copy']==[]

def test_invalid_plan_stops_after_one_repair():
    provider=Providers(None)
    replies=iter([({'prompt':'这是完整的商品摄影画面规划说明','copy':['wrong']},{'total_tokens':10})]*2)
    provider.json_call=lambda *args:next(replies)
    with pytest.raises(ValueError) as error:
        provider.plan('商品',[],SimpleNamespace(copy_mode='none',copy_text=''))
    assert error.value.safe_plan_error=='无字规划含叠加文案'
    assert len(error.value.planning_usage)==2

def test_network_failure_is_not_automatically_retried():
    provider=Providers(None)
    replies=iter([TimeoutError('private'),AssertionError('retried')])
    def fail(*args):raise next(replies)
    provider.json_call=fail
    with pytest.raises(TimeoutError):
        provider.plan('商品',[],SimpleNamespace(copy_mode='none',copy_text=''))

def test_planning_failure_is_not_unknown_image_result(client):
    def fail(*args):raise ValueError('private raw provider text')
    client.app.state.engine.factory=lambda:SimpleNamespace(plan=fail)
    job=prepare(client,ai_plan=True).json()
    client.post('/api/jobs/'+job['id']+'/approve',json={'revision':1})
    result=client.get('/api/jobs/'+job['id']).json()
    assert result['failure_stage']=='planning'
    assert '未调用生图模型' in result['error']
    assert 'private' not in result['error']
    assert result['outputs']==[]
