import importlib
import importlib.util
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from PIL import Image
import pytest
from fastapi.testclient import TestClient


def picture(color='pink'):
    b=io.BytesIO();Image.new('RGB',(48,60),color).save(b,format='PNG');return b.getvalue()


class FakeProvider:
    calls=[]
    def plan(self,prompt,refs,request):
        self.calls.append(('plan',len(refs)))
        return {'prompt':'已按规则设计。'+request.brief,'copy':[], 'identity':['粉色小猪']}, {'total_tokens':10}
    def generate(self,prompt,refs,size,model_id):
        self.calls.append(('image',len(refs),size))
        b=io.BytesIO();Image.new('RGB',tuple(map(int,size.split('x'))),'pink').save(b,format='PNG')
        return b.getvalue(), {'total_tokens':20}
    def review(self,prompt,refs,candidate,copy):
        self.calls.append(('review',len(refs)))
        return {'passed':True,'issues':[],'summary':'替身检查'}, {'total_tokens':10}


@pytest.fixture
def client(tmp_path):
    assert importlib.util.find_spec('studio.api'), '需要独立可执行HTTP服务'
    from studio.api import create_app
    from studio.config import Settings
    FakeProvider.calls=[]
    app=create_app(tmp_path,Settings(image_key='fake',vision_key='fake'),FakeProvider)
    with TestClient(app) as c: yield c


def upload(client,color='pink'):
    r=client.post('/api/files',files={'file':('photo.png',picture(color),'image/png')})
    assert r.status_code==200,r.text
    return r.json()['id']


def prepare(client,**kw):
    data=dict(request_id='one',brief='小猪云朵创意图',template_id='creative-concept',skill_id='social-post',size='1440x1800',references=[{'file_id':upload(client),'role':'product'}],ai_plan=False)
    data.update(kw)
    return client.post('/api/jobs',json=data)


def test_prepare_never_calls_model_and_two_references_survive(client):
    ids=[upload(client),upload(client,'white')]
    payload=dict(request_id='two',brief='猪',references=[{'file_id':x,'role':'product'} for x in ids])
    r=client.post('/api/jobs',json=payload)
    assert r.status_code==200,r.text
    job=r.json();assert job['status']=='awaiting_approval'
    assert len(job['request']['references'])==2
    assert FakeProvider.calls==[]
    again=client.post('/api/jobs',json=payload)
    assert again.json()['id']==job['id']
    payload['brief']='changed'
    assert client.post('/api/jobs',json=payload).status_code==409


def test_only_explicit_approval_dispatches_once(client):
    j=prepare(client).json()
    assert client.post(f'/api/jobs/{j["id"]}/approve',json={'revision':8}).status_code==409
    assert FakeProvider.calls==[]
    r=client.post(f'/api/jobs/{j["id"]}/approve',json={'revision':j['revision']})
    assert r.status_code==200,r.text
    result=client.get('/api/jobs/'+j['id']).json()
    assert result['status']=='completed'
    assert len(result['outputs'])==1
    assert FakeProvider.calls==[('image',1,'1440x1800')]
    client.post(f'/api/jobs/{j["id"]}/approve',json={'revision':1})
    assert len(FakeProvider.calls)==1
    assert client.get(result['outputs'][0]['url']).headers['content-type']=='image/png'


def test_invalid_refs_dimensions_roles_and_uploads_are_rejected(client):
    assert prepare(client,size='999x999').status_code==422
    assert prepare(client,references=[{'file_id':'../../.env','role':'product'}]).status_code==422
    assert prepare(client,references=[{'file_id':'missing','role':'product'}]).status_code==422
    assert prepare(client,references=[{'file_id':upload(client),'role':'unknown'}]).status_code==422
    assert client.post('/api/files',files={'file':('secret.png',b'not an image','image/png')}).status_code==422
    assert client.post('/api/files',files={'file':('photo.png',picture(),'image/png')},headers={'origin':'https://evil.example'}).status_code==403


def test_revision_creates_new_job_preserves_original_and_refs(client):
    j=prepare(client).json();client.post(f'/api/jobs/{j["id"]}/approve',json={'revision':1})
    result=client.get('/api/jobs/'+j['id']).json()
    r=client.post('/api/jobs',json={**j['request'],'request_id':'edit','parent_id':j['id'],'parent_output_id':result['outputs'][0]['id'],'edit_instruction':'仅把天空改浅蓝色'})
    assert r.status_code==200,r.text
    child=r.json();assert child['id']!=j['id']
    client.post(f'/api/jobs/{child["id"]}/approve',json={'revision':1})
    assert FakeProvider.calls[-1][1]==2
    assert len(client.get('/api/jobs/'+j['id']).json()['outputs'])==1


def test_provider_failure_is_sanitized_and_does_not_retry(client):
    original=FakeProvider.generate
    def fail(*args): raise RuntimeError('sk-secret https://provider/private')
    FakeProvider.generate=fail
    try:
        j=prepare(client).json();client.post(f'/api/jobs/{j["id"]}/approve',json={'revision':1})
        response=client.get('/api/jobs/'+j['id'])
        assert response.json()['status']=='failed_or_uncertain'
        assert 'sk-secret' not in response.text and '/private' not in response.text
        assert client.post(f'/api/jobs/{j["id"]}/approve',json={'revision':1}).status_code==409
    finally: FakeProvider.generate=original


