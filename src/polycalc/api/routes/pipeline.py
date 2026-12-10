from __future__ import annotations

import logging

from pathlib import Path

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from ... import platform
from ...db import PipelineRun, Project
from ...pipeline import environment as env
from ...pipeline.inputs import SCHEDULER_ENV
from ...services import access
from ...pipeline import service as P
from ...pipeline.schema import default_config, schema
from ...services.errors import NotFound, ServiceError

router = APIRouter(tags=["pipeline"])


class PipelineIn(BaseModel):
    name: str = ""
    variant: str = "full"
    smiles: str = ""
    tail_idx: int | None = None
    head_idx: int | None = None
    description: str | None = None
    project_uid: str | None = None
    project_name: str | None = None  # sem project_uid: estudo com este nome (a tela manda o nome da molécula)
    mode: str = "package"
    profile: str | None = None
    config: dict = Field(default_factory=dict)


class BatchIn(BaseModel):
    project_uid: str
    variant: str | None = None
    names: list[str] | None = None
    polymers: list[dict] | None = None
    mode: str = "package"
    profile: str | None = None
    config: dict = Field(default_factory=dict)


class ImportIn(BaseModel):
    path: str | None = None


class ReleaseIn(BaseModel):
    mol_dir: str
    stage: str
    reason: str = Field(max_length=2000)


@router.get("/pipeline/schema")
def get_schema():
    return {**schema(), "default_config": default_config()}


@router.post("/pipeline/preflight")
def preflight(body: PipelineIn, request: Request):
    return P.preflight(request.app.state.settings, body.model_dump())


@router.post("/pipeline", status_code=202)
def start(body: PipelineIn, request: Request):
    app = request.app
    user = getattr(request.state, "user", None)
    if body.project_uid:  # E11-S02: projeto no corpo também passa pela regra de acesso
        with app.state.db.session() as s:
            access.get_project_for(s, user.user_uid if user else None, body.project_uid)
    return P.start_pipeline(app.state.db, app.state.settings, app.state.runner, body.model_dump(),
                            owner_uid=user.user_uid if user else None)


@router.post("/pipeline/batch", status_code=202)
def start_batch(body: BatchIn, request: Request):
    app = request.app
    user = getattr(request.state, "user", None)
    with app.state.db.session() as s:
        access.get_project_for(s, user.user_uid if user else None, body.project_uid)
    return P.start_batch(app.state.db, app.state.settings, app.state.runner, body.model_dump())


@router.get("/pipeline")
def list_pipelines(request: Request, limit: int = 30):
    with request.app.state.db.session() as s:
        user = getattr(request.state, "user", None)
        visible = access.visible_projects(user.user_uid if user else None).with_only_columns(Project.id)
        rows = s.scalars(select(PipelineRun).where(PipelineRun.project_id.in_(visible))
                         .order_by(PipelineRun.created_at.desc()).limit(limit))
        follow = P.follow_profiles(request.app.state.settings)
        vigia = getattr(request.app.state, "watcher", None)
        pipes = list(rows)
        states = P.stage_states(s, pipes)  # pedido 1350: a etapa herda o pior estado das execuções
        return [_with_follow(P.with_stage_states(P.pipeline_dict(p), states.get(p.uid, {})), follow, vigia) for p in pipes]


def _with_follow(d: dict, profiles: dict[str, bool] | None, vigia) -> dict:
    """R7 (G1): quem confere este envio, para a tela escolher o texto. ``profiles``: ``follow_profiles``. ``follow``:

    - ``noprofile``: o perfil do envio não existe mais (ou a lista não pôde ser lida): nada confere (Venustas, #57 r2);
    - ``off``: sem vigia (``POLYCALC_WATCH_SECONDS=0``): nem o seguimento nem o e-mail ou a reserva da fila rodam;
    - ``queue``: com fila: e-mail da fila ou consulta automática, se estiverem ligados;
    - ``auto``: perfil sem fila e o vigia o segue sozinho;
    - ``stopped``: sem fila, mas o vigia parou depois de um erro (volta com Atualizar andamento ou ao reabrir o app);
    - ``None``: não é envio ao computador de cálculo.

    ``auto_follow`` fica para quem só quer saber se o PolyCalc segue sozinho."""
    if d["mode"] != "remote":
        state = None
    elif profiles is None or d["profile_name"] not in profiles:
        state = "noprofile"
    elif vigia is None:
        state = "off"  # Venustas (#57 r2): sem vigia, ligar o e-mail ou a consulta da fila não adianta
    elif not profiles[d["profile_name"]]:
        state = "queue"
    else:
        state = "stopped" if vigia.is_stopped(d["uid"]) else "auto"
    return {**d, "follow": state, "auto_follow": state == "auto"}


