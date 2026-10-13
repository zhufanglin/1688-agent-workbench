from app.services.template_catalog import get_template,compose_prompt
from app.services.template_selection import select_template
from test_template_library import setup
from app.domain.models import Task

def test_past_tense_multi_image_chat_reaches_normal_agent():
    """A selected style plus a count does not itself request creation."""
    from app.services.detail_chat import route
    from types import SimpleNamespace
    repository=SimpleNamespace(list_messages=lambda _:[])
    assert route(None,None,repository,'conversation',None,
                 '昨天拍了三张白底照片，今天感觉不错',[]) is None

def test_pending_template_choice_still_rejects_multiple_previews():
    from app.services.detail_chat import route
    from types import SimpleNamespace
    previous=SimpleNamespace(role=SimpleNamespace(value='assistant'),content_json={
        'template_selection_request':True,'detail_request':'做商品图'})
    repository=SimpleNamespace(list_messages=lambda _:[previous])
    result=route(None,None,repository,'conversation',None,'白底，三张',[])
    assert '完整套图' in result['text']
    assert not result.get('native_job_id')

def test_explicit_template_wins_over_product_category():
    assert select_template('用模板：warm-gift，做茶饮商品图')['id']=='warm-gift'

def test_distinct_detail_requests_choose_distinct_templates():
    assert select_template('做乌龙茶详情长图')['id']=='detail-beverage'
    assert select_template('做女装详情长图')['id']=='detail-fashion'
    assert select_template('做折叠伞详情长图')['id']=='detail-household'

def test_unknown_template_and_ambiguous_requests_do_not_fallback():
    assert select_template('使用模板：不存在，做女装详情页') is None
    assert select_template('做一个京东电商商品图') is None

def test_negated_generation_does_not_prepare_template(setup):
    from app.services.detail_chat import route
    from types import SimpleNamespace
    repository=SimpleNamespace(list_messages=lambda _:[])
    assert route(None,None,repository,'conversation',None,'不要做乌龙茶详情长图',[]) is None

def test_detail_prompts_load_real_skill_and_preserve_different_designs():
    prompts=[]
    for id in ['detail-beverage','detail-fashion','detail-household']:
        template=get_template(id)
        prompt,source=compose_prompt(template,'测试商品','已知卖点',template['workflow'])
        assert source['name']=='xinghe-ecommerce-detail-ark'
        assert 'buyer-demand-strategy.md' in prompt
        assert template['prompt_rule'] in prompt
        prompts.append(prompt)
    assert len(set(prompts))==3

def test_chat_and_catalog_share_selected_template_and_real_skill(setup):
    client,calls,file,app=setup
    for phrase,id in [('做乌龙茶详情长图','detail-beverage'),('做女装详情长图','detail-fashion'),('做折叠伞详情长图','detail-household')]:
        cid=client.post('/api/conversations',json={'title':phrase,'model_mode':'manual-glm'}).json()['id']
        response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':phrase+'，商品名称：测试商品','model_mode':'manual-glm','file_ids':[file['id']]})
        assert response.status_code==200,response.text
        answer=response.json()['assistant']['content']
        job=client.get('/api/template-jobs/'+answer['native_job_id']).json()
        assert job['template_id']==id
        assert job['provenance']['name']=='xinghe-ecommerce-detail-ark'
        with app.state.session_factory() as session:
            task=session.get(Task,job['id'])
            assert get_template(id)['prompt_rule'] in task.input_json['agent_state']['entities']['prompt']
            assert phrase in task.input_json['agent_state']['entities']['prompt']
    assert not calls

def test_ambiguous_chat_waits_and_resumes_with_explicit_choice(setup):
    client,calls,file,app=setup
    cid=client.post('/api/conversations',json={'title':'选择模板','model_mode':'manual-glm'}).json()['id']
    url=f'/api/conversations/{cid}/agent/messages'
    reply=client.post(url,json={'content':'做一个京东电商商品图','model_mode':'manual-glm','file_ids':[file['id']]}).json()['assistant']['content']
    assert reply['template_selection_request'] and not reply.get('native_job_id')
    reply=client.post(url,json={'content':'模板：warm-gift，商品名称：测试商品','model_mode':'manual-glm'}).json()['assistant']['content']
    job=client.get('/api/template-jobs/'+reply['native_job_id']).json()
    assert job['template_id']=='warm-gift' and job['size']=='2048x2048'
    assert not calls


def test_pending_template_selection_yields_to_new_whole_asset_plan(tmp_path):
    """Moving the whole-set guard after pending concatenation revives stale template intent."""
    from test_agent_api import FakeGateway, asset_plan_output, build_client, create_conversation, product_data_output

    current_request='为杯子规划18张素材，并申请生成第一张主图'
    gateway=FakeGateway(
        {'scenario':'manufacturing','goal':'规划杯子素材','entities':{},'missing_fields':[],
         'suggested_skill':'product_asset_workflow'},
        product_data_output(),
        asset_plan_output(),
    )
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        url=f'/api/conversations/{cid}/agent/messages'
        first=client.post(url,json={'content':'做一个京东电商商品图','model_mode':'manual-glm'}).json()
        assert first['assistant']['content']['template_selection_request']

        response=client.post(url,json={'content':current_request,'model_mode':'manual-glm'})
        persisted=client.get('/api/tasks/'+response.json()['task']['id']).json()

    assert response.status_code==200,response.text
    result=response.json()
    assert result['task']['workflow_key']=='product_asset_workflow'
    assert result['confirmation']['action_type']=='generate_paid_assets'
    assert persisted['input']['intent_route']['input']['text']==current_request
    assert len(gateway.requests)==3


def test_sku_count_in_single_image_is_not_rerouted_as_whole_asset_plan():
    """Broad number matching must not steal an ordinary single-image template request."""
    from app.services.detail_chat import route
    from types import SimpleNamespace

    repository=SimpleNamespace(list_messages=lambda _:[])
    result=route(None,None,repository,'conversation',None,
                 '模板：studio-white，规划一张包含3个SKU尺寸标注的商品素材主图',[])

    assert result is not None
    assert result['detail_image_request'] is True
