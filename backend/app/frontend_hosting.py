from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from app.config import Settings


HTML_CACHE_CONTROL = "no-store"
ASSET_CACHE_CONTROL = "public, max-age=0, must-revalidate"
STATIC_PREFIXES = {"assets", "pages"}


def register_frontend_routes(app: FastAPI, settings: Settings) -> None:
    legacy_dir = settings.frontend_dist_dir.resolve()
    selected_dir = (
        settings.frontend_next_dist_dir.resolve()
        if settings.frontend_next_dist_dir is not None
        else legacy_dir
    )

    @app.get("/legacy", include_in_schema=False)
    def legacy_redirect() -> RedirectResponse:
        return RedirectResponse(url="/legacy/", status_code=307)

    @app.get("/legacy/{legacy_path:path}", include_in_schema=False)
    def legacy_frontend(legacy_path: str):
        return _serve_frontend_path(legacy_dir, legacy_path)

    @app.get("/{frontend_path:path}", include_in_schema=False)
    def selected_frontend(frontend_path: str):
        if frontend_path == "api" or frontend_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        return _serve_frontend_path(selected_dir, frontend_path)


def _serve_frontend_path(frontend_dir: Path, relative_path: str):
    if not _is_safe_relative_path(relative_path):
        raise HTTPException(status_code=404, detail="Not Found")

    requested = (frontend_dir / relative_path).resolve()
    if not requested.is_relative_to(frontend_dir) or _has_hidden_resolved_part(
        frontend_dir, requested
    ):
        raise HTTPException(status_code=404, detail="Not Found")

    if relative_path and requested.is_file():
        return _file_response(requested)

    if _looks_like_static_resource(relative_path):
        raise HTTPException(status_code=404, detail="Not Found")

    index = (frontend_dir / "index.html").resolve()
    if not index.is_relative_to(frontend_dir) or _has_hidden_resolved_part(frontend_dir, index):
        raise HTTPException(status_code=404, detail="Not Found")
    if not index.is_file():
        return _frontend_not_built()
    return _file_response(index)


def _is_safe_relative_path(relative_path: str) -> bool:
    if "\x00" in relative_path:
        return False
    normalized = relative_path.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    return not any(part == ".." or part.startswith(".") for part in parts)


def _has_hidden_resolved_part(frontend_dir: Path, requested: Path) -> bool:
    try:
        relative_parts = requested.relative_to(frontend_dir).parts
    except ValueError:
        return True
    return any(part.startswith(".") for part in relative_parts)


def _looks_like_static_resource(relative_path: str) -> bool:
    normalized = relative_path.replace("\\", "/").strip("/")
    if not normalized:
        return False
    parts = normalized.split("/")
    return parts[0] in STATIC_PREFIXES or bool(Path(parts[-1]).suffix)


def _file_response(path: Path) -> FileResponse:
    cache_control = HTML_CACHE_CONTROL if path.suffix.lower() == ".html" else ASSET_CACHE_CONTROL
    return FileResponse(path, headers={"Cache-Control": cache_control})


def _frontend_not_built() -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "error": {
                "code": "frontend_not_built",
                "message": "Frontend build is missing; run npm run build",
                "retryable": False,
                "details": {},
            }
        },
    )
