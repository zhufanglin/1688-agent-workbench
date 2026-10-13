import base64
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app


def png_bytes():
    buffer = BytesIO()
    Image.new('RGB', (64, 64), 'white').save(buffer, format='PNG')
    return buffer.getvalue()


@pytest.fixture
def setup(tmp_path):
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id='test-response', data=[SimpleNamespace(b64_json=base64.b64encode(png_bytes()).decode())], usage={'generated_images': 1})
    settings = Settings(_env_file=None, database_url=f'sqlite:///{tmp_path / "test.db"}', storage_dir=tmp_path/'storage', frontend_dist_dir=tmp_path/'dist', internal_access_token='test-only', safety_hash_secret='test-only', ark_api_key=None)
    app = create_app(settings, image_client=SimpleNamespace(images=SimpleNamespace(generate=generate)))
    with TestClient(app) as client:
        assert client.post('/api/session', json={'access_token':'test-only'}).status_code == 200
        file = client.post('/api/files', files={'file':('source.png',png_bytes(),'image/png')}).json()
        yield client, calls, file, app


def payload(file, **changes):
    return {'template_id':'studio-white', 'product_name':'保温杯', 'selling_points':'杯身光滑', 'reference_file_id':file['id'], 'request_id':'test-prepare-1', **changes}


def test_catalog_has_six_honest_templates(setup):
    client, calls, _, _ = setup
    response = client.get('/api/templates')
    assert response.status_code == 200
    catalog = response.json()
    assert len(catalog['templates']) == 18
    assert {t['category'] for t in catalog['templates']} == {'main','scene','creative','detail','model','remix','crossborder','edit'}
    assert all(t['validation_status']=='pending' and t['example'] is None for t in catalog['templates'])
    assert len(catalog['skill_mapping']) == 8
    assert calls == []


def test_prepare_is_idempotent_and_requires_explicit_approval(setup):
    client, calls, file, _ = setup
    response = client.post('/api/template-jobs', json=payload(file))
    assert response.status_code == 201
    job = response.json()
    assert job['status'] == 'waiting_confirmation'
    assert job['confirmation']['status'] == 'pending'
    assert job['provenance']['content_sha256']
    assert client.post('/api/template-jobs', json=payload(file)).json()['id'] == job['id']
    assert client.post('/api/template-jobs', json=payload(file, selling_points='变更')).status_code == 409
    assert client.post(f"/api/template-jobs/{job['id']}/run").status_code == 409
    assert calls == []


def test_approved_single_image_is_downloadable_and_never_replayed(setup):
    client, calls, file, _ = setup
    job = client.post('/api/template-jobs', json=payload(file)).json()
    confirmation = job['confirmation']
    approved = client.post(f"/api/confirmations/{confirmation['id']}/approve", json={'version':confirmation['version'],'idempotency_key':'approve-test-1'})
    assert approved.status_code == 200
    assert client.post(f"/api/template-jobs/{job['id']}/run").status_code == 202
    result = client.get(f"/api/template-jobs/{job['id']}").json()
    assert result['status'] == 'completed'
    assert len(calls) == 1 and calls[0]['n'] == 1
    assert calls[0]['extra_body']['image'][0].startswith('data:image/png;base64,')
    assert result['images'][0]['review_status'] == 'pending'
    assert client.get(result['images'][0]['file_url']).content == png_bytes()
    assert result['actual_cost_cny'] is None
    assert client.post(f"/api/template-jobs/{job['id']}/run").status_code == 202
    assert len(calls) == 1


def test_reject_missing_reference_and_unknown_template(setup):
    client, calls, file, _ = setup
    assert client.post('/api/template-jobs', json=payload(file, reference_file_id='absent')).status_code == 404
    assert client.post('/api/template-jobs', json=payload(file, template_id='../other')).status_code == 404
    bad = client.post('/api/files', files={'file':('notes.csv',b'name,value\nitem,1','text/csv')}).json()
    assert client.post('/api/template-jobs', json=payload(bad)).status_code == 422
    assert calls == []


