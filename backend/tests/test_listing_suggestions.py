import json
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from test_listing_offline_http import build_app, upload_png, create_bundle, product_for, add_user, select_user
from app.services.listing_suggestions import ListingSuggestions


def provider_result(content=None, finish='stop', usage=True):
    body = content if content is not None else json.dumps({'suggestions': [{'field':'title', 'proposed_value':'陶瓷杯', 'reason':'简化标题'}], 'unresolved_fields':[{'field':'attributes.材质','reason':'请核实来源'}]})
    return SimpleNamespace(id='fixture', choices=[SimpleNamespace(message=SimpleNamespace(content=body), finish_reason=finish)], usage=SimpleNamespace(prompt_tokens=100, completion_tokens=200, total_tokens=300) if usage else None)


@pytest.fixture
def setup(tmp_path):
    app = build_app(tmp_path, session_required=True)
    app.state.settings.ark_api_key = SecretStr('test-key')
    call = Mock(return_value=provider_result())
    budget = Mock(reserve=Mock(return_value='reservation-fixture'))
    service = ListingSuggestions(app.state.settings, transport=call, budget_guard=budget)
    app.state.listing_suggestions = service
    with TestClient(app) as client:
        select_user(client, app, 'pilot')
        file_id, _ = upload_png(client)
        bundle = create_bundle(client, [file_id]).json()
        product = product_for(bundle['media'])
        task = client.post('/api/listing-offline/tasks', json={'product':product,'material_bundle_id':bundle['id']}).json()
        yield app, client, task, call, budget


def url(task):
    return '/api/listing-offline/tasks/' + task['task_id'] + '/suggestions'


def test_get_is_read_only_and_post_does_not_change_product(setup):
    app, client, task, call, budget = setup
    assert client.get(url(task)).json() == {'items': []}
    assert client.get('/api/listing-offline/model-roles').status_code == 200
    call.assert_not_called()
    response = client.post(url(task), json={'role':'planner','request_id':'req-1'})
    assert response.status_code == 200
    result = response.json()
    assert result['status'] == 'SUCCEEDED'
    assert result['usage']['total_tokens'] == 300
    assert result['suggestions'][0]['field'] == 'title'
    current = client.get('/api/listing-offline/tasks/' + task['task_id']).json()
    assert current['product'] == task['product']
    assert 'path' not in call.call_args.args[0]['messages'][0]['content']
    assert client.get(url(task)).json()['items'][0]['suggestion_id'] == result['suggestion_id']


def test_retry_new_request_id_and_role_conflict(setup):
    app, client, task, call, budget = setup
    first = client.post(url(task), json={'role':'planner','request_id':'req-1'}).json()
    second = client.post(url(task), json={'role':'planner','request_id':'req-2'}).json()
    assert first == second
    assert call.call_count == budget.reserve.call_count == 1
    assert client.post(url(task), json={'role':'reviewer','request_id':'req-2'}).status_code == 409
    # Reopening the durable service still reuses the stored result.
    app.state.listing_suggestions = ListingSuggestions(app.state.settings, transport=call, budget_guard=budget)
    assert client.post(url(task), json={'role':'planner','request_id':'req-3'}).json() == first
    assert call.call_count == 1


def test_ownership_and_session_checked_before_provider(setup):
    app, client, task, call, budget = setup
    add_user(app, 'other')
    select_user(client, app, 'other')
    assert client.get(url(task)).status_code == 404
    assert client.post(url(task), json={'role':'planner','request_id':'a'}).status_code == 404
    client.cookies.clear()
    assert client.post(url(task), json={'role':'planner','request_id':'a'}).status_code == 401
    call.assert_not_called()


@pytest.mark.parametrize('content', ['not json', '{"suggestions":[{"field":"skus.0.price","proposed_value":"0.01","reason":"bad"}],"unresolved_fields":[]}', '{"suggestions":[],"unresolved_fields":[],"execute":"publish"}'], ids=['not-json','money-field','extra-field'])
def test_untrusted_output_is_rejected(setup, content):
    app, client, task, call, budget = setup
    call.return_value = provider_result(content)
    result = client.post(url(task), json={'role':'planner','request_id':'req'}).json()
    assert result['status'] == 'INVALID_OUTPUT'
    assert result['suggestions'] == []
    assert result['error']['code'] == 'invalid_model_output'


def test_unknown_is_redacted_and_never_automatically_retried(setup):
    app, client, task, call, budget = setup
    call.side_effect = TimeoutError('test-key private-provider-message')
    result = client.post(url(task), json={'role':'planner','request_id':'req'}).json()
    assert result['status'] == 'UNKNOWN'
    assert 'test-key' not in json.dumps(result)
    client.post(url(task), json={'role':'planner','request_id':'new'})
    assert call.call_count == 1


