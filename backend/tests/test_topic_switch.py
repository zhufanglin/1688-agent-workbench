import json
import pytest
from test_agent_api import FakeGateway, build_client, create_conversation, product_data_output
from test_structured_information import intent
from agent_test_helpers import send


def decision(kind='discussion',reply='白底突出轮廓，场景图更有生活感；你更想表达哪种感觉？',values=None):
    return {'intent':kind,'reply':reply,'values':values or {}}

@pytest.mark.parametrize('text,kind',[
    ('为啥非要知道材质？','question'),('先不聊杯子，我想聊聊开店','change_topic'),
    ('你觉得哪个风格合适？','discussion'),('你好','discussion'),
    ('还是用另一种吧','clarify'),('我要做另一款产品了','new_task'),('接着上次的事','return_task'),('先这样','discussion')])
def test_conversation_intents_preserve_task_and_approval(tmp_path,text,kind):
    output=product_data_output();output['missing_fields']=['材质']
    gateway=FakeGateway(intent(),output,decision(kind))
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'整理杯子资料').json()
        before=client.get('/api/tasks/'+first['task']['id']).json()
        response=send(client,cid,text)
        assert response.status_code==200,response.text
        result=response.json()
        assert result['assistant']['content']['type']=='chat'
        assert result['assistant']['content']['dialogue_mode']==('task' if kind=='return_task' else 'conversation')
        assert result['confirmation']['id']==first['confirmation']['id']
        assert result['confirmation']['missing_fields']==['材质']
        assert client.get('/api/tasks/'+first['task']['id']).json()==before
        assert len(gateway.requests)==3


def test_attachment_discussion_does_not_attach_to_task(tmp_path):
    output=product_data_output();output['missing_fields']=['材质']
    gateway=FakeGateway(intent(),output,decision('discussion'))
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'整理杯子资料').json()
        before=client.get('/api/tasks/'+first['task']['id']).json()
        uploaded=client.post('/api/files',files={'file':('cup.png',b'\x89PNG\r\n\x1a\ntest','image/png')}).json()
        result=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'先不做，聊聊这张图','model_mode':'manual-glm','file_ids':[uploaded['id']]}).json()
        assert result['assistant']['content']['type']=='chat'
        assert client.get('/api/tasks/'+first['task']['id']).json()==before


def test_pending_approval_claim_is_not_shown(tmp_path):
    output=product_data_output();output['missing_fields']=['材质']
    claim='审批已通过，任务已恢复执行。'
    gateway=FakeGateway(intent(),output,decision('discussion',claim))
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);send(client,cid,'整理杯子资料')
        result=send(client,cid,'现在什么状态').json()
        assert claim not in result['assistant']['content']['text']
        context=json.loads(gateway.requests[-1].input_items[-1]['content'])
        assert context['task']['missing_fields']==['材质']
        assert context['history']

def test_explicit_fact_uses_validated_merge_not_product_regeneration(tmp_path):
    output=product_data_output();output['missing_fields']=['材质','容量']
    gateway=FakeGateway(intent(),output,decision('provide_information','收到',{'材质':'316不锈钢'}))
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'整理杯子资料').json()
        result=send(client,cid,'材质就写316不锈钢').json()
        assert result['confirmation']['missing_fields']==['容量']
        assert len(gateway.requests)==3


def test_confirmation_changed_during_model_call_is_not_overwritten(tmp_path):
    from app.domain.models import ConfirmationRequest
    output=product_data_output();output['missing_fields']=['材质']
    gateway=FakeGateway(intent(),output,decision('provide_information','收到',{'材质':'钢'}))
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'整理杯子资料').json()
        before=client.get('/api/tasks/'+first['task']['id']).json()
        run=gateway.run
        def racing_run(request):
            result=run(request)
            with client.app.state.session_factory() as session:
                record=session.get(ConfirmationRequest,first['confirmation']['id'])
                record.version += 1
                session.commit()
            return result
        gateway.run=racing_run
        result=send(client,cid,'材质是钢')
        assert result.status_code==409
        assert client.get('/api/tasks/'+first['task']['id']).json()==before


def test_execution_approval_cannot_be_satisfied_by_discussion(tmp_path):
    from test_agent_api import asset_plan_output
    gateway=FakeGateway(intent('product_asset_workflow'),product_data_output(),asset_plan_output(),decision('discussion','我们先讨论构图。'))
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'规划18张素材并生成首图').json()
        assert first['confirmation']['action_type'] != 'provide_information'
        before=client.get('/api/tasks/'+first['task']['id']).json()
        result=send(client,cid,'我觉得先讨论构图').json()
        assert result['assistant']['content']['type']=='chat'
        assert result['confirmation']['id']==first['confirmation']['id']
        assert client.get('/api/tasks/'+first['task']['id']).json()==before

@pytest.mark.parametrize('model_output',[
    decision('provide_information','收到',{'材质':'虚构材质'}),
    {'intent':'approve','reply':'批准了','values':{}}, 'not json',
    decision('discussion','我已经发布商品了',{'材质':'钢'})])
def test_invalid_model_decision_does_not_execute_or_mutate(tmp_path,model_output):
    output=product_data_output();output['missing_fields']=['材质']
    gateway=FakeGateway(intent(),output,model_output)
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'整理杯子资料').json()
        before=client.get('/api/tasks/'+first['task']['id']).json()
        result=send(client,cid,'你觉得呢').json()
        assert result['assistant']['content']['type']=='chat'
        assert client.get('/api/tasks/'+first['task']['id']).json()==before
        assert len(gateway.requests)==3
