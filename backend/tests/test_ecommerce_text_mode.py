"""Explicit text mode across real HTTP/store/engine/provider boundaries, no live SDK calls."""
import base64
import hashlib
import json
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.services.ecommerce_generation.contracts import JobRequest
from app.services.ecommerce_generation.provider import Providers
from app.services.session_service import COOKIE_NAME, create_session_cookie


TEXT = {'request_id': 'text-test', 'generation_mode': 'text',
        'brief': '虚构水杯概念海报，白色圆柱旋盖，不写性能', 'image_type': 'main',
        'size': '1024x1024', 'max_iterations': 0}
PLAN = {'category': 'home', 'identity': ['白色圆柱旋盖概念'], 'unknowns': ['真实商品参数'],
        'art_direction': '简洁概念海报', 'copy': [{'id': 'title', 'text': '静享日常', 'role': 'title'}]}
REVIEW = {'product_status': 'consistent', 'layout_status': 'consistent', 'issues': [],
          'text': [{'id': 'title', 'box': [0, .1, 1, .2], 'observed': '静享日常',
                    'legible': True, 'ocr_indices': [0]}]}
ROWS = [{'box': [[0, 10], [100, 10], [100, 20], [0, 20]], 'text': '静享日常', 'confidence': .99}]


@pytest.fixture
def env(tmp_path, monkeypatch):
    import app.api.ecommerce_jobs as api
    from app.services.ecommerce_generation.engine import Engine
    settings = Settings(_env_file=None, database_url=f'sqlite:///{tmp_path}/test.db',
        storage_dir=tmp_path/'storage', frontend_dist_dir=tmp_path/'dist',
        internal_access_token='test-only', safety_hash_secret='test-only',
        ecommerce_generation_enabled=True, ecommerce_image_key='test-image', ecommerce_vision_key='test-vision')
    buffer = BytesIO(); Image.new('RGB', (100, 100), 'white').save(buffer, format='PNG')
    raw = buffer.getvalue()
    calls = []; constructions = []; options = {}
    def vision(**body):
        calls.append(('vision', body))
        if len([call for call in calls if call[0] == 'vision']) <= 2:
            data = PLAN
        else:
            if options.get('review_error'): raise TimeoutError('private review error')
            data = {**REVIEW, 'issues': ['需调整布局']} if options.get('correct') else REVIEW
        return SimpleNamespace(output_text=json.dumps(data, ensure_ascii=False), usage=None)
    def image(kind, **body):
        calls.append((kind, body))
        if options.get('image_error'): raise TimeoutError('private image error')
        return SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(raw).decode())], usage=None)
    def factory(config):
        constructions.append(1)
        return Providers(config, vision_client=SimpleNamespace(responses=SimpleNamespace(create=vision)),
            image_client=SimpleNamespace(images=SimpleNamespace(
                generate=lambda **body: image('generate', **body), edit=lambda **body: image('edit', **body))))
    monkeypatch.setattr(api, 'Providers', factory)
    monkeypatch.setattr(api, 'Engine', lambda store, provider, persist: Engine(store, provider, persist, ocr=lambda _: ROWS))
    app = create_app(settings)
    with TestClient(app) as client:
        client.post('/api/session', json={'access_token': 'test-only'})
        yield SimpleNamespace(c=client, app=app, settings=settings, calls=calls,
            constructions=constructions, raw=raw, options=options)


def create(env, payload=TEXT):
    response = env.c.post('/api/ecommerce-jobs', json=payload)
    assert response.status_code == 202, response.text
    return response.json()


def approve(env, job):
    response = env.c.post(f"/api/ecommerce-jobs/{job['id']}/approve", json={'version': 1})
    assert response.status_code == 200, response.text
    env.app.state.ecommerce_executor.shutdown(wait=True)
    return env.c.get(f"/api/ecommerce-jobs/{job['id']}").json()


