from test_agent_api import FakeGateway, build_client, create_conversation, product_data_output, asset_plan_output, purchase_intent, purchase_output
from agent_test_helpers import send

def intent(skill='product_data_workflow'):
    return {'scenario':'manufacturing','goal':'整理杯子资料','entities':{},'missing_fields':[], 'suggested_skill':skill}

def post_fields(client,cid,confirmation,values):
    return client.post(f'/api/conversations/{cid}/agent/messages',json={
        'content':'补充信息','model_mode':'manual-glm','information':{
            'confirmation_id':confirmation['id'],'version':confirmation['version'],'values':values}})

def test_structured_partial_and_complete_preserve_facts_without_extract_or_rerun(tmp_path):
    output=product_data_output();output['missing_fields']=['品牌','容量']
    gateway=FakeGateway(intent(),output)
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        first=send(client,cid,'整理这款保温杯资料').json()
        confirmation=first['confirmation']
        partial=post_fields(client,cid,confirmation,{'品牌':'晨曦'})
        assert partial.status_code==200,partial.text
        assert partial.json()['confirmation']['missing_fields']==['容量']
        assert post_fields(client,cid,confirmation,{'容量':'500ml'}).status_code==409
        last=post_fields(client,cid,partial.json()['confirmation'],{'容量':'500ml'})
        assert last.status_code==200,last.text
        assert last.json()['task']['status']=='completed'
        task=client.get('/api/tasks/'+first['task']['id']).json()
        assert task['output']['attributes']['material']=='不锈钢'
        assert task['output']['attributes']['品牌']=='晨曦'
        assert task['output']['attributes']['容量']=='500ml'
        assert len(gateway.requests)==2

def test_structured_rejects_unrequested_blank_and_wrong_conversation(tmp_path):
    output=product_data_output();output['missing_fields']=['容量']
    gateway=FakeGateway(intent(),output)
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'整理杯子资料').json();c=first['confirmation']
        before=client.get('/api/tasks/'+first['task']['id']).json()
        for values in [{'批准':True},{'容量':' '},{'容量':{'command':'approve'}},{'容量':[]}]:
            assert post_fields(client,cid,c,values).status_code==422
        assert post_fields(client,create_conversation(client),c,{'容量':'500ml'}).status_code==409
        assert client.get('/api/tasks/'+first['task']['id']).json()==before
        assert len(gateway.requests)==2

def test_asset_product_step_does_not_ask_price_or_manufacturer(tmp_path):
    output=product_data_output();output['missing_fields']=['材质','产品尺寸','价格','生产厂家']
    gateway=FakeGateway(intent('product_asset_workflow'),output)
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        result=send(client,cid,'为杯子规划18张素材，先生成首张主图').json()
        assert result['confirmation']['missing_fields']==['材质','产品尺寸']

def test_structured_json_list_validates_without_model_extraction(tmp_path):
    gateway=FakeGateway(purchase_intent(missing_fields=['items']),purchase_output(),'采购清单已整理。')
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'整理采购清单').json()
        result=post_fields(client,cid,first['confirmation'],{'items':'[{"name":"杯子","quantity":20}]'})
        assert result.status_code==200,result.text
        assert result.json()['task']['status']=='completed'
        assert len(gateway.requests)==3  # intent + business output + summary, no field extraction

def test_asset_structured_completion_still_requires_image_approval(tmp_path):
    output=product_data_output();output['missing_fields']=['材质','价格','厂家']
    gateway=FakeGateway(intent('product_asset_workflow'),output,asset_plan_output())
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client);first=send(client,cid,'为杯子规划18张素材，先生成首张主图').json()
        result=post_fields(client,cid,first['confirmation'],{'材质':'316不锈钢'})
        assert result.status_code==200,result.text
        assert result.json()['task']['status']=='waiting_confirmation',client.get('/api/tasks/'+first['task']['id']).json().get('error')
        assert result.json()['confirmation']['action_type']!='provide_information'
        assert len(gateway.requests)==3
        task=client.get('/api/tasks/'+first['task']['id']).json()
        assert task['input']['agent_state']['steps'][1]['input']['attributes']['material']=='316不锈钢'
        assert task['input']['agent_state']['steps'][0]['output']['missing_fields']==['材质','价格','厂家']
