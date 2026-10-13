from test_agent_api import build_client, create_conversation, FakeGateway

def test_explicit_execution_still_enters_business_workflow(tmp_path):
    from test_agent_api import purchase_intent,purchase_output
    gateway=FakeGateway({**purchase_intent(),'execution_requested':True},purchase_output())
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'制作保温杯采购清单','model_mode':'manual-glm'})
        assert response.status_code==200
        assert response.json()['task'] is not None
        assert response.json()['task']['workflow_key']=='purchase_list_workflow'

def test_possible_workflow_is_not_execution_permission(tmp_path):
    gateway=FakeGateway({'scenario':'sourcing','goal':'解读资料','entities':{},'missing_fields':[],
        'suggested_skill':'product_data_workflow'},'这份资料主要介绍包装订制。')
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'你看看','model_mode':'manual-glm'})
        assert response.status_code==200
        result=response.json()
        assert result['assistant']['content']['type']=='chat'
        assert result['confirmation'] is None
        assert result['task'] is None
        assert len(gateway.requests)==2
