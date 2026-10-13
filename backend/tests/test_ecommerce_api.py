from io import BytesIO
from PIL import Image
from fastapi.testclient import TestClient
from app.main import create_app
from app.config import Settings
from app.services.session_service import create_session_cookie, COOKIE_NAME


def test_authenticated_upload_jobs_idempotency_and_owner_boundary(tmp_path,monkeypatch):
    import app.api.ecommerce_jobs as api
    calls=[]
    monkeypatch.setattr(api,'execute_job',lambda app,ident,path,settings:calls.append(ident))
    settings=Settings(_env_file=None,database_url=f'sqlite:///{tmp_path}/test.db',storage_dir=tmp_path/'storage',
        frontend_dist_dir=tmp_path/'dist',internal_access_token='test-only',safety_hash_secret='test-only',
        ecommerce_generation_enabled=True,ecommerce_image_key='test-image',ecommerce_vision_key='test-vision')
    with TestClient(create_app(settings)) as client:
        assert client.post('/api/ecommerce-jobs',json={}).status_code==401
        client.post('/api/session',json={'access_token':'test-only'})
        assert client.get('/api/ecommerce-jobs/configuration').json()['ready']
        b=BytesIO();Image.new('RGB',(100,100),'white').save(b,format='PNG')
        f=client.post('/api/files',files={'file':('source.png',b.getvalue(),'image/png')}).json()
        data={'request_id':'abc','reference_file_id':f['id'],'brief':'月饼详情','image_type':'detail'}
        response=client.post('/api/ecommerce-jobs',json=data)
        assert response.status_code==202
        ident=response.json()['id']
        assert response.json()['status']=='waiting_confirmation'
        assert calls==[]
        assert client.post('/api/ecommerce-jobs',json=data).json()['id']==ident
        assert client.post('/api/ecommerce-jobs',json={**data,'brief':'different'}).status_code==409
        assert client.post('/api/ecommerce-jobs',json={**data,'image_type':'sku'}).status_code==422
        assert 'test-image' not in response.text and 'test-vision' not in response.text
        assert client.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':1}).status_code==200
        client.cookies.clear()
        client.cookies.set(COOKIE_NAME,create_session_cookie(settings,'someone-else'))
        assert client.get('/api/ecommerce-jobs/'+ident).status_code==404
        assert client.post('/api/ecommerce-jobs',json={**data,'request_id':'other'}).status_code==404
    assert calls==[ident]