@router.get("/pipeline/{uid}")
def get_pipeline(uid: str, request: Request):
    with request.app.state.db.session() as s:
        p = P.get_pipeline(s, uid)
        follow = P.follow_profiles(request.app.state.settings)
        vigia = getattr(request.app.state, "watcher", None)
        d = P.with_stage_states(P.pipeline_dict(p), P.stage_states(s, [p]).get(p.uid, {}))
        return {**_with_follow(d, follow, vigia), "run_warnings": P.run_warnings(s, p)}


@router.post("/pipeline/{uid}/refresh")
def refresh(uid: str, request: Request):
    try:
        out = P.refresh_remote(request.app.state.db, request.app.state.settings, uid)
    except env.RemoteError as exc:
        raise ServiceError(str(exc), code="REMOTE_ERROR") from exc
    vigia = getattr(request.app.state, "watcher", None)
    if vigia is not None and not out.get("busy"):
        vigia.resume(uid)  # R7 (G1): atualizado à mão com sucesso, o seguimento automático volta
    return out


@router.get("/pipeline/{uid}/diagnosis")
def diagnosis(uid: str, request: Request):
    """O que deu errado e o que a correção automática faria (E17)."""
    return P.diagnosis(request.app.state.db, request.app.state.settings, uid)


@router.post("/pipeline/{uid}/ask-ai")
def ask_ai(uid: str, request: Request):
    """Segunda opinião da IA sobre a falha, só quando pedida (E17-S02). Não altera nada."""
    from ...pipeline import ai_help

    db, settings = request.app.state.db, request.app.state.settings
    with db.session() as s:
        config = P.get_pipeline(s, uid).config
    from ...manuals.library import full_text

    diag = P.diagnosis(db, settings, uid)
    for d in diag.get("diagnoses", []):
        for m in d.get("manual") or []:  # a IA recebe o trecho inteiro, não só o resumo da busca
            m["text"] = full_text(settings.home, m["entry"], m["location"]) or m.get("snippet")
    return ai_help.ask(diag, config)


@router.post("/pipeline/{uid}/retry", status_code=202)
def retry(uid: str, request: Request):
    """Aplica as correções automáticas e reenvia só as etapas que falharam (E17)."""
    app = request.app
    try:
        return P.retry_pipeline(app.state.db, app.state.settings, uid, runner=app.state.runner)
    except env.RemoteError as exc:
        raise ServiceError(str(exc), code="REMOTE_ERROR") from exc


@router.post("/pipeline/{uid}/release-geometry", status_code=202)
def release_geometry(uid: str, body: ReleaseIn, request: Request):
    """Libera à mão, com motivo, a geometria que o portão de frequências reprovou, e segue o pipeline."""
    app = request.app
    try:
        return P.release_geometry(app.state.db, app.state.settings, uid, mol_dir=body.mol_dir, stage=body.stage,
                                  reason=body.reason, runner=app.state.runner)
    except env.RemoteError as exc:
        raise ServiceError(str(exc), code="REMOTE_ERROR") from exc


@router.post("/pipeline/{uid}/import")
def import_results(uid: str, body: ImportIn, request: Request):
    path = Path(body.path).expanduser() if body.path else None
    return P.import_results(request.app.state.db, request.app.state.settings, uid, path)


@router.post("/pipeline/{uid}/import-zip")
async def import_zip(uid: str, request: Request, file: UploadFile = File(...)):
    """O pesquisador escolhe o .zip do pacote já executado na tela (em vez de digitar o caminho de uma pasta)."""
    app = request.app
    return await run_in_threadpool(P.import_results_zip, app.state.db, app.state.settings, uid, file.file)


def _package_folder(request: Request, uid: str) -> tuple[Path, frozenset[str], str | None]:
    """Pasta lida pelas rotas do pacote: a mesma do diagnóstico (``results_root``, conferida a cada pedido: no modo
    pacote, a que voltou; senão, a original), os nomes do topo que são do pacote e o .zip guardado (Custos, #68)."""
    with request.app.state.db.session() as s:
        pipe = P.get_pipeline(s, uid)
        if not pipe.package_dir:  # sem pacote ainda: Path("") seria a pasta onde o servidor rodou
            raise NotFound("O pacote ainda não foi gerado.")
        root, _source = P.results_root(request.app.state.settings, pipe)
        return root.resolve(), P.package_members(pipe.molecule_dirs or {}), pipe.zip_path


@router.get("/pipeline/{uid}/download")
def download(uid: str, request: Request):
    settings = request.app.state.settings
    root, members, zip_path = _package_folder(request, uid)
    if not root.is_dir():
        raise NotFound("O pacote ainda não foi gerado.")
    pipelines = (settings.home / "pipelines").resolve()
    if not zip_path or not Path(zip_path).is_file() or not Path(zip_path).resolve().is_relative_to(pipelines):
        zip_path = P.package_zip(settings, uid, root, members)
        with request.app.state.db.session() as s:
            P.get_pipeline(s, uid).zip_path = zip_path
    return FileResponse(zip_path, media_type="application/zip", filename=Path(zip_path).name)


