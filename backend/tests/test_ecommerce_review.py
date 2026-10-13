import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.enums import FileStatus
from app.domain.models import Conversation, StoredFile, User
from app.main import create_app
from app.services.file_store import FileStore
from app.services.session_service import COOKIE_NAME, create_session_cookie


@pytest.fixture
def review_env(tmp_path, monkeypatch):
    import app.api.ecommerce_jobs as api

    provider_constructions = []

    class ProviderThatMustNotBeConstructed:
        def __init__(self, settings):
            provider_constructions.append(settings)

    class ExecutorThatMustNotRun:
        submissions = 0

        def submit(self, *args, **kwargs):
            self.submissions += 1
            raise AssertionError("candidate review must not submit executor work")

        def shutdown(self, wait=True):
            pass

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
        app.state.ecommerce_executor.shutdown(wait=True)
        app.state.ecommerce_executor = ExecutorThatMustNotRun()
        client.post("/api/session", json={"access_token": "test-only"})
        yield client, app, settings, provider_constructions, app.state.ecommerce_executor


def set_owner(client, settings, owner):
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, create_session_cookie(settings, owner))


def upload(client, name, marker):
    response = client.post(
        "/api/files",
        files={"file": (name, b"\x89PNG\r\n\x1a\n" + marker.encode(), "image/png")},
    )
    assert response.status_code == 201
    return response.json()["id"]


def add_job(store, owner, request_id, reference_file_id, candidate_ids, *, status="completed", conversation_id=None):
    request = {
        "request_id": request_id,
        "reference_file_id": reference_file_id,
        "brief": "商品主图",
        "image_type": "main",
        "style": "auto",
        "confirmed_facts": [],
        "sku_label": None,
        "max_iterations": 2,
        "size": "1024x1024",
        "configuration_revision": None,
        "conversation_id": conversation_id,
    }
    job, _ = store.create(owner, request)
    attempts = [
        {
            "index": index,
            "file_id": file_id,
            "image_sha256": f"sha-{index}",
            "quality": {"passed": index == 0, "issues": [f"automatic-{index}"]},
            "accepted": index == 0,
        }
        for index, file_id in enumerate(candidate_ids)
    ]
    return store.update(job["id"], status=status, attempts=attempts, selected=0 if attempts else None)


def test_review_contract_authentication_validation_and_terminal_boundary(review_env):
    client, app, settings, providers, executor = review_env
    reference_id = upload(client, "reference.png", "reference")
    candidate_id = upload(client, "candidate.png", "candidate")
    completed = add_job(app.state.ecommerce_store, "pilot", "completed", reference_id, [candidate_id])
    active = add_job(app.state.ecommerce_store, "pilot", "active", reference_id, [candidate_id], status="reviewing")
    pending = add_job(app.state.ecommerce_store, "pilot", "pending", reference_id, [candidate_id], status="waiting_confirmation")

    client.cookies.clear()
    assert client.post(f"/api/ecommerce-jobs/{completed['id']}/candidates/{candidate_id}/review", json={"decision": "accepted", "version": 1}).status_code == 401
    set_owner(client, settings, "pilot")
    route = f"/api/ecommerce-jobs/{completed['id']}/candidates/{candidate_id}/review"
    assert client.post(route, json={"decision": "maybe", "version": 1}).status_code == 422
    assert client.post(route, json={"decision": "accepted", "version": 0}).status_code == 422
    assert client.post(route, json={"decision": "accepted", "version": True}).status_code == 422
    assert client.post(route, json={"decision": "accepted", "version": 1, "extra": 1}).status_code == 422
    assert client.post(f"/api/ecommerce-jobs/{active['id']}/candidates/{candidate_id}/review", json={"decision": "accepted", "version": 1}).status_code == 409
    assert client.post(f"/api/ecommerce-jobs/{pending['id']}/candidates/{candidate_id}/review", json={"decision": "accepted", "version": 1}).status_code == 409

    set_owner(client, settings, "other")
    assert client.post(route, json={"decision": "accepted", "version": 1}).status_code == 404
    assert providers == [] and executor.submissions == 0


