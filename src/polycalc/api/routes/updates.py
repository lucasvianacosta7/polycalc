"""Atualizações do PolyCalc e dos pacotes (E20)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from ...services import lab_update, updates
from ...services.errors import ServiceError

router = APIRouter(tags=["atualizações"])


class UpdateSettingsIn(BaseModel):
    auto: bool | None = None


class RollbackIn(BaseModel):
    confirm_data_loss: bool = False


def _maintainer(request: Request) -> bool:
    user = getattr(request.state, "user", None)
    return updates.is_maintainer(request.app.state.settings, user.user_uid if user else None)


def _require_maintainer(request: Request) -> None:
    """Atualizar muda o programa de todos neste computador: só quem o mantém (marcado pelo terminal)."""
    if not _maintainer(request):
        raise ServiceError("Só quem mantém o PolyCalc neste computador atualiza o programa. No terminal: "
                           "polycalc user maintainer \"SEU NOME\".", code="NOT_MAINTAINER", status_code=403)


@router.get("/updates/program")
def program(request: Request, fetch: bool = True):
    settings = request.app.state.settings
    return {**updates.public_status(updates.program_status(settings, fetch=fetch), _maintainer(request)),
            "settings": updates.load_settings(settings)}


def _layout() -> lab_update.Layout:
    layout = lab_update.Layout.from_env()
    if layout is None:
        raise ServiceError("Este PolyCalc não foi instalado pelo instalador: atualize pelo git.", code="NOT_INSTALLED")
    return layout


def _no_active_jobs(request: Request) -> None:
    from ...db.models import Job

    with request.app.state.db.session() as s:
        busy = s.query(Job).filter(Job.status.in_(("running", "queued"))).count()
    if busy:
        raise ServiceError(f"Há {busy} tarefa(s) em andamento: espere terminarem antes de atualizar.",
                           code="UPDATE_BUSY", status_code=409)


def _restart_if_installed(result: dict) -> dict:
    if result.get("restart") and lab_update.Layout.from_env() is not None:
        lab_update.schedule_restart()
    return result


@router.post("/updates/program/apply")
def apply(request: Request):
    _require_maintainer(request)
    if lab_update.Layout.from_env() is not None:
        _no_active_jobs(request)
    return _restart_if_installed(updates.apply_update(request.app.state.settings))


@router.post("/updates/program/rollback")
def rollback(body: RollbackIn, request: Request):
    _require_maintainer(request)
    layout = _layout()
    _no_active_jobs(request)
    with request.app.state.db.engine.connect() as conn:
        try:
            revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        except Exception:  # noqa: BLE001 - banco sem tabela de versão: trata como migrado
            revision = None
    return _restart_if_installed(lab_update.request_rollback(layout, revision,
                                                                 confirm_data_loss=body.confirm_data_loss))


@router.get("/updates/packages")
def packages():
    return updates.package_status()


@router.put("/updates/settings")
def save(body: UpdateSettingsIn, request: Request):
    _require_maintainer(request)
    return updates.save_settings(request.app.state.settings, body.model_dump(exclude_none=True))
