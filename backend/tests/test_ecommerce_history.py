import base64
import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.session_service import COOKIE_NAME, create_session_cookie


CREATED_AT = "2026-09-13T08:00:00+00:00"


@pytest.fixture
def history_env(tmp_path, monkeypatch):
    import app.api.ecommerce_jobs as api

    provider_constructions = []

    class ProviderThatMustNotBeConstructed:
        def __init__(self, settings):
            provider_constructions.append(settings)

    monkeypatch.setattr(api, "Providers", ProviderThatMustNotBeConstructed)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path}/test.db",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-only",
        safety_hash_secret="test-only",
        ecommerce_generation_enabled=True,
        ecommerce_image_key="test-image",
        ecommerce_vision_key="test-vision",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, app, settings, provider_constructions


def set_owner(client, settings, owner):
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, create_session_cookie(settings, owner))


def add_job(
    store,
    owner,
    request_id,
    *,
    created_at=CREATED_AT,
    brief="商品图",
    image_type="main",
    size="1024x1024",
    conversation_id=None,
    candidate_count=0,
    legacy=False,
):
    request = {
        "request_id": request_id,
        "reference_file_id": f"source-{request_id}",
        "brief": brief,
        "image_type": image_type,
        "style": "do-not-expose-style",
        "confirmed_facts": ["do-not-expose-facts"],
        "sku_label": None,
        "max_iterations": 2,
        "configuration_revision": "do-not-expose-revision",
        "conversation_id": conversation_id,
    }
    if not legacy:
        request["size"] = size
    job, _ = store.create(owner, request, approval=None if legacy else {"version": 1, "secret": "hidden"})
    with store.connect() as connection:
        body = json.loads(connection.execute("SELECT body FROM jobs WHERE id=?", (job["id"],)).fetchone()[0])
        body["created_at"] = created_at
        body["attempts"] = [{"file_id": f"candidate-{index}"} for index in range(candidate_count)]
        body["source_path"] = "C:/private/source.png"
        body["review"] = {"prompt": "private review details"}
        connection.execute("UPDATE jobs SET body=? WHERE id=?", (json.dumps(body, ensure_ascii=False), job["id"]))
    return body


def opaque(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


def test_history_requires_authentication_and_empty_history_has_stable_envelope(history_env):
    client, _app, settings, _constructions = history_env
    client.cookies.clear()
    assert client.get("/api/ecommerce-jobs").status_code == 401

    set_owner(client, settings, "empty-owner")
    response = client.get("/api/ecommerce-jobs")
    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None}


def test_history_returns_only_bounded_saved_summary_and_legacy_defaults(history_env):
    client, app, settings, _constructions = history_env
    store = app.state.ecommerce_store
    long_brief = "长" * 240
    current = add_job(
        store,
        "owner-a",
        "current",
        brief=long_brief,
        image_type="detail",
        size="1440x3120",
        conversation_id="conversation-a",
        candidate_count=2,
    )
    legacy = add_job(store, "owner-a", "legacy", image_type="detail", candidate_count=1, legacy=True)
    add_job(store, "owner-b", "private-other-owner")

    set_owner(client, settings, "owner-a")
    response = client.get("/api/ecommerce-jobs")
    assert response.status_code == 200
    payload = response.json()
    assert payload["next_cursor"] is None
    assert {item["id"] for item in payload["items"]} == {current["id"], legacy["id"]}
    summaries = {item["request_id"]: item for item in payload["items"]}
    assert summaries["current"] == {
        "id": current["id"],
        "request_id": "current",
        "brief": "长" * 200,
        "status": "waiting_confirmation",
        "image_type": "detail",
        "generation_mode": "reference",
        "size": "1440x3120",
        "conversation_id": "conversation-a",
        "created_at": CREATED_AT,
        "updated_at": CREATED_AT,
        "candidate_count": 2,
    }
    assert summaries["legacy"]["size"] == "1440x3120"
    assert summaries["legacy"]["generation_mode"] == "reference"
    assert summaries["legacy"]["conversation_id"] is None
    assert set(summaries["legacy"]) == set(summaries["current"])
    encoded = json.dumps(payload, ensure_ascii=False)
    for forbidden in ["source_path", "reference_file_id", "confirmed_facts", "approval", "prompt", "private-other-owner"]:
        assert forbidden not in encoded

    full = client.get(f"/api/ecommerce-jobs/{legacy['id']}")
    assert full.status_code == 200
    assert "approval" not in full.json()
    assert "size" not in full.json()["request"]
    assert len(full.json()["attempts"]) == 1
    assert full.json()["attempts"][0]["file_id"] == "candidate-0"

    set_owner(client, settings, "owner-b")
    assert client.get(f"/api/ecommerce-jobs/{legacy['id']}").status_code == 404