def test_human_acceptance_supersedes_previous_and_reject_clears_current_without_changing_automatic_result(review_env):
    client, app, _settings, providers, executor = review_env
    reference_id = upload(client, "reference.png", "reference-state")
    first_id = upload(client, "first.png", "first")
    second_id = upload(client, "second.png", "second")
    job = add_job(app.state.ecommerce_store, "pilot", "state", reference_id, [first_id, second_id])
    base = f"/api/ecommerce-jobs/{job['id']}/candidates"

    first = client.post(f"{base}/{first_id}/review", json={"decision": "accepted", "version": 1})
    assert first.status_code == 200
    assert first.json()["review_revision"] == 2
    assert first.json()["accepted_file_id"] == first_id
    assert [item["human_review"] for item in first.json()["attempts"]] == ["accepted", "pending"]

    assert client.post(f"{base}/{first_id}/review", json={"decision": "accepted", "version": 1}).status_code == 409
    second = client.post(f"{base}/{second_id}/review", json={"decision": "accepted", "version": 2})
    assert second.status_code == 200
    assert second.json()["review_revision"] == 3
    assert second.json()["accepted_file_id"] == second_id
    assert [item["human_review"] for item in second.json()["attempts"]] == ["superseded", "accepted"]

    non_current = client.post(f"{base}/{first_id}/review", json={"decision": "rejected", "version": 3})
    assert non_current.status_code == 200
    assert non_current.json()["accepted_file_id"] == second_id
    rejected = client.post(f"{base}/{second_id}/review", json={"decision": "rejected", "version": 4})
    payload = rejected.json()
    assert rejected.status_code == 200
    assert payload["review_revision"] == 5
    assert payload["accepted_file_id"] is None
    assert [item["human_review"] for item in payload["attempts"]] == ["rejected", "rejected"]
    assert payload["selected"] == 0 and payload["status"] == "completed"
    assert [item["accepted"] for item in payload["attempts"]] == [True, False]
    assert [item["quality"] for item in payload["attempts"]] == [
        {"passed": True, "issues": ["automatic-0"]},
        {"passed": False, "issues": ["automatic-1"]},
    ]
    assert [(event["actor_id"], event["file_id"], event["decision"], event["revision"]) for event in payload["review_history"]] == [
        ("pilot", first_id, "accepted", 2),
        ("pilot", second_id, "accepted", 3),
        ("pilot", first_id, "rejected", 4),
        ("pilot", second_id, "rejected", 5),
    ]
    assert all(event["at"].endswith("+00:00") for event in payload["review_history"])
    assert providers == [] and executor.submissions == 0


def test_review_revision_is_serialized_and_stale_concurrent_decision_never_replays(review_env):
    client, app, _settings, _providers, _executor = review_env
    reference_id = upload(client, "reference.png", "reference-race")
    candidate_id = upload(client, "candidate.png", "candidate-race")
    job = add_job(app.state.ecommerce_store, "pilot", "race", reference_id, [candidate_id], status="needs_review")
    route = f"/api/ecommerce-jobs/{job['id']}/candidates/{candidate_id}/review"

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda decision: client.post(route, json={"decision": decision, "version": 1}), ["accepted", "rejected"]))

    assert sorted(response.status_code for response in responses) == [200, 409]
    saved = client.get(f"/api/ecommerce-jobs/{job['id']}").json()
    assert saved["review_revision"] == 2
    assert len(saved["review_history"]) == 1
    assert client.post(route, json={"decision": saved["review_history"][0]["decision"], "version": 1}).status_code == 409
    assert client.get(f"/api/ecommerce-jobs/{job['id']}").json()["review_revision"] == 2


