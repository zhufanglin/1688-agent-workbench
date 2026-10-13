from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def make_settings(
    tmp_path: Path,
    *,
    legacy_dist: Path,
    next_dist: Path | None = None,
    access_token: str = "step8-isolated-access-token",
):
    from app.config import Settings

    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=legacy_dist,
        frontend_next_dist_dir=next_dist,
        internal_access_token=access_token,
        safety_hash_secret="step8-isolated-safety-secret",
        session_required=False,
    )


def write_dist(
    directory: Path,
    *,
    shell: str,
    asset_name: str = "app-reference.js",
    asset_body: str = "window.step8 = true",
) -> None:
    (directory / "assets").mkdir(parents=True)
    (directory / "index.html").write_text(shell, encoding="utf-8")
    (directory / "assets" / asset_name).write_text(asset_body, encoding="utf-8")


def test_opted_in_next_dist_owns_root_and_serves_pages_and_root_assets(tmp_path: Path) -> None:
    """Ignoring frontend_next_dist_dir would expose the legacy shell at root."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell='<script src="./assets/app-reference.js"></script>legacy')
    write_dist(
        next_dist,
        shell='<script src="/assets/app-A1b2C3d4.js"></script>next',
        asset_name="app-A1b2C3d4.js",
        asset_body="window.nextShell = true",
    )
    (next_dist / "pages").mkdir()
    (next_dist / "pages" / "generator.html").write_text(
        "<main>generator iframe page</main>", encoding="utf-8"
    )
    app = create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))

    with TestClient(app) as client:
        root = client.get("/")
        page = client.get("/pages/generator.html")
        asset = client.get("/assets/app-A1b2C3d4.js")

    assert root.status_code == 200
    assert root.text.endswith("next")
    assert page.status_code == 200
    assert page.text == "<main>generator iframe page</main>"
    assert asset.status_code == 200
    assert asset.text == "window.nextShell = true"


def test_legacy_redirect_index_relative_asset_and_api_isolation(tmp_path: Path) -> None:
    """Routing legacy files through the root SPA would return HTML instead of its asset."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell='<script src="./assets/app-reference.js"></script>legacy')
    write_dist(next_dist, shell="<main>next</main>")
    app = create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))

    with TestClient(app) as client:
        redirect = client.get("/legacy", follow_redirects=False)
        index = client.get("/legacy/")
        asset = client.get("/legacy/assets/app-reference.js")
        legacy_hash_shell = client.get("/legacy/", params={"route": "#/dashboard"})
        missing_api = client.get("/api/step8-does-not-exist")

    assert redirect.status_code in {307, 308}
    assert redirect.headers["location"] == "/legacy/"
    assert index.status_code == 200
    assert index.text.endswith("legacy")
    assert asset.status_code == 200
    assert asset.text == "window.step8 = true"
    assert legacy_hash_shell.text.endswith("legacy")
    assert missing_api.status_code == 404
    assert missing_api.json()["error"]["code"] == "route_not_found"


def test_explicit_missing_next_dist_fails_closed_instead_of_serving_legacy(tmp_path: Path) -> None:
    """Falling back to legacy after an explicit next opt-in would hide a broken deployment."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    write_dist(legacy, shell="<main>legacy must not leak</main>")
    settings = make_settings(
        tmp_path,
        legacy_dist=legacy,
        next_dist=tmp_path / "missing-next-dist",
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "frontend_not_built"
    assert "legacy must not leak" not in response.text


@pytest.mark.parametrize(
    "url",
    [
        "/assets/missing.js",
        "/pages/missing.html",
        "/missing.css",
        "/legacy/assets/missing.js",
        "/legacy/missing.png",
    ],
)
def test_missing_static_resources_return_404_not_spa_html(tmp_path: Path, url: str) -> None:
    """A missing resource must not receive a successful HTML shell response."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell="<main>legacy shell</main>")
    write_dist(next_dist, shell="<main>next shell</main>")

    with TestClient(
        create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))
    ) as client:
        response = client.get(url)

    assert response.status_code == 404
    assert "shell" not in response.text


