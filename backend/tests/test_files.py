from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def build_app(tmp_path: Path, *, max_upload_bytes: int = 52_428_800):
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
        max_upload_bytes=max_upload_bytes,
    )
    return create_app(settings, model_gateway_factory=lambda _: None)


def test_valid_png_is_stored_and_downloadable(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    png = b"\x89PNG\r\n\x1a\n" + b"pilot-image-bytes"

    with TestClient(app) as client:
        uploaded = client.post(
            "/api/files",
            files={"file": ("main.png", png, "image/png")},
        )
        downloaded = client.get(f"/api/files/{uploaded.json()['id']}/content")

    assert uploaded.status_code == 201
    assert uploaded.json()["status"] == "ready"
    assert uploaded.json()["sha256"]
    assert downloaded.status_code == 200
    assert downloaded.content == png


def test_png_extension_with_text_body_is_rejected(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    with TestClient(app) as client:
        response = client.post(
            "/api/files",
            files={"file": ("fake.png", b"plain text", "image/png")},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "file_signature_mismatch"
    assert list((tmp_path / "storage" / "tmp").glob("*.part")) == []


def test_upload_over_server_limit_is_rejected_and_temp_file_removed(tmp_path: Path) -> None:
    app = build_app(tmp_path, max_upload_bytes=10)
    with TestClient(app) as client:
        response = client.post(
            "/api/files",
            files={"file": ("large.png", b"\x89PNG\r\n\x1a\n12345", "image/png")},
        )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"
    assert list((tmp_path / "storage" / "tmp").glob("*.part")) == []


def test_files_are_visible_and_mutable_only_by_their_owner(tmp_path: Path) -> None:
    from app.domain.models import User
    from app.services.session_service import COOKIE_NAME, create_session_cookie

    app = build_app(tmp_path)
    app.state.settings.session_required = True
    png = b"\x89PNG\r\n\x1a\n" + b"owner-isolation"
    with TestClient(app) as client:
        with app.state.session_factory() as session:
            session.add(User(id="other", display_name="Other"))
            session.commit()

        client.cookies.set(COOKIE_NAME, create_session_cookie(app.state.settings, "pilot"))
        pilot_upload = client.post(
            "/api/files",
            files={"file": ("pilot.png", png, "image/png")},
        )
        pilot_file_id = pilot_upload.json()["id"]

        client.cookies.set(COOKIE_NAME, create_session_cookie(app.state.settings, "other"))
        other_upload = client.post(
            "/api/files",
            files={"file": ("other.png", png, "image/png")},
        )
        listed = client.get("/api/files")
        metadata = client.get(f"/api/files/{pilot_file_id}")
        downloaded = client.get(f"/api/files/{pilot_file_id}/content")
        deleted = client.delete(f"/api/files/{pilot_file_id}")

    assert pilot_upload.status_code == 201
    assert other_upload.status_code == 201
    assert [item["id"] for item in listed.json()] == [other_upload.json()["id"]]
    assert metadata.status_code == 404
    assert downloaded.status_code == 404
    assert deleted.status_code == 404
