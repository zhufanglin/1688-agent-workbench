import pytest
from pydantic import SecretStr
from test_template_library import setup
from test_chat_skill_flow import conversation, send
from app.services.image25_chat import requested


def enabled(app):
 app.state.settings.ecommerce_generation_enabled=True
 app.state.settings.ecommerce_image_key=SecretStr('fake-image')
 app.state.settings.ecommerce_vision_key=SecretStr('fake-vision')


def test_one_sentence_with_photo_creates_image25_job_without_required_name(setup):
 client,calls,file,app=setup;enabled(app)
 cid,url=conversation(client)
 answer=send(client,url,'帮我做一张商品主图，清爽一点',[file['id']])
 assert answer.get('ecommerce_job_id'),answer
 job=client.get('/api/ecommerce-jobs/'+answer['ecommerce_job_id']).json()
 assert job['approval']['image_model']=='gpt-image-2.5'
 assert job['status']=='waiting_confirmation'
 assert job['request']['reference_file_id']==file['id']
 assert job['request']['conversation_id']==cid
 assert job['request']['max_iterations']==3
 assert job['approval']['max_image_calls']==4
 assert not answer.get('visual_missing_fields')
 assert not calls
 # Approval dispatch is tested with a recording executor; never constructs a real provider.
 queued=[]
 from unittest.mock import patch
 with patch.object(app.state.ecommerce_executor,'submit',side_effect=lambda *args:queued.append(args)):
  endpoint='/api/ecommerce-jobs/'+job['id']+'/approve'
  assert client.post(endpoint,json={'version':1}).status_code==200
  assert client.post(endpoint,json={'version':1}).status_code==200
 assert len(queued)==1
 assert queued[0][-1].ecommerce_image_model=='gpt-image-2.5'
 assert not calls


def test_no_photo_is_optional_concept_not_missing_information_form(setup):
 client,calls,file,app=setup;enabled(app)
 _,url=conversation(client)
 answer=send(client,url,'生成一张红色水杯商品图')
 job=client.get('/api/ecommerce-jobs/'+answer['ecommerce_job_id']).json()
 assert job['request']['generation_mode']=='text'
 assert job['request']['reference_file_id'] is None
 assert '概念' in answer['text']
 assert not calls


def test_reference_never_comes_from_another_conversation(setup):
 client,calls,file,app=setup;enabled(app)
 _,first=conversation(client);send(client,first,'生成一张商品图',[file['id']])
 _,second=conversation(client);answer=send(client,second,'生成一张商品图')
 job=client.get('/api/ecommerce-jobs/'+answer['ecommerce_job_id']).json()
 assert job['request']['generation_mode']=='text'


def test_unready_image25_never_falls_back_to_seedream(setup):
 client,calls,file,app=setup;enabled(app);app.state.settings.ecommerce_image_key=None
 _,url=conversation(client)
 answer=send(client,url,'生成一张商品图',[file['id']])
 assert '未切换' in answer['text']
 assert not answer.get('native_job_id') and not calls


@pytest.mark.parametrize('text',['怎么生成商品图','不要生成商品图','取消生图','今天天气很好'])
def test_discussion_or_cancellation_is_not_generation(text):assert not requested(text)


@pytest.mark.parametrize('style,size,kind', [('完整电商详情长图','1440x3120','detail'),('生活场景商品图','1024x1024','main'),('商品主图','1024x1024','main')])
def test_selected_chat_style_reaches_correct_engine_format(setup,style,size,kind):
 client,calls,file,app=setup;enabled(app)
 _,url=conversation(client)
 answer=send(client,url,f'生成一张{style}，尺寸 {size}。\n我的要求：清爽一点',[file['id']])
 assert answer.get('ecommerce_job_id'),answer
 job=client.get('/api/ecommerce-jobs/'+answer['ecommerce_job_id']).json()
 assert job['request']['image_type']==kind and job['request']['size']==size
 assert job['request']['max_iterations']==3 and not calls
