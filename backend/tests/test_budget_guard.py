from concurrent.futures import ThreadPoolExecutor

import pytest


def guard(tmp_path, prices=None):
    from app.services.budget_guard import BudgetGuard
    return BudgetGuard(tmp_path / 'budget.db', prices or {'text:m': '2', 'image:i': '1'})


def test_reservations_survive_restart_and_refuse_over_budget(tmp_path):
    from app.services.budget_guard import BudgetBlocked
    guard(tmp_path).reserve('text', 'm', 'conversation-1')
    guard(tmp_path).reserve('text', 'm', 'conversation-2')
    with pytest.raises(BudgetBlocked):
        guard(tmp_path).reserve('text', 'm', 'conversation-3')
    assert guard(tmp_path).status()['reserved_cny'] == '4.000000'


def test_concurrent_image_reservations_admit_only_one(tmp_path):
    from app.services.budget_guard import BudgetBlocked
    budget = guard(tmp_path)
    def reserve(_):
        try:
            budget.reserve('image', 'i', 'task-1')
            return True
        except BudgetBlocked:
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(reserve, range(8))) == 1
    assert guard(tmp_path).status()['image_requests'] == 1


@pytest.mark.parametrize('price', [None, '0', '-1', 'NaN', 'Infinity'])
def test_unknown_or_invalid_price_never_reserves(tmp_path, price):
    from app.services.budget_guard import BudgetBlocked
    budget = guard(tmp_path, {'text:m': price})
    with pytest.raises(BudgetBlocked):
        budget.reserve('text', 'm', 'c1')
    assert budget.status()['reserved_cny'] == '0.000000'


def test_real_gateway_rejects_unknown_price_before_client_and_caps_known_request(tmp_path):
    from test_images import build_service
    from test_model_gateway import FakeOpenAI
    from app.services.model_gateway import ModelGateway
    from app.services.usage_recorder import UsageRecorder
    from app.repositories.usage import UsageRepository
    from app.domain.schemas import ModelRunRequest
    from app.services.budget_guard import BudgetBlocked, BudgetGuard
    service, session, task, _ = build_service(tmp_path)
    client = FakeOpenAI()
    budget = BudgetGuard(tmp_path / 'ledger.db', {})
    gateway = ModelGateway(client=client, settings=service.settings,
                           usage_recorder=UsageRecorder(UsageRepository(session)), budget_guard=budget)
    request = ModelRunRequest(conversation_id='c1', model_mode='manual-glm', reasoning_effort='low',
                              input_items=[{'role': 'user', 'content': '你好'}], safety_identifier='test')
    with pytest.raises(BudgetBlocked):
        gateway.run(request)
    assert client.chat.completions.requests == []
    budget.prices['text:glm-5-3-flash-260828'] = '1'
    gateway.run(request)
    assert client.chat.completions.requests[0]['max_tokens'] == 4096
    assert client.chat.completions.requests[0]['messages'][0]['content'] == '你好'
    request.input_items = [{'role': 'user', 'content': [{'type': 'input_image', 'image_url': 'https://example.com/image.png'}]}]
    with pytest.raises(ValueError, match='纯文本'):
        gateway.run(request)
    assert len(client.chat.completions.requests) == 1
    session.rollback()
    assert budget.status()['reserved_cny'] == '1.000000'
    session.close()


def test_image_guard_retains_single_request_reservation_after_timeout(tmp_path):
    from test_images import build_service
    from app.services.image_service import ImageGenerateRequest, ImageResponsePersistenceError
    from app.services.budget_guard import BudgetGuard, BudgetBlocked
    service, session, task, images = build_service(tmp_path)
    budget = BudgetGuard(tmp_path / 'ledger.db', {f'image:{service.settings.image_model}': '1'})
    service.budget_guard = budget
    def timeout(**kwargs):
        images.generate_requests.append(kwargs)
        raise TimeoutError()
    images.generate = timeout
    request = ImageGenerateRequest(task_id=task.id, prompt='杯子', slot_key='main-1', size='1024x1024', quality='low')
    with pytest.raises(ImageResponsePersistenceError):
        service.generate(request, actor_id='pilot')
    session.rollback()
    with pytest.raises(BudgetBlocked):
        service.generate(request, actor_id='pilot')
    assert len(images.generate_requests) == 1
    assert images.generate_requests[0]['n'] == 1
    assert images.generate_requests[0]['extra_body']['sequential_image_generation'] == 'disabled'
    session.close()


def test_application_sdk_does_not_retry_rate_limit(tmp_path):
    import httpx
    from pydantic import SecretStr
    from openai import RateLimitError
    from test_images import build_service
    from app.main import create_app
    from app.domain.schemas import ModelRunRequest
    service, session, _task, _images = build_service(tmp_path)
    settings = service.settings.model_copy(update={
        'ark_api_key': SecretStr('not-a-real-key'),
        'trial_request_ceiling_cny': {'text:glm-5-3-flash-260828': '1'},
    })
    app = create_app(settings)
    gateway = app.state.model_gateway_factory(session)
    seen = []
    def respond(request):
        seen.append(request.url.path)
        return httpx.Response(429, json={'error': {'message': 'rate limited', 'type': 'rate_limit'}})
    gateway.client._client.close()
    gateway.client._client = httpx.Client(transport=httpx.MockTransport(respond))
    try:
        with pytest.raises(RateLimitError):
            gateway.run(ModelRunRequest(conversation_id='c1', model_mode='manual-glm', reasoning_effort='low',
                                       input_items=[{'role': 'user', 'content': 'test'}], safety_identifier='test'))
        assert len(seen) == 1
    finally:
        gateway.client.close()
        app.state.image_client.close()
        session.close()
def test_unlimited_mode_preserves_ledger_and_price_checks(tmp_path):
    from app.services.budget_guard import BudgetGuard, BudgetBlocked
    import pytest
    guard = BudgetGuard(tmp_path/'ledger.db', {'image:test':'0.30'}, enforce_limits=False)
    for _ in range(20):
        guard.reserve('image','test','test')
    assert guard.status()['reserved_cny']=='6.000000'
    assert guard.status()['limit_cny'] is None
    with pytest.raises(BudgetBlocked):
        guard.reserve('image','unknown','test')
