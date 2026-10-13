from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.domain.models import AuditLog, User
from app.services.session_service import COOKIE_NAME, create_session_cookie, read_session_cookie, resolve_login_user_id, verify_login


router = APIRouter()


class LoginRequest(BaseModel):
    username: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=1024)
    access_token: str | None = Field(default=None, max_length=1024)


def user_payload(user: User) -> dict:
    return {"id": user.id, "display_name": user.display_name, "role": "内部试用操作员"}


@router.post("")
def login(payload: LoginRequest, request: Request, response: Response):
    settings = request.app.state.settings
    user_id = resolve_login_user_id(settings, payload.username, payload.password, payload.access_token)
    if user_id is None:
        raise HTTPException(status_code=401, detail={"code": "invalid_access_token", "message": "账号或密码错误", "retryable": False, "details": {}})
    with request.app.state.session_factory() as session:
        user = session.get(User, user_id)
        if user is None:
            # 凭据对但用户不存在 = .env 里配了 LOGIN_USERS 却没建账号 ——
            # 明确报"未开通"，别假装成密码错误让人反复试。
            raise HTTPException(status_code=401, detail={"code": "user_not_provisioned", "message": "账号未开通，请联系管理员", "retryable": False, "details": {}})
        response.set_cookie(
            COOKIE_NAME,
            create_session_cookie(settings, user.id),
            max_age=settings.session_ttl_seconds,
            httponly=True,
            samesite="strict",
            # 走 HTTPS 部署时要设成 True（SESSION_COOKIE_SECURE=true），
            # 否则浏览器在明文连接上也会把它发出去。默认 False 是为了
            # 本机 http://127.0.0.1 的单机试用 —— 那种环境下设 True 会直接登不上。
            secure=bool(settings.session_cookie_secure),
            path="/",
        )
        session.add(AuditLog(actor_id=user.id, action="session.login", target_type="session", target_id=user.id, details_json={}))
        session.commit()
        return {"authenticated": True, "user": user_payload(user)}


@router.post("/browser-login")
def browser_login(
    request: Request,
    username: Annotated[str | None, Form()] = None,
    password: Annotated[str | None, Form()] = None,
    access_token: Annotated[str | None, Form()] = None,
):
    settings = request.app.state.settings
    user_id = resolve_login_user_id(settings, username, password, access_token)
    if user_id is None:
        return HTMLResponse(
            status_code=401,
            content="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
            <title>账号或密码错误</title><body style="font-family:system-ui;padding:48px">
            <h1>账号或密码错误</h1><p>请返回登录页，检查账号和密码后重新输入。</p>
            <button onclick="history.back()">返回登录页</button></body></html>""",
        )
    with request.app.state.session_factory() as session:
        user = session.get(User, user_id)
        if user is None:
            return HTMLResponse(status_code=401, content="账号未开通，请联系管理员")
        login_target = "/#generator" if settings.frontend_next_dist_dir is not None else "/#/dashboard"
        response = RedirectResponse(url=login_target, status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(
            COOKIE_NAME,
            create_session_cookie(settings, user.id),
            max_age=settings.session_ttl_seconds,
            httponly=True,
            samesite="strict",
            # 走 HTTPS 部署时要设成 True（SESSION_COOKIE_SECURE=true），
            # 否则浏览器在明文连接上也会把它发出去。默认 False 是为了
            # 本机 http://127.0.0.1 的单机试用 —— 那种环境下设 True 会直接登不上。
            secure=bool(settings.session_cookie_secure),
            path="/",
        )
        session.add(AuditLog(actor_id=user.id, action="session.login", target_type="session", target_id=user.id, details_json={"source": "desktop_login"}))
        session.commit()
        return response


@router.get("")
def current_session(request: Request):
    settings = request.app.state.settings
    user_id = "pilot" if not settings.session_required else read_session_cookie(settings, request.cookies.get(COOKIE_NAME))
    if user_id is None:
        raise HTTPException(status_code=401, detail={"code": "session_required", "message": "请先登录", "retryable": False, "details": {}})
    with request.app.state.session_factory() as session:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=401, detail={"code": "session_required", "message": "登录状态已失效", "retryable": False, "details": {}})
        return {"authenticated": True, "user": user_payload(user)}


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response):
    settings = request.app.state.settings
    user_id = "pilot" if not settings.session_required else read_session_cookie(settings, request.cookies.get(COOKIE_NAME))
    if user_id:
        with request.app.state.session_factory() as session:
            session.add(AuditLog(actor_id=user_id, action="session.logout", target_type="session", target_id=user_id, details_json={}))
            session.commit()
    response.delete_cookie(COOKIE_NAME, path="/", samesite="strict")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
