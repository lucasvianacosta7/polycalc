"""Pesquisadores do PolyCalc: cadastro, senha e login (E11-S01, ADR-006, D18).

A senha só existe como hash ``scrypt`` (stdlib), no formato ``scrypt$n$r$p$salt$hash`` (base64). A comparação é
em tempo constante. Nada aqui grava ou registra a senha em texto.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import User
from ..db.models import utcnow
from .errors import ServiceError

MIN_PASSWORD = 10
_N, _R, _P = 2 ** 14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b64 = lambda raw: base64.b64encode(raw).decode("ascii")  # noqa: E731
    return f"scrypt${_N}${_R}${_P}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                                dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def user_dict(user: User) -> dict:
    return {"uid": user.uid, "name": user.name}


def _validate(name: str, password: str) -> str:
    clean = " ".join((name or "").split())
    if not clean:
        raise ServiceError("Informe o nome do pesquisador.", code="NAME_REQUIRED")
    if len(password or "") < MIN_PASSWORD:
        raise ServiceError(f"Pelo menos {MIN_PASSWORD} caracteres na senha.", code="PASSWORD_TOO_SHORT")
    return clean


def find(s: Session, name: str) -> User | None:
    return s.scalar(select(User).where(User.name_key == name_key(name or "")))


def register(s: Session, name: str, password: str) -> User:
    clean = _validate(name, password)
    if find(s, clean):
        raise ServiceError("Já existe um pesquisador com esse nome.", code="NAME_TAKEN", status_code=409)
    user = User(name=clean, name_key=name_key(clean), password_hash=hash_password(password), last_login_at=utcnow())
    s.add(user)
    s.flush()
    return user


def authenticate(s: Session, name: str, password: str) -> User:
    user = find(s, name)
    # Mesma mensagem e mesmo custo para nome inexistente e senha errada (o nome vem de uma lista, mas não arriscamos).
    stored = user.password_hash if user else hash_password(secrets.token_hex(8))
    if not verify_password(password or "", stored) or user is None:
        raise ServiceError("Senha incorreta.", code="BAD_CREDENTIALS", status_code=401)
    user.last_login_at = utcnow()
    return user


def list_names(s: Session) -> list[dict]:
    return [user_dict(u) for u in s.scalars(select(User).order_by(User.name_key))]


def reset_password(s: Session, name: str, password: str) -> User:
    user = find(s, name)
    if user is None:
        raise ServiceError(f"Pesquisador não encontrado: {name}", code="NOT_FOUND", status_code=404)
    _validate(user.name, password)
    user.password_hash = hash_password(password)
    return user