def test_other_user_cannot_read_or_run_job(setup):
    client, calls, file, app = setup
    from app.domain.models import User
    from app.services.session_service import COOKIE_NAME, create_session_cookie
    job = client.post('/api/template-jobs', json=payload(file)).json()
    with app.state.session_factory() as session:
        session.add(User(id='other', display_name='Other'))
        session.commit()
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, create_session_cookie(app.state.settings, 'other'))
    assert client.get(f"/api/template-jobs/{job['id']}").status_code == 404
    assert client.post(f"/api/template-jobs/{job['id']}/run").status_code == 404
    assert client.post('/api/template-jobs', json=payload(file,request_id='other-request')).status_code == 404
    assert calls == []


def test_provider_failure_is_not_replayed_and_never_exposes_error_text(setup):
    client, calls, file, app = setup
    def fail(**kwargs):
        calls.append(kwargs)
        raise TimeoutError('PRIVATE_PROVIDER_ERROR_MUST_NOT_LEAK')
    app.state.image_client.images.generate = fail
    job = client.post('/api/template-jobs', json=payload(file)).json()
    confirmation = job['confirmation']
    client.post(f"/api/confirmations/{confirmation['id']}/approve", json={'version':1,'idempotency_key':'approve-fail'})
    client.post(f"/api/template-jobs/{job['id']}/run")
    response = client.get(f"/api/template-jobs/{job['id']}")
    assert response.json()['status'] in {'needs_attention','failed'}
    assert 'PRIVATE_PROVIDER_ERROR' not in response.text
    assert response.json()['images'] == []
    client.post(f"/api/template-jobs/{job['id']}/run")
    assert len(calls) == 1


def test_restart_surfaces_admitted_job_before_worker_started(setup):
    client, calls, file, app = setup
    from app.domain.models import Task
    from app.services.recovery import recover_interrupted_work
    from app.domain.enums import TaskStatus
    job = client.post('/api/template-jobs', json=payload(file)).json()
    confirmation = job['confirmation']
    client.post(f"/api/confirmations/{confirmation['id']}/approve", json={'version':1,'idempotency_key':'approve-orphan'})
    with app.state.session_factory() as session:
        task = session.get(Task, job['id'])
        task.input_json = {**task.input_json,'template':{**task.input_json['template'],'dispatch_started':True}}
        session.commit()
        recover_interrupted_work(app.state.settings, session)
        session.commit()
        session.refresh(task)
        assert task.status == TaskStatus.NEEDS_ATTENTION
    assert calls == []


def test_no_key_still_prepares_but_cannot_dispatch(setup):
    client, calls, file, app = setup
    app.state.image_client = None
    job = client.post('/api/template-jobs', json=payload(file)).json()
    confirmation = job['confirmation']
    client.post(f"/api/confirmations/{confirmation['id']}/approve", json={'version':1,'idempotency_key':'approve-no-key'})
    assert client.post(f"/api/template-jobs/{job['id']}/run").status_code == 503
    assert not client.get(f"/api/template-jobs/{job['id']}").json()['dispatch_started']
    assert calls == []


def test_prepare_recovers_crash_before_confirmation_without_provider_call(setup, monkeypatch):
    client, calls, file, _ = setup
    from app.services.agent_orchestrator import AgentOrchestrator
    original = AgentOrchestrator.resume
    def crash(*args, **kwargs):
        raise RuntimeError('simulate preparation crash')
    monkeypatch.setattr(AgentOrchestrator,'resume',crash)
    with pytest.raises(RuntimeError):
        client.post('/api/template-jobs',json=payload(file))
    monkeypatch.setattr(AgentOrchestrator,'resume',original)
    recovered=client.post('/api/template-jobs',json=payload(file))
    assert recovered.status_code == 201
    assert recovered.json()['status'] == 'waiting_confirmation'
    assert recovered.json()['confirmation']['status'] == 'pending'
    assert calls == []