def test_file_level_review_updates_every_attempt_with_deduplicated_file_id_once(review_env):
    client, app, _settings, _providers, _executor = review_env
    reference_id = upload(client, "reference.png", "reference-deduplicated")
    duplicated_id = upload(client, "duplicate-a.png", "same-generated-bytes")
    assert upload(client, "duplicate-b.png", "same-generated-bytes") == duplicated_id
    other_id = upload(client, "other.png", "other-generated-bytes")
    job = add_job(app.state.ecommerce_store, "pilot", "deduplicated", reference_id, [duplicated_id, duplicated_id, other_id])
    base = f"/api/ecommerce-jobs/{job['id']}/candidates"

    accepted = client.post(f"{base}/{duplicated_id}/review", json={"decision": "accepted", "version": 1}).json()
    assert accepted["review_revision"] == 2
    assert [attempt["human_review"] for attempt in accepted["attempts"]] == ["accepted", "accepted", "pending"]
    assert len(accepted["review_history"]) == 1
    assert accepted["review_history"][0]["file_id"] == duplicated_id

    selected_other = client.post(f"{base}/{other_id}/review", json={"decision": "accepted", "version": 2}).json()
    assert [attempt["human_review"] for attempt in selected_other["attempts"]] == ["superseded", "superseded", "accepted"]
    rejected_duplicates = client.post(f"{base}/{duplicated_id}/review", json={"decision": "rejected", "version": 3}).json()
    assert rejected_duplicates["review_revision"] == 4
    assert rejected_duplicates["accepted_file_id"] == other_id
    assert [attempt["human_review"] for attempt in rejected_duplicates["attempts"]] == ["rejected", "rejected", "accepted"]
    assert len(rejected_duplicates["review_history"]) == 3

    file_row = next(item for item in client.get("/api/files").json() if item["id"] == duplicated_id)
    duplicate_sources = [source for source in file_row["source_ecommerce_jobs"] if source["id"] == job["id"]]
    assert [source["version"] for source in duplicate_sources] == [1, 2]
    assert all(source["review_status"] == "rejected" and source["review_revision"] == 4 for source in duplicate_sources)


def test_review_rejects_non_candidate_cross_owner_deleted_and_missing_bytes(review_env):
    client, app, settings, _providers, _executor = review_env
    reference_id = upload(client, "reference.png", "reference-files")
    good_id = upload(client, "good.png", "good")
    unrelated_id = upload(client, "unrelated.png", "unrelated")
    deleted_id = upload(client, "deleted.png", "deleted")
    missing_bytes_id = upload(client, "missing.png", "missing")
    job = add_job(app.state.ecommerce_store, "pilot", "files", reference_id, [good_id, deleted_id, missing_bytes_id], status="interrupted")
    set_owner(client, settings, "other")
    other_id = upload(client, "other.png", "other")
    set_owner(client, settings, "pilot")

    with app.state.session_factory() as session:
        session.get(StoredFile, deleted_id).status = FileStatus.DELETED
        missing = session.get(StoredFile, missing_bytes_id)
        FileStore(settings, session).resolve(missing).unlink()
        session.commit()

    base = f"/api/ecommerce-jobs/{job['id']}/candidates"
    for file_id in (unrelated_id, other_id, "does-not-exist", deleted_id, missing_bytes_id):
        assert client.post(f"{base}/{file_id}/review", json={"decision": "accepted", "version": 1}).status_code == 404
    assert client.get(f"/api/ecommerce-jobs/{job['id']}").json()["review_revision"] == 1


def test_detail_and_capabilities_expose_read_only_legacy_review_defaults(review_env):
    client, app, _settings, _providers, _executor = review_env
    reference_id = upload(client, "reference.png", "reference-legacy")
    candidate_id = upload(client, "candidate.png", "candidate-legacy")
    job = add_job(app.state.ecommerce_store, "pilot", "legacy", reference_id, [candidate_id], status="failed_or_uncertain")
    before = app.state.ecommerce_store.get(job["id"], "pilot")

    detail = client.get(f"/api/ecommerce-jobs/{job['id']}").json()
    assert detail["review_revision"] == 1
    assert detail["attempts"][0]["human_review"] == "pending"
    assert client.get("/api/ecommerce-jobs/capabilities").json()["review_available"] is True
    assert app.state.ecommerce_store.get(job["id"], "pilot") == before