def test_html_is_no_store_and_assets_require_revalidation(tmp_path: Path) -> None:
    """Without explicit cache policy, browsers can retain stale application shells."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell="<main>legacy</main>")
    write_dist(next_dist, shell="<main>next</main>")
    (next_dist / "pages").mkdir()
    (next_dist / "pages" / "frame.html").write_text("<main>frame</main>", encoding="utf-8")

    with TestClient(
        create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))
    ) as client:
        root = client.get("/")
        frame = client.get("/pages/frame.html")
        legacy_index = client.get("/legacy/")
        next_asset = client.get("/assets/app-reference.js")
        legacy_asset = client.get("/legacy/assets/app-reference.js")

    assert root.headers["cache-control"] == "no-store"
    assert frame.headers["cache-control"] == "no-store"
    assert legacy_index.headers["cache-control"] == "no-store"
    for response in (next_asset, legacy_asset):
        assert response.headers["cache-control"] == "public, max-age=0, must-revalidate"
        assert "immutable" not in response.headers["cache-control"]


@pytest.mark.parametrize(
    "url",
    [
        "/.env",
        "/assets/.private.js",
        "/legacy/.secret",
        "/legacy/assets/.private.js",
        "/%2e%2e/outside-secret.txt",
        "/legacy/%2e%2e/outside-secret.txt",
        "/assets/bad%00.js",
    ],
)
def test_traversal_and_dotfiles_are_not_exposed(tmp_path: Path, url: str) -> None:
    """Removing path containment or hidden-segment checks would expose controlled secrets."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell="<main>legacy</main>")
    write_dist(next_dist, shell="<main>next</main>")
    (legacy / ".secret").write_text("legacy-secret", encoding="utf-8")
    (legacy / "assets" / ".private.js").write_text("legacy-private", encoding="utf-8")
    (next_dist / ".env").write_text("next-secret", encoding="utf-8")
    (next_dist / "assets" / ".private.js").write_text("next-private", encoding="utf-8")
    (tmp_path / "outside-secret.txt").write_text("outside-secret", encoding="utf-8")

    with TestClient(
        create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))
    ) as client:
        response = client.get(url)

    assert response.status_code == 404
    assert "secret" not in response.text
    assert "private" not in response.text


@pytest.mark.parametrize(
    ("next_enabled", "expected_location"),
    [(False, "/#/dashboard"), (True, "/#generator")],
)
def test_browser_login_uses_shell_specific_fixed_target(
    tmp_path: Path,
    next_enabled: bool,
    expected_location: str,
) -> None:
    """Selecting the new shell must change only the fixed post-login landing target."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell="<main>legacy</main>")
    write_dist(next_dist, shell="<main>next</main>")
    token = "step8-browser-login-token"
    settings = make_settings(
        tmp_path,
        legacy_dist=legacy,
        next_dist=next_dist if next_enabled else None,
        access_token=token,
    )

    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/session/browser-login",
            data={"access_token": token, "redirect": "https://attacker.invalid/leak"},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == expected_location
    assert token not in response.text
    assert token not in response.headers["location"]
    assert "attacker.invalid" not in response.headers["location"]


@pytest.mark.parametrize("target_kind", ["external", "hidden"])
@pytest.mark.parametrize("link_mode", ["native", "simulated_resolution"])
@pytest.mark.parametrize("url", ["/", "/legacy/", "/generator", "/legacy/generator", "/index.html", "/legacy/index.html"])
def test_symlinked_index_obeys_containment_and_hidden_policy(tmp_path: Path, target_kind: str, url: str, link_mode: str, monkeypatch) -> None:
    """Fallback must not bypass the resolved-target checks used for direct files."""
    from fastapi import FastAPI
    from app.frontend_hosting import register_frontend_routes

    dist = tmp_path / "dist"
    dist.mkdir()
    target = tmp_path / "outside.html" if target_kind == "external" else dist / ".private.html"
    target.write_text("isolated forbidden fixture", encoding="utf-8")
    if link_mode == "native":
        try:
            (dist / "index.html").symlink_to(target)
        except OSError as error:
            pytest.skip(f"Cannot create Windows symlink: {error!r}; winerror={error.winerror}")
        if not (dist / "index.html").is_symlink():
            # Some Windows setups (and sandboxed file layers) accept symlink_to()
            # but leave a regular file behind. The containment policy cannot be
            # exercised through a link that was never created, so say so instead
            # of reporting a false failure; the simulated branch still covers it.
            pytest.skip("符号链接未被真正创建（权限或沙箱文件层拦截），原生分支无法验证")
    else:
        # Explicit simulation is separate from real symlink coverage (which may skip).
        (dist / "index.html").write_text("isolated forbidden fixture", encoding="utf-8")
        original_resolve = Path.resolve
        def resolve(path, *args, **kwargs):
            return target if path == dist / "index.html" else original_resolve(path, *args, **kwargs)
        monkeypatch.setattr(Path, "resolve", resolve)
    app = FastAPI()
    register_frontend_routes(app, make_settings(tmp_path, legacy_dist=dist, next_dist=dist))
    with TestClient(app) as client:
        response = client.get(url)
    assert response.status_code == 404
    assert "isolated forbidden fixture" not in response.text
