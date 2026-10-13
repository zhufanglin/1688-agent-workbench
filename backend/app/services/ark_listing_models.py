"""Isolated Ark text adapters and a fixed, idempotent connectivity diagnostic.

No browser tools, product uploads, HTTP routes or changes to the legacy gateway.
Default CLI is read-only. --live sends one synthetic text per selected role.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from time import perf_counter


OFFICIAL_BASE_URL = 'https://ark.cn-beijing.volces.com/api/v3'
MODEL_ROLES = {
    'planner': {'model_id': 'glm-5-3-flash-260828', 'display_name': 'GLM-5.3-Flash',
                'probe_ceiling_cny': '0.02'},
    'reviewer': {'model_id': 'deepseek-v4-pro-ga-260813', 'display_name': 'DeepSeek-V4-Pro正式版',
                 'probe_ceiling_cny': '0.10'},
}
PROBE_TEXT = 'This is a connectivity test. Reply with exactly ARK_OK and nothing else.'


def now():
    return datetime.now(timezone.utc).isoformat()


def build_text_request(role: str, text: str) -> dict:
    """Request builder only; callers must supply budgeting and durable execution."""
    if role not in MODEL_ROLES:
        raise ValueError('unsupported_role')
    if not isinstance(text, str) or not text.strip() or len(text.encode('utf-8')) > 32768:
        raise ValueError('text_required_max_32kib')
    request = {
        'model': MODEL_ROLES[role]['model_id'],
        'messages': [{'role': 'user', 'content': text}],
        'max_tokens': 2048,
        'extra_body': {'thinking': {'type': 'enabled' if role == 'planner' else 'disabled'}},
    }
    if role == 'planner':
        request['reasoning_effort'] = 'low'
    return request


def inspect_readiness(settings) -> dict:
    state = {
        'api_key_configured': settings.ark_api_key is not None,
        'official_endpoint': settings.ark_base_url.rstrip('/') == OFFICIAL_BASE_URL,
        'executes_model': False,
        'roles': [{'role': role, 'model_id': spec['model_id'], 'display_name': spec['display_name'],
                   'protocol': 'chat_completions', 'connectivity': 'unchecked',
                   'verified_at': None, 'last_probe': None} for role, spec in MODEL_ROLES.items()],
    }
    storage = getattr(settings, 'storage_dir', None)
    path = Path(storage) / 'ark-listing-probes.sqlite3' if storage is not None else None
    if path is not None and path.is_file():
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
        try:
            for role in state['roles']:
                row = db.execute('SELECT result FROM probes WHERE model=?', (role['model_id'],)).fetchone()
                if row:
                    result = json.loads(row[0])
                    role['last_probe'] = {key: result.get(key) for key in
                        ('status', 'scope', 'verified_at', 'completed_at', 'usage', 'latency_ms')}
        finally:
            db.close()
    return state


class ProbeLedger:
    """One durable claim per exact model/version. Never automatically retry."""
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS probes (model TEXT PRIMARY KEY, result TEXT NOT NULL)')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def claim(self, role):
        model = MODEL_ROLES[role]['model_id']
        result = {'role': role, 'model_id': model, 'status': 'STARTED',
                  'scope': 'synthetic_text_only', 'connectivity': 'unchecked',
                  'started_at': now(), 'verified_at': None, 'usage': None,
                  'retryable': False}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT result FROM probes WHERE model=?', (model,)).fetchone()
            if existing:
                return False, json.loads(existing[0])
            db.execute('INSERT INTO probes VALUES (?, ?)', (model, json.dumps(result)))
        return True, result

    def finish(self, result):
        with self.connect() as db:
            db.execute('UPDATE probes SET result=? WHERE model=?',
                       (json.dumps(result), result['model_id']))


def probe_role(role, *, client, budget_guard, ledger: ProbeLedger) -> dict:
    from app.services.budget_guard import BudgetBlocked

    request = build_text_request(role, PROBE_TEXT)
    claimed, result = ledger.claim(role)
    if not claimed:
        return result
    started = perf_counter()
    try:
        # Rates are valid only for this small fixed diagnostic and output cap.
        result['reservation_id'] = budget_guard.reserve('text', request['model'], 'ark-listing-probe:' + role)
        result['reserved_ceiling_cny'] = MODEL_ROLES[role]['probe_ceiling_cny']
        response = client.chat.completions.create(**request)
        result['connectivity'] = 'verified'
        result['verified_at'] = now()
        result['response_id'] = response.id
        usage = getattr(response, 'usage', None)
        if usage is not None:
            values = [getattr(usage, name, None) for name in ('prompt_tokens', 'completion_tokens', 'total_tokens')]
            if all(type(value) is int and value >= 0 for value in values):
                result['usage'] = dict(zip(('input_tokens', 'output_tokens', 'total_tokens'), values))
        choice = response.choices[0] if response.choices else None
        result['finish_reason'] = getattr(choice, 'finish_reason', None)
        result['expected_reply'] = bool(choice and choice.message.content and choice.message.content.strip() == 'ARK_OK')
        result['status'] = ('SUCCEEDED' if result['expected_reply'] and result['finish_reason'] == 'stop'
                            and result['usage'] is not None else 'INCOMPLETE')
    except BudgetBlocked:
        result.update(status='BLOCKED', error_code='budget_blocked')
    except Exception as error:
        # Do not persist str(error): provider errors may include credentials or data.
        code = getattr(error, 'status_code', None)
        known_rejection = type(code) is int and code in (400, 401, 403, 404, 422, 429)
        result.update(status='REJECTED' if known_rejection else 'UNKNOWN',
                      connectivity='failed' if known_rejection else 'unchecked',
                      error_code='provider_rejected' if known_rejection else 'provider_result_unknown')
        if type(code) is int and 100 <= code <= 599:
            result['http_status'] = code
    result['latency_ms'] = round((perf_counter() - started) * 1000)
    result['completed_at'] = now()
    ledger.finish(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='send fixed synthetic text; no automatic retries')
    parser.add_argument('--role', choices=tuple(MODEL_ROLES), action='append')
    args = parser.parse_args()
    from app.config import Settings
    try:
        settings = Settings()
    except Exception:
        print(json.dumps({'error_code': 'settings_invalid', 'executes_model': False}))
        return 2
    readiness = inspect_readiness(settings)
    if not args.live:
        print(json.dumps(readiness, ensure_ascii=False, indent=2))
        return 0
    if not readiness['api_key_configured'] or not readiness['official_endpoint']:
        print(json.dumps({'error_code': 'official_ark_configuration_required', 'executes_model': False}))
        return 2
    from openai import OpenAI
    from app.services.budget_guard import BudgetGuard

    # Add diagnostic-only caps to a copy; never rewrite operator settings/prices.
    prices = dict(settings.trial_request_ceiling_cny)
    for spec in MODEL_ROLES.values():
        prices['text:' + spec['model_id']] = spec['probe_ceiling_cny']
    budget = BudgetGuard(settings.storage_dir / 'a5-budget.sqlite3', prices,
                         enforce_limits=settings.trial_limits_enabled)
    ledger = ProbeLedger(settings.storage_dir / 'ark-listing-probes.sqlite3')
    with OpenAI(api_key=settings.ark_api_key.get_secret_value(), base_url=OFFICIAL_BASE_URL,
                max_retries=0, timeout=60.0) as client:
        results = [probe_role(role, client=client, budget_guard=budget, ledger=ledger)
                   for role in dict.fromkeys(args.role or MODEL_ROLES)]
    print(json.dumps({'scope': 'synthetic_text_only', 'results': results}, ensure_ascii=False, indent=2))
    return 0 if all(r['status'] == 'SUCCEEDED' for r in results) else 2


if __name__ == '__main__':
    raise SystemExit(main())
