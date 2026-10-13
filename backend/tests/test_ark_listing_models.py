import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services.ark_listing_models import (
    MODEL_ROLES, ProbeLedger, build_text_request, inspect_readiness, probe_role,
)


def test_glm_low_keeps_thinking_enabled():
    request = build_text_request('planner', '检查商品文字')
    assert request['model'] == 'glm-5-3-flash-260828'
    assert request['extra_body']['thinking'] == {'type': 'enabled'}
    assert request['reasoning_effort'] == 'low'
    assert request['max_tokens'] == 2048
    assert 'caching' not in request['extra_body']


def test_deepseek_exact_ga_id_and_no_speculative_parameters():
    request = build_text_request('reviewer', '检查商品文字')
    assert request['model'] == 'deepseek-v4-pro-ga-260813'
    assert request['extra_body']['thinking'] == {'type': 'disabled'}
    assert 'reasoning_effort' not in request


@pytest.mark.parametrize('role,text', [('unknown', 'x'), ('planner', []), ('planner', ''), ('planner', '字' * 12000)], ids=['role', 'type', 'empty', 'oversized'])
def test_invalid_input_never_becomes_provider_request(role, text):
    with pytest.raises(ValueError):
        build_text_request(role, text)


def test_readiness_does_not_expose_secret_or_claim_connectivity():
    from pydantic import SecretStr
    settings = SimpleNamespace(ark_api_key=SecretStr('secret-fixture'), ark_base_url='https://ark.cn-beijing.volces.com/api/v3')
    state = inspect_readiness(settings)
    assert state['api_key_configured'] is True
    assert all(r['connectivity'] == 'unchecked' for r in state['roles'])
    assert 'secret-fixture' not in json.dumps(state)


def response(content='ARK_OK', usage=True, finish='stop'):
    return SimpleNamespace(id='test-response', choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish)],
        usage=SimpleNamespace(prompt_tokens=25, completion_tokens=30, total_tokens=55) if usage else None)


def mock_dependencies():
    return Mock(), Mock(reserve=Mock(return_value='test-reservation'))


def test_probe_replay_is_persistent_and_does_not_bill_twice(tmp_path):
    ledger = ProbeLedger(tmp_path / 'probe.sqlite3')
    client, budget = mock_dependencies()
    client.chat.completions.create.return_value = response()
    first = probe_role('planner', client=client, budget_guard=budget, ledger=ledger)
    again = probe_role('planner', client=client, budget_guard=budget, ledger=ProbeLedger(ledger.path))
    assert first == again
    assert first['connectivity'] == 'verified'
    assert first['scope'] == 'synthetic_text_only'
    assert first['usage']['total_tokens'] == 55
    assert client.chat.completions.create.call_count == budget.reserve.call_count == 1
    with sqlite3.connect(ledger.path) as db:
        assert db.execute('select count(*) from probes').fetchone()[0] == 1


def test_timeout_is_redacted_and_not_retried(tmp_path):
    client, budget = mock_dependencies()
    client.chat.completions.create.side_effect = TimeoutError('secret-fixture https://private')
    ledger = ProbeLedger(tmp_path / 'probe.sqlite3')
    result = probe_role('reviewer', client=client, budget_guard=budget, ledger=ledger)
    assert result['status'] == 'UNKNOWN'
    assert result['connectivity'] == 'unchecked'
    assert 'secret-fixture' not in json.dumps(result)
    probe_role('reviewer', client=client, budget_guard=budget, ledger=ledger)
    assert client.chat.completions.create.call_count == 1


def test_budget_block_prevents_provider_call(tmp_path):
    from app.services.budget_guard import BudgetBlocked
    client, budget = mock_dependencies()
    budget.reserve.side_effect = BudgetBlocked('budget unavailable')
    result = probe_role('planner', client=client, budget_guard=budget, ledger=ProbeLedger(tmp_path / 'probe.sqlite3'))
    assert result['status'] == 'BLOCKED'
    client.chat.completions.create.assert_not_called()


def test_missing_usage_and_truncation_are_not_success(tmp_path):
    client, budget = mock_dependencies()
    client.chat.completions.create.return_value = response(usage=False, finish='length')
    result = probe_role('planner', client=client, budget_guard=budget, ledger=ProbeLedger(tmp_path / 'probe.sqlite3'))
    assert result['status'] == 'INCOMPLETE'
    assert result['usage'] is None
    assert result['connectivity'] == 'verified'


def test_crash_claim_does_not_repeat_request(tmp_path):
    ledger = ProbeLedger(tmp_path / 'probe.sqlite3')
    assert ledger.claim('planner')[0] is True
    client, budget = mock_dependencies()
    result = probe_role('planner', client=client, budget_guard=budget, ledger=ledger)
    assert result['status'] == 'STARTED'
    client.chat.completions.create.assert_not_called()


def test_probe_prices_are_for_fixed_payload_only():
    assert MODEL_ROLES['planner']['probe_ceiling_cny'] == '0.02'
    assert MODEL_ROLES['reviewer']['probe_ceiling_cny'] == '0.10'


def test_readiness_projects_historical_proof_without_new_calls(tmp_path):
    ledger = ProbeLedger(tmp_path / 'ark-listing-probes.sqlite3')
    client, budget = mock_dependencies()
    client.chat.completions.create.return_value = response()
    probe_role('planner', client=client, budget_guard=budget, ledger=ledger)
    settings = SimpleNamespace(ark_api_key='fixture', ark_base_url='https://ark.cn-beijing.volces.com/api/v3', storage_dir=tmp_path)
    state = inspect_readiness(settings)
    assert state['roles'][0]['last_probe']['status'] == 'SUCCEEDED'
    assert state['roles'][0]['last_probe']['verified_at']
    # A historical probe is not a new connectivity check for today's credential.
    assert state['roles'][0]['connectivity'] == 'unchecked'
    assert state['executes_model'] is False
    assert client.chat.completions.create.call_count == 1
