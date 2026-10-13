import pytest
from test_template_library import setup

def conversation(client):
    cid=client.post('/api/conversations',json={'title':'Skill闭环','model_mode':'manual-glm'}).json()['id']
    return cid,f'/api/conversations/{cid}/agent/messages'

def send(client,url,text,files=(),**extra):
    response=client.post(url,json={'content':text,'file_ids':list(files),'model_mode':'manual-glm',**extra})
    assert response.status_code==200,response.text
    return response.json()['assistant']['content']

@pytest.mark.parametrize('phrase,skill',[
    ('做一张白底商品主图','xinghe-ecommerce-creative-image-ark'),
    ('做一张保温杯详情长图','xinghe-ecommerce-detail-ark'),
    ('制作一张跨境详情图','xinghe-crossborder-detail-3-ark'),
    ('制作一张亚马逊A+首屏','xinghe-amazon-visual-suite-ark'),
    ('做一张真人试穿图','xinghe-model-image-generation-ark'),
    ('做一张生活场景图','xinghe-scene-image-generator-ark'),
    ('给商品换背景','xinghe-wanneng-shengtu-3-0-ark'),
])
def test_chat_selects_project_skill_and_requires_human_approval(setup,phrase,skill):
    client,calls,file,app=setup
    _,url=conversation(client)
    answer=send(client,url,phrase+'，商品名称：测试水杯',[file['id']])
    assert answer.get('native_job_id'),answer
    job=client.get('/api/template-jobs/'+answer['native_job_id']).json()
    assert job['provenance']['name']==skill
    assert job['confirmation']['status']=='pending'
    assert not calls

def test_missing_name_continues_uploaded_product_and_original_skill(setup):
    client,calls,file,app=setup
    cid,url=conversation(client)
    answer=send(client,url,'帮我做一张白底商品主图',[file['id']])
    assert answer.get('visual_missing_fields')==['商品名称'],answer
    assert not answer.get('native_job_id')
    answer=send(client,url,'商品名称：测试保温杯')
    job=client.get('/api/template-jobs/'+answer['native_job_id']).json()
    assert job['product_name']=='测试保温杯' and job['reference_file_id']==file['id']
    assert job['provenance']['name']=='xinghe-ecommerce-creative-image-ark'
    assert not calls

def test_ambiguous_request_has_human_readable_options_and_no_fake_long_image_promise(setup):
    client,calls,file,app=setup
    _,url=conversation(client)
    answer=send(client,url,'帮我创建一张商品图片',[file['id']])
    assert len(answer.get('visual_skill_options',[]))==8,answer
    assert not answer.get('native_job_id')
    assert not calls

def test_chosen_size_reaches_approval_and_image_execution(setup):
    client,calls,file,app=setup
    cid,url=conversation(client)
    answer=send(client,url,'做一张白底商品主图，商品名称：测试水杯',[file['id']],image_sizes={'main_images':'2304x1728'})
    job=client.get('/api/template-jobs/'+answer['native_job_id']).json()
    assert job['size']=='2304x1728'
    assert not calls
    confirmation=job['confirmation']
    assert client.post(f"/api/confirmations/{confirmation['id']}/approve",json={'version':confirmation['version'],'idempotency_key':'skill-flow-approve'}).status_code==200
    assert client.post(f"/api/template-jobs/{job['id']}/run").status_code==202
    result=client.get(f"/api/template-jobs/{job['id']}").json()
    assert result['status']=='completed' and len(calls)==1
    assert calls[0]['size']=='2304x1728'
    assert client.get(result['images'][0]['file_url']).status_code==200
    assert client.post(f"/api/template-jobs/{job['id']}/run").status_code==202
    assert len(calls)==1
    messages=client.get('/api/conversations/'+cid).json()['messages']
    assert any(m['content'].get('native_job_id')==job['id'] for m in messages)

def test_remix_preserves_product_and_style_roles_across_missing_reference(setup):
    from io import BytesIO
    from PIL import Image
    client,calls,file,app=setup
    _,url=conversation(client)
    first=send(client,url,'做一张参考图二创，商品名称：测试水杯',[file['id']])
    assert first.get('reference_role_request') and not calls
    buffer=BytesIO(); Image.new('RGB',(64,64),'blue').save(buffer,format='PNG')
    other=client.post('/api/files',files={'file':('style.png',buffer.getvalue(),'image/png')}).json()
    answer=send(client,url,'商品图：1，风格图：2',[other['id']])
    assert answer.get('native_job_id'),answer
    job=client.get('/api/template-jobs/'+answer['native_job_id']).json()
    assert job['provenance']['name']=='xinghe-reference-image-remix-3-ark'
    assert job['reference_roles']==[{'role':'product','file_id':file['id']},{'role':'style','file_id':other['id']}]
    assert not calls

def test_missing_photo_keeps_size_and_request_until_upload(setup):
    client,calls,file,app=setup
    _,url=conversation(client)
    first=send(client,url,'做一张白底商品主图，商品名称：测试水杯',image_sizes={'main_images':'2304x1728'})
    assert first.get('detail_image_request')
    answer=send(client,url,'商品图：1',[file['id']])
    job=client.get('/api/template-jobs/'+answer['native_job_id']).json()
    assert job['size']=='2304x1728' and job['product_name']=='测试水杯'
    assert not calls

def test_remix_name_followup_keeps_both_already_assigned_references(setup):
    from io import BytesIO
    from PIL import Image
    client,calls,file,app=setup
    _,url=conversation(client)
    first=send(client,url,'做一张参考图二创',[file['id']])
    assert first.get('reference_role_request')
    buffer=BytesIO();Image.new('RGB',(64,64),'green').save(buffer,format='PNG')
    style=client.post('/api/files',files={'file':('style.png',buffer.getvalue(),'image/png')}).json()
    second=send(client,url,'商品图：1，风格图：2',[style['id']])
    assert second.get('visual_information_request')
    answer=send(client,url,'商品名称：测试杯')
    assert answer.get('native_job_id'),answer
    job=client.get('/api/template-jobs/'+answer['native_job_id']).json()
    assert job['reference_roles']==[{'role':'product','file_id':file['id']},{'role':'style','file_id':style['id']}]
    assert not calls

def test_empty_name_cannot_capture_next_field_as_product_name(setup):
    client,calls,file,app=setup
    _,url=conversation(client)
    answer=send(client,url,'制作一张商品详情图\n商品名称：\n商品类型：女装',[file['id']])
    assert answer.get('visual_information_request') and not answer.get('native_job_id'),answer
    assert not calls