def test_budget_block_and_missing_key_do_not_call_provider(setup):
    from app.services.budget_guard import BudgetBlocked
    app, client, task, call, budget = setup
    app.state.settings.ark_api_key = None
    assert client.post(url(task), json={'role':'planner','request_id':'req'}).status_code == 503
    app.state.settings.ark_api_key = SecretStr('fixture')
    budget.reserve.side_effect = BudgetBlocked('cap')
    result = client.post(url(task), json={'role':'planner','request_id':'req'}).json()
    assert result['status'] == 'BLOCKED'
    call.assert_not_called()


def test_strict_request_shape(setup):
    app, client, task, call, budget = setup
    assert client.post(url(task), json={'role':'planner','request_id':'x','instruction':'publish'}).status_code == 422
    assert client.post(url(task), json={'role':'vision','request_id':'x'}).status_code == 422
    call.assert_not_called()


def test_missing_usage_is_unknown_not_zero(setup):
    app, client, task, call, budget = setup
    call.return_value = provider_result(usage=False)
    result = client.post(url(task), json={'role':'reviewer','request_id':'req'}).json()
    assert result['status'] == 'SUCCEEDED'
    assert result['usage'] is None


def test_invalid_material_stops_new_model_call(setup):
    app, client, task, call, budget = setup
    from pathlib import Path
    image = next((app.state.settings.storage_dir / 'listing-offline' / 'bundles').rglob('*.png'))
    image.write_bytes(b'invalid')
    assert client.post(url(task), json={'role':'planner','request_id':'req'}).status_code == 409
    call.assert_not_called()


def test_adoption_creates_new_snapshot_with_money_unchanged(setup):
    app, client, task, call, budget = setup
    advice = client.post(url(task), json={'role':'planner','request_id':'req'}).json()
    product = dict(task['product'])
    for item in advice['suggestions']:
        product[item['field']] = item['proposed_value']
    result = client.post('/api/listing-offline/tasks', json={'product':product,'material_bundle_id':task['material_bundle_id']})
    assert result.status_code == 201
    next_task = result.json()
    assert next_task['task_id'] != task['task_id']
    assert next_task['snapshot_hash'] != advice['snapshot_hash']
    assert next_task['product']['skus'] == task['product']['skus']
    assert client.get('/api/listing-offline/tasks/' + task['task_id']).json()['product'] == task['product']


def test_concurrent_duplicate_returns_running_without_second_call(setup):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    app, client, task, call, budget = setup
    entered, release = Event(), Event()
    def waiting_call(payload):
        entered.set()
        assert release.wait(timeout=10)
        return provider_result()
    call.side_effect = waiting_call
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(client.post, url(task), json={'role':'planner','request_id':'req-1'})
        try:
            assert entered.wait(timeout=5)
            duplicate = client.post(url(task), json={'role':'planner','request_id':'req-2'})
            assert duplicate.status_code == 202
            assert duplicate.json()['status'] == 'RUNNING'
        finally:
            release.set()
        assert first.result().json()['status'] == 'SUCCEEDED'
    assert call.call_count == budget.reserve.call_count == 1


def test_oversized_text_is_rejected_before_budget(setup):
    app, client, task, call, budget = setup
    product = dict(task['product'], description='字' * 12000)
    large = client.post('/api/listing-offline/tasks', json={'product':product,'material_bundle_id':task['material_bundle_id']}).json()
    assert client.post(url(large), json={'role':'planner','request_id':'req'}).status_code == 422
    budget.reserve.assert_not_called()
    call.assert_not_called()


def test_truncated_response_is_not_adoptable(setup):
    app, client, task, call, budget = setup
    call.return_value = provider_result(finish='length')
    result = client.post(url(task), json={'role':'planner','request_id':'req'}).json()
    assert result['status'] == 'INVALID_OUTPUT'
    assert result['suggestions'] == []


def test_extra_logistics_data_is_not_transmitted(setup):
    app, client, task, call, budget = setup
    product = dict(task['product'])
    product['logistics'] = dict(product['logistics'], cookie='sensitive-test-cookie', file_path='private-test-path')
    next_task = client.post('/api/listing-offline/tasks', json={'product':product,'material_bundle_id':task['material_bundle_id']}).json()
    assert client.post(url(next_task), json={'role':'planner','request_id':'req'}).json()['status'] == 'SUCCEEDED'
    sent = json.dumps(call.call_args.args[0], ensure_ascii=False)
    assert 'sensitive-test-cookie' not in sent
    assert 'private-test-path' not in sent


def test_cross_role_concurrent_alias_has_one_binding(setup):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    app, client, task, call, budget = setup
    for role in ('planner','reviewer'):
        assert client.post(url(task), json={'role':role,'request_id':role}).status_code == 200
    for index in range(6):
        ready = Barrier(2)
        def lookup(role):
            ready.wait(timeout=5)
            return client.post(url(task), json={'role':role,'request_id':'alias-' + str(index)}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(lookup, ('planner','reviewer'))) == [200,409]
    assert call.call_count == 2
