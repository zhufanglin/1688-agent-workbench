from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timezone

from app.config import Settings


COOKIE_NAME = "agent_session"


def _secret(settings: Settings) -> bytes:
    return settings.safety_hash_secret.get_secret_value().encode("utf-8")


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def create_session_cookie(settings: Settings, user_id: str, *, now: datetime | None = None) -> str:
    issued = now or datetime.now(timezone.utc)
    payload = {"uid": user_id, "exp": int(issued.timestamp()) + settings.session_ttl_seconds}
    body = _encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(_secret(settings), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{signature}"


def read_session_cookie(settings: Settings, value: str | None, *, now: datetime | None = None) -> str | None:
    if not value or "." not in value:
        return None
    body, signature = value.rsplit(".", 1)
    expected = hmac.new(_secret(settings), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not secrets.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_decode(body))
        expires_at = int(payload["exp"])
        user_id = str(payload["uid"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    current = now or datetime.now(timezone.utc)
    return user_id if expires_at > int(current.timestamp()) else None


def verify_access_token(settings: Settings, supplied: str) -> bool:
    expected = settings.internal_access_token.get_secret_value()
    return secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def safety_identifier(settings: Settings, user_id: str) -> str:
    return hmac.new(_secret(settings), user_id.encode("utf-8"), hashlib.sha256).hexdigest()


def _extra_login_users(settings: Settings) -> list[dict[str, str]]:
    """解析 LOGIN_USERS（多账号凭据）。JSON 坏了就当没有 —— 登录兜底回主账号，
    不能因为一行配置写错把整个登录打挂。"""
    raw = (settings.login_users or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [
        item for item in parsed
        if isinstance(item, dict)
        and isinstance(item.get("username"), str) and item["username"]
        and isinstance(item.get("password"), str) and item["password"]
        and isinstance(item.get("user_id"), str) and item["user_id"]
    ]


def resolve_login_user_id(
    settings: Settings, username: str | None, password: str | None,
    access_token: str | None = None,
) -> str | None:
    """登录凭据 → user_id。主账号对 pilot；其他账号查 LOGIN_USERS。
    返回 None = 凭据无效。"""
    if settings.login_username is not None:
        if settings.login_password is None:
            return None
        user_ok = secrets.compare_digest((username or "").encode(), settings.login_username.encode())
        password_ok = secrets.compare_digest((password or "").encode(), settings.login_password.get_secret_value().encode())
        if user_ok and password_ok:
            return "pilot"
        for entry in _extra_login_users(settings):
            user_ok = secrets.compare_digest((username or "").encode(), entry["username"].encode())
            password_ok = secrets.compare_digest((password or "").encode(), entry["password"].encode())
            if user_ok and password_ok:
                return entry["user_id"]
        return None
    return "pilot" if verify_access_token(settings, access_token or "") else None


def verify_login(settings: Settings, username: str | None, password: str | None, access_token: str | None = None) -> bool:
    return resolve_login_user_id(settings, username, password, access_token) is not None
