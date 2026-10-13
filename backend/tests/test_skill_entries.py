import pytest
from app.services.visual_skill_profiles import load_profile,PROFILE_RESOURCES
from app.services.template_selection import select_template
from test_template_library import setup
from io import BytesIO
from PIL import Image

def png_bytes():
    buffer=BytesIO();Image.new("RGB",(64,64),"red").save(buffer,format="PNG");return buffer.getvalue()
from app.domain.models import Task,StoredFile,User

def test_eight_profiles_load_distinct_real_resources():
    assert len(PROFILE_RESOURCES)==8
    profiles=[load_profile(name) for name in PROFILE_RESOURCES]
    assert len({p.content_sha256 for p in profiles})==8
    assert all(len(p.content)>200 for p in profiles)
    with pytest.raises(LookupError):load_profile('../other')

@pytest.mark.parametrize('text,id', [('做女装模特试穿图','model-white-preview'),('做户外场景图','scene-preview'),
    ('做参考图二创','reference-remix-preview'),('做亚马逊A+图','amazon-aplus-preview'),
    ('做跨境详情图','crossborder-preview'),('帮我换背景','background-edit-preview'),
    ('做美妆详情长图','detail-beauty'),('做食品详情长图','detail-food'),('做家电详情长图','detail-appliance')])
def test_specialist_routes_before_generic_detail(text,id):
    assert select_template(text)['id']==id

def test_remix_requires_style_and_ownership_before_approval(setup):
    client,calls,file,app=setup
    body={'template_id':'reference-remix-preview','product_name':'商品','reference_file_id':file['id'],'request_id':'remix-test'}
    assert client.post('/api/template-jobs',json=body).status_code==422
    assert client.post('/api/template-jobs',json={**body,'style_file_id':'missing'}).status_code==404
    assert not calls

def test_remix_image_order_roles_and_single_paid_request(setup):
    client,calls,file,app=setup
    style=client.post('/api/files',files={'file':('style.png',png_bytes(),'image/png')}).json()
    body={'template_id':'reference-remix-preview','product_name':'商品','reference_file_id':file['id'],
          'style_file_id':style['id'],'request_id':'remix-valid'}
    response=client.post('/api/template-jobs',json=body)
    assert response.status_code==201,response.text
    job=response.json()
    assert job['reference_roles']==[{'role':'product','file_id':file['id']},{'role':'style','file_id':style['id']}]
    assert job['provenance']['name']=='xinghe-reference-image-remix-3-ark'
    assert not calls
    confirmation=job['confirmation']
    client.post(f"/api/confirmations/{confirmation['id']}/approve",json={'version':confirmation['version'],'idempotency_key':'remix-approve'})
    url=f"/api/template-jobs/{job['id']}/run"
    assert client.post(url).status_code==202
    assert len(calls)==1 and len(calls[0]['extra_body']['image'])==2
    assert 'Image 1: primary product' in calls[0]['prompt'] and 'Image 2: lighting' in calls[0]['prompt']
    client.post(url)
    assert len(calls)==1

def test_foreign_and_duplicate_reference_roles_rejected(setup):
    client,calls,file,app=setup
    style=client.post('/api/files',files={'file':('style.png',png_bytes(),'image/png')}).json()
    body={'template_id':'reference-remix-preview','product_name':'商品','reference_file_id':file['id'],'request_id':'bad-role-test'}
    assert client.post('/api/template-jobs',json={**body,'style_file_id':file['id']}).status_code==422
    with app.state.session_factory() as session:
        session.add(User(id='other',display_name='other'));session.flush()
        session.get(StoredFile,style['id']).user_id='other';session.commit()
    assert client.post('/api/template-jobs',json={**body,'style_file_id':style['id']}).status_code==404
    assert not calls

def test_chat_asks_roles_and_uses_product_selected_by_user(setup):
    client,calls,file,app=setup
    second=client.post('/api/files',files={'file':('product.png',png_bytes(),'image/png')}).json()
    cid=client.post('/api/conversations',json={'title':'二创','model_mode':'manual-glm'}).json()['id']
    url=f'/api/conversations/{cid}/agent/messages'
    answer=client.post(url,json={'content':'做参考图二创','model_mode':'manual-glm','file_ids':[file['id'],second['id']]}).json()['assistant']['content']
    assert answer['reference_role_request'] and not answer.get('native_job_id')
    answer=client.post(url,json={'content':'商品图：2，风格图：1，商品名称：测试商品','model_mode':'manual-glm'}).json()['assistant']['content']
    job=client.get('/api/template-jobs/'+answer['native_job_id']).json()
    assert job['reference_file_id']==second['id']
    assert job['reference_roles'][1]=={'role':'style','file_id':file['id']}
    assert not calls

def test_missing_style_can_be_uploaded_in_next_turn(setup):
    client,calls,file,app=setup
    cid=client.post('/api/conversations',json={'title':'续传','model_mode':'manual-glm'}).json()['id']
    url=f'/api/conversations/{cid}/agent/messages'
    answer=client.post(url,json={'content':'做参考图二创','model_mode':'manual-glm','file_ids':[file['id']]}).json()['assistant']['content']
    assert answer['reference_role_request']
    style=client.post('/api/files',files={'file':('style.png',png_bytes(),'image/png')}).json()
    answer=client.post(url,json={'content':'商品图：1，风格图：2，商品名称：测试商品','model_mode':'manual-glm','file_ids':[style['id']]}).json()['assistant']['content']
    assert answer['native_job_id'] and not calls

@pytest.mark.parametrize('request_text', [
    '生成21张亚马逊A+整套图',
    '制作整套亚马逊A+套图',
])
def test_full_suite_request_is_not_silently_reduced_to_preview(setup, request_text):
    client,calls,file,app=setup
    cid=client.post('/api/conversations',json={'title':'全套','model_mode':'manual-glm'}).json()['id']
    answer=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':request_text,'model_mode':'manual-glm','file_ids':[file['id']]}).json()['assistant']['content']
    assert '尚未接通' in answer['text'] and not answer.get('native_job_id') and not calls
