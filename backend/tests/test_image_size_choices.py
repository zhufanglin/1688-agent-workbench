import pytest
from pydantic import ValidationError


def test_user_sizes_validate_exact_pixels_and_never_accept_legacy_aliases():
    from app.domain.image_sizes import ImageSizeChoices
    assert ImageSizeChoices(main_images='2048x2048', detail_images='1728x2304', slots={'main-2':'2304x1728'}).main_images == '2048x2048'
    for size in ('1024x1024', '0x2048', '2048x0', '99999x99999', '2K', '200x20000', '2048.5x2048'):
        with pytest.raises(ValidationError):
            ImageSizeChoices(main_images=size)
    with pytest.raises(ValidationError):
        ImageSizeChoices(slots={'arbitrary':'2048x2048'})


def test_chat_sizes_override_selection_without_reusing_product_dimensions():
    from app.domain.image_sizes import resolve_image_sizes
    result = resolve_image_sizes('主图做成方图，详情图用2304×1728，main-2用1728x2304', {'main_images':'2496x1664'})
    assert result['main_images'] == '2048x2048'
    assert result['detail_images'] == '2304x1728'
    assert result['slots']['main-2'] == '1728x2304'
    assert resolve_image_sizes('杯子规格20x30厘米', None) == {}
    assert resolve_image_sizes('主图展示20x30厘米的商品', None) == {}
    assert resolve_image_sizes('主图为什么是1:1？', None) == {}
    assert resolve_image_sizes('主图不要用16:9', None) == {}
    with pytest.raises(ValueError):
        resolve_image_sizes('main-10用1728x2304', None)


def test_plan_dimensions_are_server_owned_and_slot_choice_beats_group():
    from app.domain.image_sizes import apply_plan_sizes
    plan = {'main_images':[{'slot_key':'main-1','generation_size':'4096x4096'},{'slot_key':'main-2'}], 'detail_images':[{'slot_key':'detail-1'}], 'sku_images':[]}
    apply_plan_sizes(plan, {'main_images':'2496x1664','slots':{'main-2':'1728x2304'}})
    assert plan['main_images'][0]['generation_size'] == '2496x1664'
    assert plan['main_images'][1]['generation_size'] == '1728x2304'
    assert plan['main_images'][1]['target_aspect_ratio'] == '3:4'
    assert plan['detail_images'][0]['generation_size'] == '1728x2304'


def test_chat_multiple_groups_questions_and_later_commands_have_clear_precedence():
    from app.domain.image_sizes import resolve_image_sizes
    assert resolve_image_sizes('主图用2304x1728 详情图用2048x2048', None) == {'main_images':'2304x1728','detail_images':'2048x2048'}
    assert resolve_image_sizes('主图和详情图都用2304x1728', None) == {'main_images':'2304x1728','detail_images':'2304x1728'}
    assert resolve_image_sizes('主图的图片尺寸改为2304x1728', None) == {'main_images':'2304x1728'}
    assert resolve_image_sizes('为什么主图是2304x1728', None) == {}
    assert resolve_image_sizes('不要把主图改成2304x1728', None) == {}
    selected={'slots':{'main-1':'2304x1728','detail-1':'1728x2304'}}
    result=resolve_image_sizes('所有图用2048x2048，main-2用1728x2304', selected)
    assert result['slots'] == {'main-2':'1728x2304'}
    result=resolve_image_sizes('主图用2048x2048', selected)
    assert result['slots'] == {'detail-1':'1728x2304'}


def test_exact_requested_pixels_reach_provider_unchanged(tmp_path):
    from test_images import build_service
    from app.services.image_service import ImageGenerateRequest
    service, session, *_ = build_service(tmp_path)
    request = ImageGenerateRequest(task_id='test',slot_key='main-1',prompt='test',size='1728x2304',quality='medium')
    service._call_images(request, [])
    assert service.client.images.generate_requests[-1]['size'] == '1728x2304'
    session.close()


def test_selected_size_beats_skill_ratio_at_paid_boundary():
    from app.services.agent_image_handler import AgentImageHandler
    payload = {'detail_images':[{'slot_key':'detail-1','source_strategy':'generate','prompt_brief':'test', 'generation_size':'2048x2048','target_aspect_ratio':'3:4'}]}
    assert AgentImageHandler._first_generatable_slot('task',payload)['size'] == '2048x2048'


def test_size_selection_is_persisted_and_approval_cannot_be_reused(tmp_path):
    from test_agent_api import FakeGateway, build_client, create_conversation, product_data_output, asset_plan_output
    gateway = FakeGateway({'scenario':'manufacturing','goal':'规划商品素材','entities':{},'missing_fields':[], 'suggested_skill':'product_asset_workflow'}, product_data_output(), asset_plan_output())
    with build_client(tmp_path,gateway) as client:
        cid = create_conversation(client)
        response = client.post(f'/api/conversations/{cid}/agent/messages', json={'content':'规划保温杯素材', 'model_mode':'manual-glm','image_sizes':{'main_images':'1728x2304'}})
        assert response.status_code == 200, response.text
        turn=response.json()
        assert turn['confirmation']['image_request'] == {'slot_key':'main-1','size':'1728x2304','count':1}
        assert turn['task']['state']['asset_plan']['main_images'][0]['generation_size'] == '1728x2304'
        history=client.get(f'/api/conversations/{cid}').json()
        assert history['messages'][-1]['content']['structured']['asset_plan']['main_images'][0]['generation_size'] == '1728x2304'
        changed=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'主图改为2048x2048','model_mode':'manual-glm','image_sizes':{'main_images':'2048x2048'}})
        assert changed.status_code == 409
        assert len(gateway.requests) == 3


def test_invalid_user_size_rejected_before_any_model_call(tmp_path):
    from test_agent_api import FakeGateway, build_client, create_conversation
    gateway=FakeGateway()
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'生成主图','model_mode':'manual-glm','image_sizes':{'main_images':'1024x1024'}})
        assert response.status_code == 422
        assert gateway.requests == []


def test_size_can_be_set_while_filling_product_info_then_requires_new_image_approval(tmp_path):
    from test_agent_api import FakeGateway, build_client, create_conversation, product_data_output, asset_plan_output
    output=product_data_output(); output['missing_fields']=['材质']
    gateway=FakeGateway({'scenario':'manufacturing','goal':'商品素材','entities':{},'missing_fields':[], 'suggested_skill':'product_asset_workflow'},output,asset_plan_output())
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        first=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'为杯子规划18张素材，先生成首张主图','model_mode':'manual-glm','image_sizes':{'slots':{'main-1':'1728x2304'}}}).json()
        confirmation=first['confirmation']
        response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'补充信息','model_mode':'manual-glm', 'image_sizes':{'main_images':'2304x1728'},'information':{'confirmation_id':confirmation['id'],'version':confirmation['version'],'values':{'材质':'316不锈钢'}}})
        assert response.status_code == 200, response.text
        assert response.json()['confirmation']['image_request']['size'] == '2304x1728'
        assert response.json()['confirmation']['action_type'] == 'generate_paid_assets'
        assert len(gateway.requests) == 3
