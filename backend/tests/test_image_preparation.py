"""Preparation must never submit an image job or call a provider."""
from io import BytesIO

import pytest
from PIL import Image
from fastapi.testclient import TestClient
from app.main import create_app
from app.config import Settings
from app.services.session_service import create_session_cookie, COOKIE_NAME


@pytest.fixture
def setup(tmp_path, monkeypatch):
    import app.api.ecommerce_jobs as api
    def forbidden(*args, **kwargs):
        raise AssertionError('preparation dispatched a paid job')
    monkeypatch.setattr(api, 'execute_job', forbidden)
    settings = Settings(_env_file=None, database_url=f'sqlite:///{tmp_path}/test.db',
        storage_dir=tmp_path/'storage', frontend_dist_dir=tmp_path/'dist',
        internal_access_token='test-only', safety_hash_secret='test-only')
    with TestClient(create_app(settings)) as client:
        yield client, settings


def uploaded(client):
    client.post('/api/session', json={'access_token':'test-only'})
    b = BytesIO()
    Image.new('RGB', (50, 50), 'white').save(b, format='PNG')
    return client.post('/api/files', files={'file':('cup.png',b.getvalue(),'image/png')}).json()['id']


def payload(file_id):
    return {'brief':'制作杯子主图', 'image_type':'main', 'size':'1024x1024',
            'references':[{'file_id':file_id, 'role':'product'}]}


def test_catalog_is_authenticated_and_not_a_claim_of_live_verification(setup):
    client, _ = setup
    assert client.get('/api/ecommerce-jobs/capabilities').status_code == 401
    uploaded(client)
    r = client.get('/api/ecommerce-jobs/capabilities')
    assert r.status_code == 200, r.text
    data = r.json()
    assert data['model']['request_model'] == 'gpt-image-2.5'
    assert data['model']['verification'] == 'unchecked'
    assert data['execution_ready'] is False
    assert data['types']['main']['sizes'] == ['1024x1024']
    assert 'test-only' not in r.text


def test_preparation_returns_parameters_without_creating_job(setup):
    client, _ = setup
    file_id = uploaded(client)
    data = client.post('/api/ecommerce-jobs/prepare', json=payload(file_id)).json()
    assert data['valid'] is True, data
    assert data['execution_ready'] is False
    assert data['normalized']['size'] == '1024x1024'
    assert data['normalized']['references'] == [{'file_id':file_id,'role':'product'}]
    assert data['normalized']['image_type'] == 'main'
    assert 'job_id' not in data
    with client.app.state.ecommerce_store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 0


def test_unsupported_size_role_and_missing_sku_are_not_silently_changed(setup):
    client, _ = setup
    file_id = uploaded(client)
    original = {**payload(file_id), 'size':'2048x2048', 'image_type':'sku',
                'references':[{'file_id':file_id,'role':'style'}]}
    r = client.post('/api/ecommerce-jobs/prepare', json=original)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data['valid'] is False
    assert {'unsupported_size','unsupported_reference_role','product_required','sku_label_required'} <= {i['code'] for i in data['issues']}
    assert data['normalized']['size'] == '2048x2048'
    assert data['normalized']['references'][0]['role'] == 'style'
    assert not any(i['field'] in {'price','manufacturer','weight'} for i in data['issues'])


def test_preparation_refuses_cross_user_and_arbitrary_paths(setup):
    client, settings = setup
    file_id = uploaded(client)
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, create_session_cookie(settings,'another-user'))
    assert client.post('/api/ecommerce-jobs/prepare',json=payload(file_id)).status_code == 404
    assert client.post('/api/ecommerce-jobs/prepare',json={**payload(file_id),'path':'C:/private.png'}).status_code == 422


def test_preparation_is_task_specific_and_checks_only_current_inputs(setup):
    client, _ = setup
    uploaded(client)
    data = client.post('/api/ecommerce-jobs/prepare',json={
        'brief':'', 'image_type':'detail', 'size':'1440x3120', 'references':[]}).json()
    assert {i['code'] for i in data['issues']} == {'brief_required','product_required'}
    assert 'normalized' in data and not data['valid']


def test_model_whitelist_and_multiple_product_references_fail_closed(setup):
    client, _ = setup
    file_id = uploaded(client)
    data = client.post('/api/ecommerce-jobs/prepare',json={**payload(file_id),
        'model_id':'arbitrary-provider', 'references':[{'file_id':file_id,'role':'product'}]*2}).json()
    assert {'model_unavailable','duplicate_reference','too_many_product_references'} <= {i['code'] for i in data['issues']}


def test_truncated_jpeg_is_not_marked_ready_for_generation(setup):
    client, _ = setup
    client.post('/api/session', json={'access_token':'test-only'})
    b = BytesIO()
    Image.new('RGB', (50, 50), 'white').save(b, format='JPEG')
    data = b.getvalue()[:-10]
    response = client.post('/api/files', files={'file':('broken.jpg',data,'image/jpeg')})
    assert response.status_code == 201, response.text
    assert client.post('/api/ecommerce-jobs/prepare',json=payload(response.json()['id'])).status_code == 422