def test_text_prepare_create_read_then_human_approval_generates_without_original(env):
    prepared = env.c.post('/api/ecommerce-jobs/prepare', json={
        'generation_mode': 'text', 'brief': TEXT['brief'], 'image_type': 'main',
        'size': '1024x1024', 'references': []})
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()['valid'] is True
    assert prepared.json()['normalized']['generation_mode'] == 'text'
    job = create(env)
    assert job['status'] == 'waiting_confirmation'
    assert job['request']['reference_file_id'] is None
    assert job['approval']['generation_mode'] == 'text'
    assert job['approval']['reference_sha256'] is None
    assert create(env)['id'] == job['id']
    assert env.c.get('/api/ecommerce-jobs/by-request/text-test').json()['id'] == job['id']
    assert env.c.get('/api/ecommerce-jobs').json()['items'][0]['generation_mode'] == 'text'
    assert not env.calls and not env.constructions
    result = approve(env, job)
    assert result['status'] == 'completed', result
    assert '概念' in result['notice']
    assert result['reference_sha256'] is None
    assert result['actual_cost'] is None
    assert result['attempts'][0]['human_review'] == 'pending'
    assert '概念' in result['attempts'][0]['quality']['notice']
    assert env.c.get(result['attempts'][0]['download_url']).content == env.raw
    root = env.app.state.ecommerce_store.directory(job['id'])
    assert not list(root.glob('*source*')) and not list(root.glob('original*'))
    assert [kind for kind, _ in env.calls] == ['vision', 'vision', 'generate', 'vision']
    for _, body in env.calls[:2]:
        assert [part['type'] for part in body['input'][0]['content']] == ['input_text']
        assert '概念' in body['input'][0]['content'][0]['text']
    assert 'image' not in env.calls[2][1]
    assert len(env.calls[3][1]['input'][0]['content']) == 2
    review_prompt = env.calls[3][1]['input'][0]['content'][0]['text']
    assert '第一张为商品原始依据' not in review_prompt
    assert '概念' in review_prompt
    assert json.loads((root/'plan-call/request.json').read_text())['references'] == []
    assert json.loads((root/'copy-check/request.json').read_text())['references'] == []
    assert json.loads((root/'image-0/request.json').read_text())['images'] == []
    assert json.loads((root/'image-0/report.json').read_text())['outputs'][0]['file'] == 'output-0.png'
    assert len(json.loads((root/'review-0/request.json').read_text())['references']) == 1
    assert env.c.post(f"/api/ecommerce-jobs/{job['id']}/approve", json={'version': 1}).status_code == 200
    assert len(env.calls) == 4


@pytest.mark.parametrize('change', [
    {'generation_mode': 'reference'}, {'generation_mode': 'unknown'},
    {'reference_file_id': 'something'}, {'brief': '   '}, {'image_type': 'sku'},
])
def test_invalid_mode_reference_brief_and_sku_never_create_or_call(env, change):
    response = env.c.post('/api/ecommerce-jobs', json={**TEXT, **change})
    assert response.status_code == 422, response.text
    assert env.c.get('/api/ecommerce-jobs').json()['items'] == []
    assert not env.constructions and not env.calls


def test_preparation_text_references_are_rejected_without_discarding(env):
    uploaded = env.c.post('/api/files', files={'file': ('source.png', env.raw, 'image/png')}).json()
    data = env.c.post('/api/ecommerce-jobs/prepare', json={'generation_mode': 'text',
        'brief': TEXT['brief'], 'image_type': 'main', 'size': '1024x1024',
        'references': [{'file_id': uploaded['id'], 'role': 'product'}]}).json()
    assert data['valid'] is False
    assert 'text_references_forbidden' in {issue['code'] for issue in data['issues']}
    assert data['normalized']['references'][0]['file_id'] == uploaded['id']
    assert not env.constructions


def test_text_sku_requires_label_and_preparation_validates_brief_mode(env):
    for extra, code in [({'brief': ' '}, 'brief_required'), ({'image_type': 'sku'}, 'sku_label_required')]:
        data = env.c.post('/api/ecommerce-jobs/prepare', json={
            'generation_mode': 'text', 'brief': TEXT['brief'], 'size': '1024x1024', **extra}).json()
        assert not data['valid']
        assert code in {issue['code'] for issue in data['issues']}
    assert env.c.post('/api/ecommerce-jobs/prepare', json={'generation_mode': 'unknown'}).status_code == 422
    assert create(env, {**TEXT, 'image_type': 'sku', 'sku_label': '单杯概念'})['status'] == 'waiting_confirmation'
    assert not env.constructions


