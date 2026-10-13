from test_agent_api import FakeGateway, build_client, create_conversation, product_data_output, asset_plan_output
from test_structured_information import intent
from agent_test_helpers import send


def test_optional_asset_facts_do_not_block_but_remain_unknown(tmp_path):
    output=product_data_output()
    output['missing_fields']=['保温时长','价格','生产厂家']
    gateway=FakeGateway(intent('product_asset_workflow'),output,asset_plan_output())
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        result=send(client,cid,'规划18张杯子素材并先生成首图').json()
        assert result['confirmation']['action_type']!='provide_information'
        task=client.get('/api/tasks/'+result['task']['id']).json()
        plan_input=task['input']['agent_state']['steps'][1]['input']
        assert plan_input['unverified_fields']==['保温时长','价格','生产厂家']
        assert '保温时长' not in plan_input['attributes']
        assert len(gateway.requests)==3


def test_explicit_price_poster_does_require_price(tmp_path):
    output=product_data_output();output['missing_fields']=['价格','厂家']
    gateway=FakeGateway(intent('product_asset_workflow'),output)
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        result=send(client,cid,'制作显示价格的杯子促销主图').json()
        assert result['confirmation']['missing_fields']==['价格']


def test_product_data_does_not_inherit_asset_optional_policy(tmp_path):
    output=product_data_output();output['missing_fields']=['保温时长','价格','未知特殊属性']
    gateway=FakeGateway(intent(),output)
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        result=send(client,cid,'整理商品资料').json()
        assert result['confirmation']['missing_fields']==output['missing_fields']
