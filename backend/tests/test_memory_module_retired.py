import pytest
from sqlalchemy import event, select
from app.domain.models import BusinessMemory
from test_agent_api import FakeGateway, build_client, chat_intent, create_conversation

@pytest.mark.parametrize('method,path',[('GET','/api/memories'),('POST','/api/memories'),('PUT','/api/memories/old'),('POST','/api/memories/old/confirm'),('DELETE','/api/memories/old')])
def test_memory_api_is_unavailable(tmp_path,method,path):
    with build_client(tmp_path,FakeGateway()) as client:
        create_conversation(client)
        assert client.request(method,path,json={}).status_code in {404,405}
        assert not any(p.startswith('/api/memories') for p in client.get('/openapi.json').json()['paths'])

@pytest.mark.parametrize('text',['晨曦杯系列用什么材质？','记住这个系列的资料\n系列：晨曦杯\n材质：316不锈钢'])
def test_chat_does_not_read_or_write_retired_memory_table(tmp_path,text):
    gateway=FakeGateway(chat_intent(),'只能根据本次对话提供的资料回答。')
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        with client.app.state.session_factory() as session:
            session.add(BusinessMemory(user_id='pilot',scope='family',subject='晨曦杯',fields={'material':'封存材质'},source='历史资料',status='confirmed',version=1))
            session.commit()
            engine=session.bind
        statements=[]
        def track(conn,cursor,statement,parameters,context,executemany):
            if 'business_memories' in statement.lower():statements.append(statement)
        event.listen(engine,'before_cursor_execute',track)
        try:
            response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':text,'model_mode':'manual-glm'})
            assert response.status_code==200,response.text
            answer=response.json()['assistant']['content']
            assert answer['type'] not in {'memory_candidate','memory_query'}
            assert not answer.get('memory_sources') and not statements
        finally:event.remove(engine,'before_cursor_execute',track)
        with client.app.state.session_factory() as session:
            records=session.scalars(select(BusinessMemory)).all()
            assert len(records)==1 and records[0].fields=={'material':'封存材质'}

def test_old_client_cannot_submit_memory_references(tmp_path):
    gateway=FakeGateway()
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'使用旧记忆','model_mode':'manual-glm','memory_refs':[{'id':'old','version':1}]})
        assert response.status_code==422 and not gateway.requests

def test_legacy_memory_snapshots_are_not_forwarded_to_business_model():
    from types import SimpleNamespace
    from app.services.agent_orchestrator import AgentOrchestrator
    state=SimpleNamespace(goal='整理商品',workflow_key='product_data_workflow',steps=[],entities={
        'material':'不锈钢','memory_sources':[{'fields':{'brand':'封存品牌'}}],
        'memory_conflicts':[{'memory_value':'封存品牌'}]})
    payload=AgentOrchestrator._payload_for_step(None,state,SimpleNamespace(skill_name='product_data_prepare'))
    assert 'memory_sources' not in payload and 'memory_conflicts' not in payload
    assert '封存品牌' not in payload['text'] and '不锈钢' in payload['text']
