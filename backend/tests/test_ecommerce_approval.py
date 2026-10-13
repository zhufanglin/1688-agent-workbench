from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import hashlib

import pytest
from PIL import Image
from fastapi.testclient import TestClient
from app.main import create_app
from app.config import Settings
from app.services.session_service import COOKIE_NAME, create_session_cookie


@pytest.fixture
def env(tmp_path, monkeypatch):
    import app.api.ecommerce_jobs as api
    calls=[]
    constructions=[]
    class Provider:
        def __init__(self, settings):
            constructions.append(1);self.settings=settings
        def plan(self, directory, request, source):
            calls.append((source.read_bytes(), self.settings.ecommerce_image_model, request.size))
            raise ValueError('fake provider stops before image output')
        def close(self): pass
    monkeypatch.setattr(api, 'Providers', Provider)
    settings=Settings(_env_file=None,database_url=f'sqlite:///{tmp_path}/test.db',storage_dir=tmp_path/'storage',
        frontend_dist_dir=tmp_path/'dist',internal_access_token='test-only',safety_hash_secret='test-only',
        ecommerce_generation_enabled=True,ecommerce_image_key='test-image',ecommerce_vision_key='test-vision')
    app=create_app(settings)
    app.state.test_provider_constructions=constructions
    with TestClient(app) as client:
        client.post('/api/session',json={'access_token':'test-only'})
        b=BytesIO();Image.new('RGB',(100,100),'white').save(b,format='PNG')
        raw=b.getvalue()
        f=client.post('/api/files',files={'file':('source.png',raw,'image/png')}).json()
        data={'request_id':'approval','reference_file_id':f['id'],'brief':'商品主图','image_type':'main','size':'1024x1024'}
        yield client, app, settings, data, calls, raw


