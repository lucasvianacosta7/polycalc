"""Aplicação FastAPI: API REST em ``/api`` e interface web estática em ``/``."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..chem import ChemistryUnavailable
from ..config import Settings, load_settings
from ..db import Database, Job
from ..db.models import utcnow
from ..db.migrate import ensure_schema
from ..logs import configure_logging
from ..pipeline import environment as env
from ..runners import LocalRunner, Runner
from ..services import access
from ..services import analysis as analysis_service
from ..services.errors import ServiceError
from ..services.sessions import COOKIE, LoginThrottle, SessionStore
from .routes import analysis, auth, calculations, datasets, manuals, meta, pipeline, plans, structures, timing, updates, watch

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
_STATE_CHANGING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_PORTS = {"http": 80, "https": 443}


def allowed_hosts(bind_host: str, port: int) -> set[str]:
    """Valores de ``Host`` aceitos: o endereço do servidor e os nomes de loopback, na mesma porta."""
    names = {"127.0.0.1", "localhost", "[::1]", bind_host.lower()}
    return {f"{name}:{port}" for name in names}


def request_origin(headers: Mapping[str, str]) -> tuple[str, str] | None:
    """``(esquema, host:porta)`` de ``Origin`` (ou ``Referer``); ``("null", "null")`` para ``Origin: null``."""
    raw = headers.get("origin") or headers.get("referer")
    if not raw:
        return None
    if raw.strip().lower() == "null":
        return ("null", "null")
    parts = urlsplit(raw)
    host = f"[{parts.hostname}]" if parts.hostname and ":" in parts.hostname else parts.hostname
    port = parts.port or _DEFAULT_PORTS.get(parts.scheme)
    return (parts.scheme, f"{host}:{port}")


def is_state_changing(method: str) -> bool:
    return method.upper() in _STATE_CHANGING


# Rotas da API que funcionam sem sessão (E11-S01). /me e /logout tratam a sessão por conta própria.
OPEN_API = frozenset({"/api/health", "/api/auth/users", "/api/auth/register", "/api/auth/login", "/api/auth/logout",
                      "/api/auth/me"})


# Upgrade v1.1, lacuna 6. Referrer-Policy é same-origin, não no-referrer: com no-referrer o navegador manda
# "Origin: null" nos POST e a checagem de origem do ADR-003 recusaria a própria página. Estilo inline fica liberado
# porque o SVG do RDKit entra com atributos style; script inline, não.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
# /docs e /redoc do FastAPI carregam o Swagger de uma CDN; ali vale só o resto dos cabeçalhos.
_DOCS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})


def _unauthorized(code: str) -> JSONResponse:
    message = ("Sua sessão terminou por inatividade. Entre de novo." if code == "SESSION_EXPIRED"
               else "Entre com seu nome e senha.")
    return JSONResponse(status_code=401, content={"error": {"message": message, "code": code, "detail": None}})


def _forbidden(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=403, content={"error": {"message": message, "code": code, "detail": None}})


ORPHAN_MESSAGE = "interrompido: o PolyCalc foi fechado"


def fail_orphan_jobs(db: Database) -> int:
    """Tarefas que estavam em andamento (ou na fila, que só existe na memória) quando o app fechou viram ``failed``."""
    with db.session() as s:
        orphans = s.query(Job).filter(Job.status.in_(("running", "queued"))).all()
        for job in orphans:
            job.status, job.message, job.finished_at = "failed", ORPHAN_MESSAGE, utcnow()
            job.log = [*(job.log or []), ORPHAN_MESSAGE]
        return len(orphans)


def create_app(settings: Settings | None = None, runner: Runner | None = None,
               hosts: set[str] | None = None, watch_interval: float | None = None) -> FastAPI:
    """``hosts`` substitui os valores de ``Host`` aceitos (os testes passam ``testserver``). ``watch_interval``: segundos
    entre os despertares do vigia (padrão 60, ``POLYCALC_WATCH_SECONDS``; 0 desliga). Despertar não acessa o cluster: a
    consulta acontece ao abrir, pelo e-mail ou na agenda espaçada configurada em Ambiente."""
    settings = settings or load_settings()
    accepted = {h.lower() for h in (hosts or allowed_hosts(settings.host, settings.port))}
    configure_logging(settings)
    # padrões do laboratório vêm de um pacote assinado em <home>/presets/ (ou do clone, em dev).
    from .. import presets
    from ..services.updates import source_root

    presets.load(settings.home, repo_root=source_root())
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    if fail_orphan_jobs(db):
        logging.getLogger("polycalc").warning("jobs interrompidos na sessão anterior foram marcados como falhos")
    runner = runner or LocalRunner(db, workers=settings.workers)

    interval = float(os.environ.get("POLYCALC_WATCH_SECONDS", "60")) if watch_interval is None else float(watch_interval)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        from ..pipeline import watcher

        vigia = watcher.Watcher(_app, interval) if interval > 0 else None
        _app.state.watcher = vigia
        if vigia:
            vigia.start()
            # Atualização automática (E20): só se o pesquisador ligou; numa thread, para não atrasar a abertura.
            from ..pipeline import notify
            from ..services import updates as upd

            threading.Thread(target=upd.startup_check, name="polycalc-update", daemon=True, args=(settings,),
                             kwargs={"notify_fn": lambda title, msg: notify.add(settings, "update", title, msg)}).start()
        yield
        if vigia:
            vigia.stop()
        runner.shutdown()

    app = FastAPI(
        lifespan=lifespan,
        title="PolyCalc API",
        version=__version__,
        description="Suíte de Modelagem Computacional de Polímeros.",
    )
    app.state.settings = settings
    analysis_service.configure_hidden_series(settings.home)
    app.state.db = db
    app.state.runner = runner
    app.state.mailbox = None  # caixa de e-mail do vigia: só na memória (ADR-006)
    # Sessão vencida apaga as senhas de cluster da memória, como o Sair (revisão de segurança A2)
    app.state.sessions = SessionStore(idle_seconds=settings.session_idle_seconds, on_expire=env.lock_all)
    app.state.login_throttle = LoginThrottle()

    @app.middleware("http")
    async def _local_only(request: Request, call_next):
        # ADR-003: só aceita requisições endereçadas ao próprio servidor (DNS rebinding) e, para
        # as que alteram dados, vindas da própria página (CSRF).
        if request.headers.get("host", "").lower() not in accepted:
            return _forbidden("FORBIDDEN_HOST", "Requisição recusada: endereço do servidor não reconhecido.")
        if is_state_changing(request.method):
            origin = request_origin(request.headers)
            if origin is not None and (origin[0] != "http" or origin[1].lower() not in accepted):
                return _forbidden("FORBIDDEN_ORIGIN",
                                  "Requisição recusada: ela veio de outro site, não da página do PolyCalc.")
        # ADR-006: toda a API, menos a entrada, exige sessão do pesquisador.
        path = request.url.path
        if path.startswith("/api/") and path not in OPEN_API:
            state, info = app.state.sessions.lookup(request.cookies.get(COOKIE))
            if info is None:
                return _unauthorized("SESSION_EXPIRED" if state == "expired" else "AUTH_REQUIRED")
            request.state.user = info
            # E11-S02: recurso de projeto privado de outro pesquisador responde como se não existisse.
            with app.state.db.session() as s:
                hidden = access.guard_path(s, path, info.user_uid)
            if hidden:
                return JSONResponse(status_code=404, content={"error": {"message": hidden, "code": "NOT_FOUND", "detail": None}})
        response = await call_next(request)
        if not path.startswith("/api/"):
            # Tela e /assets sem versão no nome: o navegador confere a cada carga (304 se nada mudou), senão
            # mostra o JavaScript antigo depois de uma atualização do PolyCalc.
            response.headers["Cache-Control"] = "no-cache"
        return response

    # Registrado depois de _local_only, fica por fora dele: vale também para as respostas 401/403/404 de lá.
    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        path = request.url.path
        if path not in _DOCS and not path.startswith("/api/manuals/file/"):  # PDF do manual abre no leitor do navegador
            response.headers["Content-Security-Policy"] = CSP
        if path.startswith("/api/"):
            # PC do lab compartilhado: dados da API não ficam no cache do navegador.
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ServiceError)
    async def _service_error(_: Request, exc: ServiceError):
        return JSONResponse(status_code=exc.status_code,
                            content={"error": {"message": str(exc), "code": exc.code, "detail": exc.detail}})

    @app.exception_handler(ChemistryUnavailable)
    async def _chem_unavailable(_: Request, exc: ChemistryUnavailable):
        return JSONResponse(status_code=503, content={"error": {"message": str(exc), "code": "RDKIT_UNAVAILABLE"}})

    for router in (auth.router, timing.router, analysis.router, meta.router, structures.router, calculations.router, datasets.router, pipeline.router, plans.router, updates.router, watch.router, manuals.router):
        app.include_router(router, prefix="/api")

    if WEB_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(WEB_DIR / "index.html")

    return app