def test_history_keyset_pagination_is_stable_for_equal_timestamps(history_env):
    client, app, settings, _constructions = history_env
    store = app.state.ecommerce_store
    jobs = [add_job(store, "owner-a", f"job-{index}") for index in range(5)]
    jobs.append(add_job(store, "owner-a", "newer", created_at="2026-09-14T08:00:00+00:00"))
    jobs.append(add_job(store, "owner-a", "older", created_at="2026-09-12T08:00:00+00:00"))
    expected = [job["id"] for job in sorted(jobs, key=lambda job: (job["created_at"], job["id"]), reverse=True)]
    set_owner(client, settings, "owner-a")

    seen = []
    cursor = None
    page_sizes = []
    while True:
        query = {"limit": 2}
        if cursor is not None:
            query["cursor"] = cursor
        response = client.get("/api/ecommerce-jobs", params=query)
        assert response.status_code == 200
        page = response.json()
        page_sizes.append(len(page["items"]))
        seen.extend(item["id"] for item in page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert page_sizes == [2, 2, 2, 1]
    assert seen == expected
    assert len(seen) == len(set(seen))


def test_history_default_page_size_is_twenty(history_env):
    client, app, settings, _constructions = history_env
    for index in range(21):
        add_job(app.state.ecommerce_store, "owner-a", f"default-{index}")
    set_owner(client, settings, "owner-a")

    first = client.get("/api/ecommerce-jobs").json()
    second = client.get("/api/ecommerce-jobs", params={"cursor": first["next_cursor"]}).json()

    assert len(first["items"]) == 20
    assert first["next_cursor"] is not None
    assert len(second["items"]) == 1
    assert second["next_cursor"] is None


def test_history_cursor_never_escapes_owner_scope_even_when_copied_from_another_owner(history_env):
    client, app, settings, _constructions = history_env
    store = app.state.ecommerce_store
    owner_a = [add_job(store, "owner-a", f"a-{index}") for index in range(3)]
    owner_b = [add_job(store, "owner-b", f"b-{index}") for index in range(6)]

    set_owner(client, settings, "owner-a")
    foreign_cursor = client.get("/api/ecommerce-jobs", params={"limit": 1}).json()["next_cursor"]
    assert foreign_cursor

    set_owner(client, settings, "owner-b")
    response = client.get("/api/ecommerce-jobs", params={"limit": 50, "cursor": foreign_cursor})
    assert response.status_code == 200
    returned = {item["id"] for item in response.json()["items"]}
    assert returned <= {job["id"] for job in owner_b}
    assert returned.isdisjoint({job["id"] for job in owner_a})

    missing_cursor = opaque([CREATED_AT, "00000000-0000-0000-0000-000000000000"])
    missing = client.get("/api/ecommerce-jobs", params={"limit": 50, "cursor": missing_cursor})
    assert missing.status_code == 200
    assert {item["id"] for item in missing.json()["items"]} <= {job["id"] for job in owner_b}


@pytest.mark.parametrize("limit", ["0", "51", "not-an-integer"])
def test_history_rejects_invalid_limits(history_env, limit):
    client, _app, settings, _constructions = history_env
    set_owner(client, settings, "owner-a")
    assert client.get("/api/ecommerce-jobs", params={"limit": limit}).status_code == 422


@pytest.mark.parametrize(
    "cursor",
    [
        "not-base64!",
        opaque(None),
        opaque([CREATED_AT]),
        opaque([123, "00000000-0000-0000-0000-000000000000"]),
        opaque(["not-a-date", "00000000-0000-0000-0000-000000000000"]),
        opaque([CREATED_AT, "not-a-uuid"]),
    ],
)
def test_history_rejects_malformed_cursors_without_looking_up_a_job(history_env, cursor):
    client, _app, settings, _constructions = history_env
    set_owner(client, settings, "owner-a")
    assert client.get("/api/ecommerce-jobs", params={"cursor": cursor}).status_code == 400


def test_history_bounds_cursor_input_length(history_env):
    client, _app, settings, _constructions = history_env
    set_owner(client, settings, "owner-a")
    assert client.get("/api/ecommerce-jobs", params={"cursor": "a" * 513}).status_code == 422


def test_history_read_does_not_mutate_dispatch_or_construct_provider(history_env):
    client, app, settings, provider_constructions = history_env
    store = app.state.ecommerce_store
    job = add_job(store, "owner-a", "read-only", candidate_count=1)
    before = store.get(job["id"], "owner-a")
    submissions = []
    app.state.ecommerce_executor.submit = lambda *args, **kwargs: submissions.append((args, kwargs))

    set_owner(client, settings, "owner-a")
    assert client.get("/api/ecommerce-jobs").status_code == 200

    assert store.get(job["id"], "owner-a") == before
    assert submissions == []
    assert provider_constructions == []
