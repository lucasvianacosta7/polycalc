"""Rotas de entrada do pesquisador (E11-S01). Ficam fora da exigência de sessão do middleware."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ...services import users
from ...services.errors import ServiceError
from ...services.sessions import COOKIE
from ..deps import get_session

router = APIRouter(prefix="/auth", tags=["pesquisadores"])


class Credentials(BaseModel):
    name: str = ""
    password: str = ""


def _start(request: Request, response: Response, user) -> dict:
    token = request.app.state.sessions.create(user.uid, user.name)
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/")
    return users.user_dict(user)


@router.get("/users")
def list_users(s: Session = Depends(get_session)):
    """Só os nomes, para a lista da tela de entrada."""
    return users.list_names(s)


@router.post("/register", status_code=201)
def register(body: Credentials, request: Request, response: Response, s: Session = Depends(get_session)):
    return _start(request, response, users.register(s, body.name, body.password))


@router.post("/login")
def login(body: Credentials, request: Request, response: Response, s: Session = Depends(get_session)):
    throttle = request.app.state.login_throttle
    key = users.name_key(body.name)
    # Só nome cadastrado conta (a lista já é pública em /users); a conferência da senha é igual para todos.
    known = users.find(s, body.name) is not None
    wait = throttle.begin(key) if known else 0
    if wait:
        message = f"Muitas tentativas com senha errada. Espere {math.ceil(wait / 60)} min e tente de novo."
        return JSONResponse(status_code=429, headers={"Retry-After": str(wait)},
                            content={"error": {"message": message, "code": "TOO_MANY_ATTEMPTS", "detail": str(wait)}})
    try:
        user = users.authenticate(s, body.name, body.password)
    except Exception as exc:
        if known and not (isinstance(exc, ServiceError) and exc.code == "BAD_CREDENTIALS"):
            throttle.cancel(key)
        raise
    throttle.succeeded(key)
    return _start(request, response, user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    request.app.state.sessions.end(request.cookies.get(COOKIE))
    from ...pipeline import environment as env

    env.lock_all()  # sair do PolyCalc apaga as credenciais de cluster desta sessão
    response.delete_cookie(COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/me")
def me(request: Request):
    state, info = request.app.state.sessions.lookup(request.cookies.get(COOKIE))
    if info is None:
        raise ServiceError("Entre com seu nome e senha.", code="SESSION_EXPIRED" if state == "expired" else "AUTH_REQUIRED",
                           status_code=401)
    return {"uid": info.user_uid, "name": info.name, "idle_seconds": int(request.app.state.sessions.idle_seconds)}