@router.get("/pipeline/{uid}/file", response_class=PlainTextResponse)
def package_file(uid: str, path: str, request: Request):
    root, members, _zip = _package_folder(request, uid)
    members |= P.scheduler_logs(root)  # o log do job também se lê (Censor, #70 r1)
    target = (root / path).resolve()
    # Depois do resolve(): o arquivo fica dentro da pasta (um link não leva para fora) e é do pacote (lista branca).
    if not target.is_relative_to(root) or target == root or target.relative_to(root).parts[0] not in members \
            or not target.is_file():
        raise NotFound("Arquivo não encontrado no pacote.")
    if target.stat().st_size > 2_000_000:
        raise ServiceError("Arquivo grande demais para visualização; baixe o pacote.")
    return target.read_text(errors="replace")


@router.get("/pipeline/{uid}/tree")
def package_tree(uid: str, request: Request):
    try:
        root, members, _zip = _package_folder(request, uid)
    except NotFound:
        return []
    if not root.is_dir():
        return []
    members |= P.scheduler_logs(root)
    try:  # só o que é do pacote (e os logs do agendador no topo), sem seguir links e com teto de entradas (Custos, #68 O2/O5)
        return sorted(str(Path(e.path).relative_to(root)) for e in P.walk_folder(root, members)
                      if e.is_file(follow_symlinks=False) and not e.name.startswith(".")
                      and e.stat(follow_symlinks=False).st_size < 2_000_000)
    except P.FolderScanError as exc:
        raise ServiceError(str(exc)) from exc


# ------------------------------- ambiente ------------------------------- #

@router.get("/environment/tools")
def get_tools(request: Request):
    return env.load_tools(request.app.state.settings)


@router.get("/environment/where-to-run")
def where_to_run(request: Request):
    """Botão Calcular: roda aqui, no computador de cálculo padrão ou em lugar nenhum (a tela avisa no passo 1)."""
    return P.where_to_run(request.app.state.settings)


@router.get("/environment/install-guide")
def get_install_guide(request: Request):
    return env.install_guide(request.app.state.settings, platform.os_name())


@router.put("/environment/tools")
def put_tools(values: dict, request: Request):
    return env.save_tools(request.app.state.settings, values)


@router.get("/environment/profiles")
def get_profiles(request: Request):
    return {"profiles": env.list_profiles(request.app.state.settings), "paramiko": env.PARAMIKO}


@router.post("/environment/profiles", status_code=201)
def save_profile(values: dict, request: Request):
    try:
        return env.save_profile(request.app.state.settings, values)
    except ValueError as exc:
        raise ServiceError(str(exc)) from exc


@router.post("/environment/profiles/{name}/unlock")
def unlock_profile(name: str, values: dict, request: Request):
    """Credencial da sessão: fica só na memória; a resposta nunca a devolve."""
    try:
        profile = env.get_profile(request.app.state.settings, name)
        env.unlock(name, values.get("secret") or "")
    except ValueError as exc:
        raise ServiceError(str(exc)) from exc
    return env.public_profile(profile)


@router.delete("/environment/profiles/{name}/unlock", status_code=204)
def lock_profile(name: str):
    env.lock(name)


@router.delete("/environment/profiles/{name}", status_code=204)
def delete_profile(name: str, request: Request):
    env.delete_profile(request.app.state.settings, name)


@router.post("/environment/profiles/{name}/test")
def test_profile(name: str, request: Request):
    # Custos (#62 r1): a falha do ssh ou do paramiko pode trazer usuário@host, IP e o comando inteiro; o aviso vai sem
    # eles (scrub_remote, como na janela do envio) e o original fica no log local. O sucesso traz nome da máquina e
    # caminho do escalonador: a tela só os mostra depois de "mostrar endereço e pastas".
    profile: dict | None = None
    try:
        profile = env.get_profile(request.app.state.settings, name)
        code, out, err = env.connect(profile).run(SCHEDULER_ENV + "echo polycalc-ok && hostname && (command -v sbatch || command -v qsub || true)", timeout=30)
    except Exception as exc:  # noqa: BLE001 - perfil, rede, timeouts, autenticação: tudo vira aviso
        text = str(exc) if isinstance(exc, (ValueError, env.RemoteError, OSError)) else f"{type(exc).__name__}: {exc}"
        logging.getLogger("polycalc.pipeline").warning("teste do perfil %s falhou: %s", name, exc)
        return {"ok": False, "message": env.scrub_remote(text, profile) if profile else text}
    ok = code == 0 and "polycalc-ok" in out
    return {"ok": ok, "message": (out or err).strip() if ok else env.scrub_remote((out or err).strip(), profile)}