@pytest.mark.parametrize('change,code', [('reject',409), ('drift',409), ('version',409)])
def test_text_approval_gates_do_not_construct_provider(env, change, code):
    job = create(env)
    if change == 'reject':
        assert env.c.post(f"/api/ecommerce-jobs/{job['id']}/reject", json={'version': 1}).json()['status'] == 'rejected'
    if change == 'drift': env.settings.ecommerce_vision_model = 'isolated-test-change'
    response = env.c.post(f"/api/ecommerce-jobs/{job['id']}/approve", json={'version': 2 if change == 'version' else 1})
    assert response.status_code == code
    assert not env.constructions


@pytest.mark.parametrize('error,outputs', [('image_error',0), ('review_error',1)])
def test_text_timeout_no_replay_and_paid_output_survives_review_failure(env,error,outputs):
    env.options[error] = True
    job = create(env); result = approve(env, job)
    assert result['status'] == 'failed_or_uncertain'
    assert len(result['attempts']) == outputs
    assert result['actual_cost'] is None and 'private' not in json.dumps(result)
    if outputs: assert env.c.get(result['attempts'][0]['download_url']).content == env.raw
    count = len(env.calls)
    env.c.post(f"/api/ecommerce-jobs/{job['id']}/approve", json={'version': 1})
    assert len(env.calls) == count


def test_text_correction_uses_only_current_candidate_and_keeps_receipts(env):
    env.options['correct'] = True
    job = create(env, {**TEXT, 'max_iterations': 1}); result = approve(env, job)
    assert result['status'] == 'needs_review'
    assert [kind for kind, _ in env.calls] == ['vision','vision','generate','vision','edit','vision']
    edit = env.calls[4][1]
    assert len(edit['image']) == 1 and edit['image'][0][1] == env.raw
    assert '图2' not in edit['prompt'] and '概念' in edit['prompt']
    root = env.app.state.ecommerce_store.directory(job['id'])
    receipt = json.loads((root/'image-1/request.json').read_text())
    assert len(receipt['images']) == 1
    assert receipt['images'][0]['sha256'] == hashlib.sha256(env.raw).hexdigest()
    assert len(result['attempts']) == 2


def test_legacy_reference_replay_defaults_and_reference_still_edits(env):
    uploaded = env.c.post('/api/files', files={'file': ('source.png', env.raw, 'image/png')}).json()
    payload = {**TEXT, 'reference_file_id': uploaded['id']}; payload.pop('generation_mode')
    job = create(env, payload)
    # A persisted record from before the new mode field remains the same request.
    legacy = dict(job['request']); legacy.pop('generation_mode')
    env.app.state.ecommerce_store.update(job['id'], request=legacy)
    assert create(env, payload)['id'] == job['id']
    assert create(env, {**payload, 'generation_mode': 'reference'})['id'] == job['id']
    assert env.c.post('/api/ecommerce-jobs', json={**payload, 'brief': 'changed'}).status_code == 409
    result = approve(env, job)
    assert result['status'] == 'completed'
    assert [kind for kind, _ in env.calls] == ['vision','vision','edit','vision']
    assert len(env.calls[2][1]['image']) == 1
    assert len(env.calls[3][1]['input'][0]['content']) == 3
    assert result['reference_sha256'] == hashlib.sha256(env.raw).hexdigest()


def test_old_protocol_approval_cannot_bypass_current_configuration(env):
    job = create(env)
    env.app.state.ecommerce_store.update(job['id'], approval={**job['approval'], 'configuration_revision': 'old-protocol'})
    assert env.c.post(f"/api/ecommerce-jobs/{job['id']}/approve", json={'version': 1}).status_code == 409
    assert not env.constructions


def test_text_owned_conversation_attribution_and_foreign_owner_isolation(env):
    conversation = env.c.post('/api/conversations', json={'title': '概念海报'}).json()
    job = create(env, {**TEXT, 'conversation_id': conversation['id']})
    result = approve(env, job)
    assert result['status'] == 'completed'
    files = env.c.get('/api/files', params={'conversation_id': conversation['id']}).json()
    candidate = next(file for file in files if file['id'] == result['attempts'][0]['file_id'])
    assert any(source['id'] == conversation['id'] for source in candidate['source_conversations'])
    assert candidate['source_ecommerce_jobs'][0]['generation_mode'] == 'text'
    env.c.cookies.clear(); env.c.cookies.set(COOKIE_NAME, create_session_cookie(env.settings, 'other'))
    assert env.c.get(f"/api/ecommerce-jobs/{job['id']}").status_code == 404
    assert env.c.post('/api/ecommerce-jobs', json={**TEXT, 'conversation_id': conversation['id']}).status_code == 404
