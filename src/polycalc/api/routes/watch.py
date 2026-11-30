"""Avisos e gatilho por e-mail (E16-S02, E16-S03)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ...pipeline import notify, watcher
from ...pipeline.mail import MailBox
from ...services import access
from ...services.errors import ServiceError

router = APIRouter(tags=["watch"])


class ReadIn(BaseModel):
    ids: list[str] | None = None


class MailIn(BaseModel):
    host: str
    user: str
    password: str
    port: int = 993
    folder: str = "INBOX"


def _visible(request: Request) -> set[str]:
    user = getattr(request.state, "user", None)
    with request.app.state.db.session() as s:
        return {p.uid for p in s.scalars(access.visible_projects(user.user_uid if user else None))}


@router.get("/notifications")
def list_notifications(request: Request):
    return notify.list_for(request.app.state.settings, _visible(request))


@router.post("/notifications/read")
def read_notifications(body: ReadIn, request: Request):
    return {"marked": notify.mark_read(request.app.state.settings, body.ids, _visible(request))}


@router.get("/watch/mail")
def mail_status(request: Request):
    box = getattr(request.app.state, "mailbox", None)
    return box.public() if box else {"configured": False}


@router.post("/watch/mail")
def mail_set(body: MailIn, request: Request):
    if not body.host.strip() or not body.user.strip() or not body.password:
        raise ServiceError("Informe servidor, usuário e senha do e-mail.")
    request.app.state.mailbox = MailBox(body.host.strip(), body.user.strip(), body.password, body.port, body.folder or "INBOX")
    return request.app.state.mailbox.public()


@router.delete("/watch/mail")
def mail_clear(request: Request):
    request.app.state.mailbox = None
    return {"configured": False}


@router.get("/watch/schedule")
def schedule_get(request: Request):
    return watcher.load_schedule(request.app.state.settings)


@router.put("/watch/schedule")
def schedule_put(values: dict, request: Request):
    try:
        return watcher.save_schedule(request.app.state.settings, values)
    except ValueError as exc:
        raise ServiceError(str(exc)) from exc