def test_review_error_keeps_generated_output(client):
    original=FakeProvider.review
    def fail(*args): raise RuntimeError('private')
    FakeProvider.review=fail
    try:
        j=prepare(client,auto_review=True).json()
        client.post(f'/api/jobs/{j["id"]}/approve',json={'revision':1})
        result=client.get('/api/jobs/'+j['id']).json()
        assert result['status']=='needs_review'
        assert len(result['outputs'])==1
        assert client.get(result['outputs'][0]['url']).status_code==200
    finally: FakeProvider.review=original


def test_accept_versioned_and_history_restores(client):
    j=prepare(client).json();client.post(f'/api/jobs/{j["id"]}/approve',json={'revision':1})
    result=client.get('/api/jobs/'+j['id']).json()
    r=client.post(f'/api/jobs/{j["id"]}/accept',json={'revision':result['revision'],'output_id':result['outputs'][0]['id']})
    assert r.status_code==200
    assert client.post(f'/api/jobs/{j["id"]}/accept',json={'revision':result['revision'],'output_id':result['outputs'][0]['id']}).status_code==409
    assert client.get('/api/jobs').json()['items'][0]['accepted_output_id']


def test_config_does_not_expose_credentials(client):
    data=client.get('/api/catalog').text
    assert 'fake' not in data
    assert 'image_key' not in data and 'vision_key' not in data


def test_history_pagination_and_recovery_include_older_jobs(client):
    store=client.app.state.store
    for i in range(85):
        j=store.create({'request_id':str(i),'brief':str(i)}, {}, 'config')
        if i==0:
            first=j['id'];store.update(first,status='queued')
    a=client.get('/api/jobs?limit=40').json()
    assert len(a['items'])==40
    assert a['next_cursor'] is not None
    b=client.get('/api/jobs',params={'limit':40,'cursor':a['next_cursor']}).json()
    assert not {x['id'] for x in a['items']} & {x['id'] for x in b['items']}
    c=client.get('/api/jobs',params={'limit':40,'cursor':b['next_cursor']}).json()
    assert len(c['items'])==5 and c['next_cursor'] is None
    assert first in {x['id'] for x in c['items']}
    store.recover();assert store.get(first)['status']=='failed_or_uncertain'

def test_delete_one_history_record_preserves_other_and_blocks_replay(client):
    first=prepare(client).json()
    second=prepare(client,request_id='two').json()
    assert client.delete('/api/jobs/'+first['id']).status_code==200
    assert client.get('/api/jobs/'+first['id']).status_code==404
    assert client.app.state.store.get(first['id'],include_deleted=True)['request']==first['request']
    assert [j['id'] for j in client.get('/api/jobs').json()['items']]==[second['id']]
    assert client.post('/api/jobs',json=first['request']).status_code==409
    assert client.post('/api/jobs/'+first['id']+'/approve',json={'revision':first['revision']}).status_code==404
    assert FakeProvider.calls==[]


def test_delete_running_job_is_rejected(client):
    job=prepare(client).json()
    client.app.state.store.update(job['id'],status='generating')
    assert client.delete('/api/jobs/'+job['id']).status_code==409
    assert client.get('/api/jobs/'+job['id']).status_code==200

def test_prompt_polish_is_text_only_and_preserves_jobs(client,monkeypatch):
    calls=[]
    def polish(self,brief):
        calls.append(brief)
        return '保留商品外观，以柔和自然光呈现。'
    monkeypatch.setattr(FakeProvider,'polish',polish,raising=False)
    response=client.post('/api/prompt/polish',json={'brief':' 帮我润色 '})
    assert response.status_code==200
    assert response.json()['prompt']=='保留商品外观，以柔和自然光呈现。'
    assert calls==['帮我润色']
    assert client.get('/api/jobs').json()['items']==[]
    assert FakeProvider.calls==[]
    assert client.post('/api/prompt/polish',json={'brief':'  '}).status_code==422
    assert client.post('/api/prompt/polish',json={'brief':'x'*3001}).status_code==422


def test_polish_error_does_not_expose_provider_details(client,monkeypatch):
    def fail(self,brief):raise RuntimeError('secret-token')
    monkeypatch.setattr(FakeProvider,'polish',fail,raising=False)
    r=client.post('/api/prompt/polish',json={'brief':'小猪海报'})
    assert r.status_code==502
    assert 'secret-token' not in r.text


def test_polish_reports_configured_inference_limit_without_retry(client,monkeypatch):
    import httpx
    from openai import RateLimitError
    calls=[]
    def fail(self,brief):
        calls.append(brief)
        raise RateLimitError('secret-token account-private',response=httpx.Response(429,request=httpx.Request('POST','https://example.com')),
                             body={'code':'SetLimitExceeded','message':'secret-token account-private'})
    monkeypatch.setattr(FakeProvider,'polish',fail,raising=False)
    r=client.post('/api/prompt/polish',json={'brief':'小猪海报'})
    assert r.status_code==429
    assert '推理限额' in r.text and '安心体验模式' in r.text
    assert 'secret-token' not in r.text and 'account-private' not in r.text
    assert calls==['小猪海报']
    assert client.get('/api/jobs').json()['items']==[]
