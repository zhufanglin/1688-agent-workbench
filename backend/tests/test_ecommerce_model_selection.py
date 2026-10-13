import pytest
from pydantic import SecretStr
from unittest.mock import patch
from test_template_library import setup
from test_image25_chat import enabled

@pytest.mark.parametrize('model,size,expected', [
 ('seedream-5-lite','2048x2048','doubao-seedream-5-0-260128'),
 ('seedream-4-5','2048x2048','doubao-seedream-4-5-251128'),
 ('seedream-4-0','1024x1024','doubao-seedream-4-0-250828'),
])
def test_model_choice_freezes_only_image_provider(setup,model,size,expected):
 client,calls,file,app=setup;enabled(app)
 app.state.settings.ark_api_key=SecretStr('fake-ark')
 response=client.post('/api/ecommerce-jobs',json={'request_id':model,'reference_file_id':file['id'],'brief':'商品主图','image_type':'main','size':size,'model_id':model,'max_iterations':3})
 assert response.status_code==202,response.text
 job=response.json()
 assert job['approval']['image_model']==expected
 assert job['approval']['vision_model']==app.state.settings.ecommerce_vision_model
 assert job['approval']['max_image_calls']==4
 queued=[]
 with patch.object(app.state.ecommerce_executor,'submit',side_effect=lambda *args:queued.append(args)):
  assert client.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).status_code==200
 settings=queued[0][-1]
 assert settings.ecommerce_image_model==expected
 assert settings.ecommerce_image_key.get_secret_value()=='fake-ark'
 assert settings.ecommerce_image_base_url==app.state.settings.ark_base_url
 assert settings.ecommerce_vision_model==app.state.settings.ecommerce_vision_model
 assert app.state.settings.ecommerce_image_model=='gpt-image-2.5'
 assert not calls

def test_unsupported_size_and_unknown_model_do_not_fallback(setup):
 client,calls,file,app=setup;enabled(app)
 for model in ('seedream-5-lite','seedream-4-5','unknown'):
  response=client.post('/api/ecommerce-jobs',json={'request_id':model,'reference_file_id':file['id'],'brief':'商品主图','image_type':'main','size':'1024x1024','model_id':model})
  assert response.status_code==422
 assert not calls

def test_chat_preserves_selected_model_size_and_approval(setup):
 from test_chat_skill_flow import conversation,send
 client,calls,file,app=setup;enabled(app)
 app.state.settings.ark_api_key=SecretStr('fake-ark')
 _,url=conversation(client)
 answer=send(client,url,'生成一张商品主图，尺寸 2048x2048。保持商品外观',[file['id']],image_model_id='seedream-5-lite')
 job=client.get('/api/ecommerce-jobs/'+answer['ecommerce_job_id']).json()
 assert job['request']['model_id']=='seedream-5-lite'
 assert job['request']['size']=='2048x2048'
 assert job['status']=='waiting_confirmation'
 assert job['approval']['max_image_calls']==4
 assert not calls

def test_missing_ark_key_does_not_use_default_credentials(setup):
 client,calls,file,app=setup;enabled(app)
 app.state.settings.ark_api_key=None
 response=client.post('/api/ecommerce-jobs',json={'request_id':'missing','reference_file_id':file['id'],'brief':'商品主图','image_type':'main','size':'1024x1024','model_id':'seedream-4-0'})
 assert response.status_code==503
 assert not calls

def test_ark_provider_uses_same_prompt_and_reference_order_without_edits_api(tmp_path):
 from types import SimpleNamespace
 from io import BytesIO
 import base64
 from PIL import Image
 from app.config import Settings
 from app.services.ecommerce_generation.provider import Providers
 calls=[]
 raw=BytesIO();Image.new('RGB',(8,8),'white').save(raw,format='PNG')
 reference=tmp_path/'source.png';reference.write_bytes(raw.getvalue())
 def generate(**kwargs):
  calls.append(kwargs)
  return SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(raw.getvalue()).decode())])
 settings=Settings(_env_file=None,internal_access_token='test',safety_hash_secret='test',ecommerce_image_provider='ark',ecommerce_image_model='doubao-seedream-4-0-250828')
 provider=Providers(settings,vision_client=object(),image_client=SimpleNamespace(images=SimpleNamespace(generate=generate)))
 result=provider.image(tmp_path/'attempt','冻结提示词',[reference,reference],'1024x1024')
 assert result.exists()
 assert calls[0]['prompt']=='冻结提示词'
 assert len(calls[0]['extra_body']['image'])==2
 assert calls[0]['model']=='doubao-seedream-4-0-250828'
 assert calls[0]['extra_body']['sequential_image_generation']=='disabled'
 assert 'quality' not in calls[0] and 'n' not in calls[0]
