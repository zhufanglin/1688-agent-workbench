from types import SimpleNamespace
from app.services.ecommerce_generation.contracts import JobRequest, Plan


def req(kind='detail'):
    return JobRequest(request_id='x',reference_file_id='photo',brief='淘宝商品图',image_type=kind,sku_label='单个' if kind=='sku' else None)


def test_default_routes_and_prompt_really_contains_design():
    from app.services.ecommerce_generation.design_strategy import load_strategy
    from app.services.ecommerce_generation.engine import image_prompt
    detail=load_strategy('detail');main=load_strategy('main')
    assert detail['name']=='xinghe-ecommerce-detail-ark'
    assert main['name']=='xinghe-ecommerce-creative-image-ark'
    assert load_strategy('sku')['name']=='sku-facts-only'
    p=Plan(category='toy',identity=['粉猪'],art_direction='暖色',copy=[{'id':'a','text':'小猪'}])
    assert detail['content'] in image_prompt(req(),p,'1440x3120')
    assert 'Buyer Demand Map' not in image_prompt(req('sku'),p,'1024x1024')


def test_planning_and_copy_check_receive_same_rules(tmp_path):
    from app.services.ecommerce_generation.provider import Providers
    from app.services.ecommerce_generation.design_strategy import load_strategy
    provider=Providers(SimpleNamespace(),vision_client=object(),image_client=object())
    prompts=[]
    plan=Plan(category='toy',identity=['粉猪'],art_direction='暖色',copy=[{'id':f'a{i}','text':f'可爱{i}'} for i in range(6)])
    provider.json_call=lambda directory,prompt,images:(prompts.append(prompt) or plan.model_dump())
    provider.plan(tmp_path/'plan-call',req(),tmp_path/'source.png')
    assert len(prompts)==2
    assert all(load_strategy('detail')['content'] in p for p in prompts)


def test_capabilities_describe_automatic_rules():
    from app.config import Settings
    from app.services.ecommerce_generation.preparation import capabilities
    c=capabilities(Settings(_env_file=None,internal_access_token='test',safety_hash_secret='test'))
    assert c['design_strategies']['detail']['name']=='xinghe-ecommerce-detail-ark'
    assert 'content' not in c['design_strategies']['detail']