def test_file_library_adds_ecommerce_provenance_without_losing_existing_contract(review_env):
    client, app, settings, _providers, _executor = review_env
    reference_id = upload(client, "reference.png", "source-reference")
    candidate_id = upload(client, "candidate.png", "source-candidate")
    standalone_id = upload(client, "standalone.png", "source-standalone")
    with app.state.session_factory() as session:
        session.add(User(id="other", display_name="Other"))
        session.add(Conversation(id="linked-chat", user_id="pilot", title="关联对话"))
        session.add(Conversation(id="other-chat", user_id="other", title="私有对话"))
        session.commit()
    linked = add_job(app.state.ecommerce_store, "pilot", "linked", reference_id, [candidate_id], conversation_id="linked-chat")
    standalone = add_job(app.state.ecommerce_store, "pilot", "standalone", reference_id, [standalone_id], status="needs_review")
    app.state.ecommerce_store.update(linked["id"], review_revision=3, accepted_file_id=candidate_id,
                                     attempts=[{**linked["attempts"][0], "human_review": "accepted"}])
    corrupt = add_job(app.state.ecommerce_store, "pilot", "corrupt-conversation", reference_id, [candidate_id], conversation_id="other-chat")
    set_owner(client, settings, "other")
    private_reference = upload(client, "private-reference.png", "private-reference")
    private_candidate = upload(client, "private-candidate.png", "private-candidate")
    private_job = add_job(app.state.ecommerce_store, "other", "private", private_reference, [private_candidate], conversation_id="other-chat")
    # Corrupt cross-owner file link: it must not surface when the file owner lists their library.
    add_job(app.state.ecommerce_store, "other", "cross-owner-corrupt", private_reference, [candidate_id])
    set_owner(client, settings, "pilot")

    rows = {item["id"]: item for item in client.get("/api/files").json()}
    assert {"source_conversations", "source_tasks", "image_versions", "origin_kind", "file_available", "source_ecommerce_jobs"} <= rows[candidate_id].keys()
    assert rows[candidate_id]["origin_kind"] == "generated_image"
    assert rows[reference_id]["origin_kind"] == "uploaded"
    assert rows[candidate_id]["source_ecommerce_jobs"] == [
        {"id": linked["id"], "role": "candidate", "version": 1, "review_status": "accepted", "review_revision": 3, "job_status": "completed", "generation_mode": "reference"},
        {"id": corrupt["id"], "role": "candidate", "version": 1, "review_status": "pending", "review_revision": 1, "job_status": "completed", "generation_mode": "reference"},
    ]
    assert {source["id"] for source in rows[reference_id]["source_ecommerce_jobs"]} == {linked["id"], standalone["id"], corrupt["id"]}
    assert all(source["role"] == "reference" and source["version"] is None and source["review_status"] is None for source in rows[reference_id]["source_ecommerce_jobs"])
    assert rows[standalone_id]["source_conversations"] == []
    assert rows[candidate_id]["source_conversations"] == [{"id": "linked-chat", "title": "关联对话"}]
    assert private_job["id"] not in json.dumps(rows, ensure_ascii=False)


def test_file_conversation_filter_is_owner_bound_and_returns_only_genuine_sources(review_env):
    client, app, settings, _providers, _executor = review_env
    linked_reference = upload(client, "reference.png", "filter-reference")
    linked_candidate = upload(client, "candidate.png", "filter-candidate")
    standalone_candidate = upload(client, "standalone.png", "filter-standalone")
    with app.state.session_factory() as session:
        session.add(User(id="other", display_name="Other"))
        session.add(Conversation(id="linked-chat", user_id="pilot", title="关联对话"))
        session.add(Conversation(id="other-chat", user_id="other", title="私有对话"))
        session.commit()
    add_job(app.state.ecommerce_store, "pilot", "linked-filter", linked_reference, [linked_candidate], conversation_id="linked-chat")
    add_job(app.state.ecommerce_store, "pilot", "standalone-filter", linked_reference, [standalone_candidate])

    filtered = client.get("/api/files", params={"conversation_id": "linked-chat"})
    assert filtered.status_code == 200
    assert {item["id"] for item in filtered.json()} == {linked_reference, linked_candidate}
    assert client.get("/api/files", params={"conversation_id": "other-chat"}).status_code == 404
    assert client.get("/api/files", params={"conversation_id": "missing-chat"}).status_code == 404

    set_owner(client, settings, "other")
    assert client.get("/api/files", params={"conversation_id": "linked-chat"}).status_code == 404


def test_file_provenance_reads_all_owned_jobs_in_bounded_batches(review_env):
    client, app, _settings, _providers, _executor = review_env
    older_candidate = upload(client, "older-candidate.png", "older-candidate-over-batch-boundary")
    reference_id = upload(client, "reference.png", "batch-reference")
    for index in range(1000):
        add_job(app.state.ecommerce_store, "pilot", f"filler-{index}", reference_id, [])
    target = add_job(app.state.ecommerce_store, "pilot", "after-first-batch", reference_id, [older_candidate])

    row = next(item for item in client.get("/api/files").json() if item["id"] == older_candidate)

    assert row["origin_kind"] == "generated_image"
    assert row["source_ecommerce_jobs"] == [
        {"id": target["id"], "role": "candidate", "version": 1, "review_status": "pending", "review_revision": 1, "job_status": "completed", "generation_mode": "reference"}
    ]