def test_pending_creation_and_reads_never_execute_and_duplicate_approval_dispatches_once(env):
    c,app,s,data,calls,raw=env
    result=c.post('/api/ecommerce-jobs',json=data)
    assert result.status_code==202
    job=result.json();ident=job['id']
    assert job['status']=='waiting_confirmation' and calls==[]
    assert job['approval']['reference_sha256']==hashlib.sha256(raw).hexdigest()
    assert job['approval']['max_image_calls']==3
    assert job['approval']['size']=='1024x1024'
    assert job['approval']['design_strategy']['name']=='xinghe-ecommerce-creative-image-ark'
    assert c.get('/api/ecommerce-jobs/by-request/approval').json()['id']==ident
    assert c.get('/api/ecommerce-jobs/'+ident).json()['status']=='waiting_confirmation'
    assert c.post('/api/ecommerce-jobs',json=data).json()['id']==ident
    assert c.post('/api/ecommerce-jobs',json={**data,'brief':'changed'}).status_code==409
    assert calls==[]
    assert app.state.test_provider_constructions==[]
    with ThreadPoolExecutor(4) as pool:
        statuses=list(pool.map(lambda _:c.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':1}).status_code,range(4)))
    assert statuses==[200]*4
    app.state.ecommerce_executor.shutdown(wait=True)
    assert calls==[(raw,s.ecommerce_image_model,'1024x1024')]
    saved=app.state.ecommerce_store.get(ident)
    assert saved['design_strategy']==job['approval']['design_strategy']
    assert (app.state.ecommerce_store.directory(ident)/'design-strategy.json').is_file()
    assert c.post('/api/ecommerce-jobs/'+ident+'/reject',json={'version':1}).status_code==409
    app.state.ecommerce_store.recover()
    assert c.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':1}).status_code==200
    assert len(calls)==1


@pytest.mark.parametrize('change,want', [('version',409),('expired',410),('model',409),('endpoint',409),('disabled',503),('key',503),('reference',409),('reject',409)])
def test_approval_fails_closed_without_provider_calls(env,change,want):
    c,app,s,data,calls,raw=env
    job=c.post('/api/ecommerce-jobs',json=data).json();ident=job['id'];version=1
    if change=='version':version=2
    if change=='expired':app.state.ecommerce_store.update(ident,approval={**job['approval'],'expires_at':'2000-01-01T00:00:00+00:00'})
    if change=='model':s.ecommerce_vision_model='changed'
    if change=='endpoint':s.ecommerce_image_base_url='https://changed.invalid/v1'
    if change=='disabled':s.ecommerce_generation_enabled=False
    if change=='key':s.ecommerce_image_key=None
    if change=='reference':next((s.storage_dir/'files').rglob('*.png')).write_bytes(raw+b'changed')
    if change=='reject':
        assert c.post('/api/ecommerce-jobs/'+ident+'/reject',json={'version':1}).json()['status']=='rejected'
        assert c.post('/api/ecommerce-jobs/'+ident+'/reject',json={'version':1}).status_code==200
    assert c.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':version}).status_code==want
    if change=='expired':
        assert c.get('/api/ecommerce-jobs/'+ident).json()['status']=='expired'
        assert c.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':1}).status_code==410
    assert calls==[]


def test_owner_validation_revision_and_size(env):
    c,app,s,data,calls,raw=env
    cap=c.get('/api/ecommerce-jobs/capabilities').json()
    assert cap['approval_available'] and not cap['execution_ready']
    assert c.post('/api/ecommerce-jobs',json={**data,'size':'1440x3120'}).status_code==422
    assert c.post('/api/ecommerce-jobs',json={**data,'configuration_revision':'old'}).status_code==422
    assert c.post('/api/ecommerce-jobs',json={**data,'conversation_id':'missing'}).status_code==404
    job=c.post('/api/ecommerce-jobs',json=data).json()
    c.cookies.clear();c.cookies.set(COOKIE_NAME,create_session_cookie(s,'other'))
    for suffix in ['/approve','/reject']:
        assert c.post('/api/ecommerce-jobs/'+job['id']+suffix,json={'version':1}).status_code==404
    assert c.get('/api/ecommerce-jobs/by-request/approval').status_code==404
    assert calls==[]


def test_approval_snapshots_source_and_configuration_before_executor_runs(env):
    from threading import Event
    c,app,s,data,calls,raw=env
    gate=Event();app.state.ecommerce_executor.submit(gate.wait)
    try:
        job=c.post('/api/ecommerce-jobs',json=data).json()
        assert c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).status_code==200
        original_model=s.ecommerce_image_model
        next((s.storage_dir/'files').rglob('*.png')).write_bytes(b'changed')
        s.ecommerce_image_model='changed'
    finally:gate.set()
    app.state.ecommerce_executor.shutdown(wait=True)
    assert calls==[(raw,original_model,'1024x1024')]


def test_truncated_pixels_rejected_at_creation(env):
    c,app,s,data,calls,raw=env
    b=BytesIO();Image.new('RGB',(100,100),'white').save(b,format='JPEG')
    f=c.post('/api/files',files={'file':('bad.jpg',b.getvalue()[:-40],'image/jpeg')}).json()
    assert c.post('/api/ecommerce-jobs',json={**data,'reference_file_id':f['id']}).status_code==422
    assert calls==[]


@pytest.mark.parametrize('setting', ['ecommerce_generation_enabled','ecommerce_image_key','ecommerce_vision_key'])
def test_creation_requires_enabled_and_both_keys(env,setting):
    c,app,s,data,calls,raw=env
    setattr(s,setting,False if setting.endswith('enabled') else None)
    assert c.post('/api/ecommerce-jobs',json=data).status_code==503
    assert c.get('/api/ecommerce-jobs/by-request/approval').status_code==404
    assert calls==[]


def test_restart_never_replays_approved_queue_and_retains_pending(env):
    from threading import Event
    c,app,s,data,calls,raw=env
    gate=Event();app.state.ecommerce_executor.submit(gate.wait)
    try:
        pending=c.post('/api/ecommerce-jobs',json={**data,'request_id':'pending'}).json()
        job=c.post('/api/ecommerce-jobs',json=data).json()
        c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1})
        app.state.ecommerce_store.recover()
        assert c.get('/api/ecommerce-jobs/'+job['id']).json()['status']=='interrupted'
        assert c.get('/api/ecommerce-jobs/'+pending['id']).json()['status']=='waiting_confirmation'
        assert c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).status_code==200
    finally:gate.set()
    app.state.ecommerce_executor.shutdown(wait=True)
    assert calls==[]


def test_failed_submission_is_not_retried(env):
    c,app,s,data,calls,raw=env
    job=c.post('/api/ecommerce-jobs',json=data).json()
    app.state.ecommerce_executor.shutdown(wait=True)
    assert c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).json()['status']=='failed_or_uncertain'
    assert c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).json()['status']=='failed_or_uncertain'
    assert calls==[]


def test_zero_iteration_summary_and_non_secret_revision(env):
    c,app,s,data,calls,raw=env
    cap=c.get('/api/ecommerce-jobs/capabilities').json()
    job=c.post('/api/ecommerce-jobs',json={**data,'max_iterations':0,'configuration_revision':cap['model']['configuration_revision']}).json()
    assert job['approval']['max_image_calls']==1
    assert job['approval']['planning_calls']==2 and job['approval']['max_review_calls']==1
    assert job['approval']['manual_acceptance_required']
    assert job['approval']['configuration_revision']==cap['model']['configuration_revision']
    preparation=c.post('/api/ecommerce-jobs/prepare',json={'brief':'商品主图','image_type':'main','size':'1024x1024',
        'references':[{'file_id':data['reference_file_id'],'role':'product'}]}).json()
    assert preparation['model']['configuration_revision']==cap['model']['configuration_revision']
    assert s.ecommerce_image_base_url not in str(job) and 'test-image' not in str(job)
    s.ecommerce_vision_model='other'
    assert c.get('/api/ecommerce-jobs/capabilities').json()['model']['configuration_revision']!=cap['model']['configuration_revision']
