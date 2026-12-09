"""Vigia dos cálculos remotos (E16-S02, E16-S05): percebe fim e falha, importa e avisa, acessando o cluster pouco.

Quando o cluster é consultado:
- ao abrir o app, uma vez, para o que ficou pendente;
- quando chega o e-mail do Slurm/PBS daquele job (gatilho principal);
- como reserva, se ligada em Ambiente: a primeira vez depois de uma fração do tempo pedido ao escalonador, e depois
  com intervalo que dobra até um teto (padrão: 50% do walltime, 2 h, até 12 h). Ligada por padrão só no Linux.
- R7 (G1): computador de cálculo sem fila (sem e-mail de fim de job): o vigia segue o envio sozinho, com intervalo que
  cresce com a idade do envio (um décimo dela, de 1 a 15 min). Para no primeiro erro que não seja "fora do ar" e depois
  de 3 "fora do ar" seguidos, como a janela do envio; volta quando o andamento é atualizado à mão.
Os pipelines do mesmo perfil são consultados com uma conexão só. O trabalho de verdade (ler status, baixar,
importar, montar a tabela, avisar) está em ``service.refresh_remote``.
"""

from __future__ import annotations

import json
import logging
import re
import shlex
import threading
from datetime import datetime, timedelta, timezone
from typing import cast

from sqlalchemy import select

from ..config import Settings
from ..db import Database, PipelineRun, Project
from ..platform import os_name
from . import environment as env
from . import notify, service
from .inputs import SCHEDULER_ENV

log = logging.getLogger("polycalc.watcher")
FAIL_STATES = ("FAILED", "TIMEOUT", "CANCELLED", "OUT_OF_MEMORY", "NODE_FAIL", "BOOT_FAIL", "DEADLINE", "PREEMPTED",
               "NOT_IN_QUEUE")
PENDING = ("submitted", "running")
MAIL_SECONDS = 60  # leitura da caixa de e-mail (IMAP, não o cluster)
FOLLOW_MIN_S, FOLLOW_MAX_S = 60.0, 900.0  # envio sem fila (R7, G1): entre 1 e 15 min
FOLLOW_TRIES = 3  # "fora do ar" seguidos antes de parar (a janela do envio usa o mesmo número)
_LAST_ERROR: dict[str, str] = {}


PBS_JOB = re.compile(r"^\d+(\[\d*\])?(\.[A-Za-z0-9_.-]+)?$")
_PBS_STATE = re.compile(r"job_state\s*=\s*(\w)|<job_state>(\w)</job_state>")
_PBS_EXIT = re.compile(r"[Ee]xit_status\s*=\s*(-?\d+)|<exit_status>(-?\d+)</exit_status>")
_PBS_UNKNOWN = re.compile(r"unknown job|job has finished", re.I)


def job_number(job_id: str | None) -> str:
    """Parte numérica do id do job: ``4242`` (Slurm) e ``4242.servidor`` (PBS) viram ``4242``."""
    m = re.match(r"\d+", str(job_id or ""))
    return m.group(0) if m else ""


def _slurm_state(conn, job_id: str) -> str | None:
    """``squeue`` (na fila) e, se saiu da fila, ``sacct`` (como terminou)."""
    code, out, _ = conn.run(f"{SCHEDULER_ENV}squeue -h -j {int(job_id)} -o %T 2>/dev/null")
    state = (out or "").strip().splitlines()
    if code == 0 and state and state[0].strip():
        return state[0].strip().upper()
    code, out, _ = conn.run(f"{SCHEDULER_ENV}sacct -j {int(job_id)} -n -X -P -o State 2>/dev/null")
    lines = (out or "").strip().splitlines()
    if code == 0 and lines and lines[0].strip():
        return lines[0].split()[0].strip().upper()
    return None


def _pbs_state(conn, job_id: str) -> str | None:
    """``qstat -f`` (Torque e PBS Pro). Job terminado: C/F com ``exit_status``; no PBS Pro o histórico pede ``-x``.

    No Torque ``-x`` é a saída em XML, por isso as expressões aceitam os dois formatos. Quando o servidor já esqueceu
    o job (Torque guarda os terminados por poucos minutos), devolve ``NOT_IN_QUEUE``.
    """
    q = shlex.quote(job_id)
    code, out, err = conn.run(f"{SCHEDULER_ENV}qstat -f {q} 2>&1")
    if code != 0 or not _PBS_STATE.search(out or ""):
        first = f"{out or ''} {err or ''}"
        code, out, err = conn.run(f"{SCHEDULER_ENV}qstat -xf {q} 2>&1")
        if code != 0 or not _PBS_STATE.search(out or ""):
            gone = _PBS_UNKNOWN.search(first) or _PBS_UNKNOWN.search(f"{out or ''} {err or ''}")
            return "NOT_IN_QUEUE" if gone else None  # sem resposta clara (servidor fora do ar): não conclui nada
    letter = next(g for g in cast(re.Match, _PBS_STATE.search(out)).groups() if g).upper()
    if letter not in ("C", "F"):
        return {"R": "RUNNING", "E": "RUNNING", "B": "RUNNING"}.get(letter, "PENDING")
    m = _PBS_EXIT.search(out)
    exit_status = int(next(g for g in m.groups() if g is not None)) if m else None
    if exit_status == 0:
        return "COMPLETED"
    return "FAILED" if exit_status is None else f"FAILED exit_status={exit_status}"


def scheduler_state(conn, profile: dict, job_id: str | None) -> str | None:
    """Estado do job no escalonador (Slurm ou PBS), em maiúsculas; ``None`` quando não dá para saber."""
    scheduler = profile.get("scheduler") or "slurm"
    job = str(job_id or "").strip()
    if scheduler == "slurm" and job.isdigit():
        return _slurm_state(conn, job)
    if scheduler == "pbs" and PBS_JOB.match(job):
        return _pbs_state(conn, job)
    return None


def is_failure(state: str | None) -> bool:
    return bool(state) and cast(str, state).split()[0] in FAIL_STATES


def queued(profile: dict) -> bool:
    """Perfil com escalonador (Slurm ou PBS). Sem fila, o run.sh roda direto na máquina e não há e-mail de fim de job."""
    return (profile.get("scheduler") or "slurm") in ("slurm", "pbs")


def follow_interval(age_s: float) -> float:
    """Intervalo (s) entre consultas de um envio sem fila: um décimo da idade do envio, de 1 a 15 min. Um cálculo de
    minutos é visto em minutos; um de horas não faz a máquina responder a cada minuto."""
    return min(FOLLOW_MAX_S, max(FOLLOW_MIN_S, age_s / 10))


def is_offline_message(message: str) -> bool:
    """Erro que a janela também trata como passageiro (máquina ou rede fora do ar): vale tentar de novo."""
    return message.startswith("Computador de cálculo fora do ar")


# --------------------------------------------------------------------------- #
# Agenda da consulta de reserva
# --------------------------------------------------------------------------- #

def schedule_defaults() -> dict:
    return {"enabled": os_name() == "linux", "first_fraction": 0.5, "min_hours": 2.0, "max_hours": 12.0}


def _schedule_file(settings: Settings):
    return settings.home / "watch.json"


def load_schedule(settings: Settings) -> dict:
    cfg = schedule_defaults()
    try:
        cfg.update({k: v for k, v in json.loads(_schedule_file(settings).read_text()).items() if k in cfg})
    except (OSError, ValueError):
        pass
    return cfg


def save_schedule(settings: Settings, values: dict) -> dict:
    cfg = load_schedule(settings)
    try:
        cfg.update(enabled=bool(values.get("enabled", cfg["enabled"])),
                   first_fraction=float(values.get("first_fraction", cfg["first_fraction"])),
                   min_hours=float(values.get("min_hours", cfg["min_hours"])),
                   max_hours=float(values.get("max_hours", cfg["max_hours"])))
    except (TypeError, ValueError) as exc:
        raise ValueError("Use números nos intervalos da consulta automática.") from exc
    if not 0 < cfg["first_fraction"] <= 1:
        raise ValueError("A primeira consulta deve ser entre 1% e 100% do tempo pedido à fila.")
    if not 0.5 <= cfg["min_hours"] <= cfg["max_hours"] <= 168:
        raise ValueError("Intervalos: o inicial de 0,5 h para cima, o teto maior ou igual a ele e no máximo 168 h.")
    _schedule_file(settings).write_text(json.dumps(cfg, indent=2))
    return cfg


def walltime_hours(value: str | None, default: float = 24.0) -> float:
    """Tempo pedido ao escalonador em horas: ``D-HH:MM:SS``, ``HH:MM:SS``, ``MM:SS`` ou minutos (Slurm)."""
    text = str(value or "").strip()
    m = re.fullmatch(r"(?:(\d+)-)?(\d+)(?::(\d+))?(?::(\d+))?", text)
    if not m:
        return default
    days, a, b, c = (int(x) if x else None for x in m.groups())
    a = cast(int, a)  # o grupo (\d+) do meio é obrigatório
    if days is not None:  # D-HH[:MM[:SS]]
        hours = days * 24 + a + (b or 0) / 60 + (c or 0) / 3600
    elif c is not None:
        hours = a + cast(int, b) / 60 + c / 3600  # c só casa depois de b
    elif b is not None:
        hours = a / 60 + b / 3600
    else:
        hours = a / 60
    return hours if hours > 0 else default


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def next_check(submitted: datetime, walltime_h: float, cfg: dict, last: datetime | None, checks: int) -> datetime:
    """Quando consultar de novo: depois de ``first_fraction`` do tempo pedido e, a cada consulta, o dobro do intervalo."""
    first = _aware(submitted) + timedelta(hours=max(cfg["min_hours"], cfg["first_fraction"] * walltime_h))
    if last is None or checks <= 0:
        return first
    interval = min(cfg["max_hours"], cfg["min_hours"] * 2 ** (checks - 1))
    return max(first, _aware(last) + timedelta(hours=interval))


def _pending(db: Database) -> list[tuple[str, str | None]]:
    return [(uid, job) for uid, job, _p, _c in _pending_rows(db)]


def _pending_rows(db: Database) -> list[tuple]:
    with db.session() as s:
        rows = s.execute(select(PipelineRun.uid, PipelineRun.remote_job_id, PipelineRun.profile_name,
                                PipelineRun.created_at).where(
            PipelineRun.mode == "remote", PipelineRun.status.in_(PENDING))).all()
        return [tuple(r) for r in rows]


def _notice(db: Database, settings: Settings, uid: str, title: str, message: str) -> None:
    with db.session() as s:
        p = s.query(PipelineRun).filter_by(uid=uid).one()
        name, project_uid = p.name, s.get(Project, p.project_id).uid
    notify.add(settings, "watch_error", f"{name}: {title}", message, project_uid=project_uid, pipeline_uid=uid,
               link=f"#/p/{project_uid}")


def _report_error(db: Database, settings: Settings, uid: str, message: str, errors: list, announce: bool = True) -> None:
    errors.append({"pipeline_uid": uid, "error": message})
    log.warning("vigia: falha ao consultar %s: %s", uid, message)
    if not announce or _LAST_ERROR.get(uid) == message:  # o mesmo problema não vira um aviso por consulta
        return
    _LAST_ERROR[uid] = message
    _notice(db, settings, uid, "não consegui consultar o computador de cálculo", f"{message.rstrip('.')}. Tento de novo na próxima consulta.")


def check(db: Database, settings: Settings, uids: list[str], announce: bool = True) -> dict:
    """Consulta os pipelines dados, com uma conexão por perfil de cluster. Erro de um não impede os outros.
    ``announce=False``: quem chama decide o aviso (o seguimento sem fila só avisa quando para)."""
    profiles = {uid: prof for uid, _j, prof, _c in _pending_rows(db) if uid in set(uids)}
    by_profile: dict[str, list[str]] = {}
    for uid in uids:
        if uid in profiles:
            by_profile.setdefault(profiles[uid], []).append(uid)
    errors: list[dict]
    busy: list[str] = []
    checked, errors = 0, []
    for name, group in by_profile.items():
        profile: dict | None = None
        try:
            profile = env.get_profile(settings, name)
            conn = env.connect(profile)
        except Exception as exc:  # noqa: BLE001 - perfil bloqueado, rede, chave
            log.warning("vigia: conexão com o perfil %s falhou: %s", name, exc)  # original só no log local
            for uid in group:  # aviso em português e sem host, como na janela (o texto do ssh pode citar usuário@host)
                _report_error(db, settings, uid, env.status_error_message(exc, name), errors, announce)
            continue
        try:
            for uid in group:
                checked += 1
                try:
                    if service.refresh_remote(db, settings, uid, conn=conn).get("busy"):
                        busy.append(uid)  # a janela já consultava: nem sucesso nem falha (Censor, #57 r1)
                    _LAST_ERROR.pop(uid, None)
                except Exception as exc:  # noqa: BLE001 - parsing, cluster: o vigia continua com os outros
                    text = str(exc) if isinstance(exc, env.RemoteError) else f"{type(exc).__name__}: {exc}"  # já traduzido
                    log.warning("vigia: erro original de %s: %s", uid, exc)  # o aviso vai sem pasta remota, usuário e host
                    _report_error(db, settings, uid, env.scrub_remote(text, profile), errors, announce)
        finally:
            env.close(conn)  # Custos (#57 r1): uma sessão por rodada, fechada no fim; antes ficava aberta até sair do app
    return {"checked": checked, "errors": errors, "busy": busy}


def tick(db: Database, settings: Settings) -> dict:
    """Consulta todos os pipelines remotos em andamento (usado ao abrir o app)."""
    return check(db, settings, [uid for uid, _job in _pending(db)])


def on_job_ids(db: Database, settings: Settings, job_ids: list[str]) -> int:
    """Consulta já os pipelines cujo job chegou por e-mail. Devolve quantos foram consultados."""
    wanted = {job_number(j) for j in job_ids} - {""}
    uids = [uid for uid, job in _pending(db) if job_number(job) in wanted]
    if uids:
        check(db, settings, uids)
    return len(uids)


class Watcher:
    """Thread de segundo plano: confere uma vez ao abrir; depois lê o e-mail e faz a consulta de reserva na hora marcada.

    ``wake``: de quanto em quanto tempo (s) a thread acorda para ver se algo venceu. Acordar não acessa o cluster.
    """

    def __init__(self, app, wake: float):
        self.app, self.wake = app, min(float(wake), MAIL_SECONDS)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="polycalc-watcher", daemon=True)
        self.history: dict[str, tuple[datetime, int]] = {}  # pipeline -> (última consulta, nº de consultas)
        # R7 (G1): seguimento dos envios sem fila. Última consulta, "fora do ar" seguidos e o motivo de ter parado.
        self.follow_last: dict[str, datetime] = {}
        self.follow_fails: dict[str, int] = {}
        self.stopped: dict[str, str] = {}
        self._lock = threading.Lock()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _record(self, uids: list[str]) -> None:
        now = datetime.now(timezone.utc)
        for uid in uids:
            self.history[uid] = (now, self.history.get(uid, (None, 0))[1] + 1)

    def resume(self, uid: str) -> None:
        """O andamento foi atualizado com sucesso (botão ou consulta da janela aberta): o seguimento automático volta.

        As travas ficam só na memória: ao reabrir o PolyCalc, o seguimento também volta (Censor, #57 r1)."""
        with self._lock:
            self.stopped.pop(uid, None)
            self.follow_fails.pop(uid, None)

    def is_stopped(self, uid: str) -> bool:
        """Venustas (#57 r1): a tela não promete seguir sozinho um envio que o vigia parou de acompanhar."""
        with self._lock:
            return uid in self.stopped

    def following(self, now: datetime | None = None) -> list[str]:
        """Envios sem fila que já pedem nova consulta (R7, G1). Os parados por erro ficam de fora até ``resume``."""
        state = self.app.state
        now = now or datetime.now(timezone.utc)
        out = []
        for uid, job, prof, created in _pending_rows(state.db):
            if self.is_stopped(uid) or not job:
                continue  # sem job: o envio ainda está começando (ou ficou sem confirmação, que a janela trata)
            try:
                if queued(env.get_profile(state.settings, prof)):
                    continue  # com fila: e-mail do escalonador e consulta de reserva, como antes
            except ValueError:
                continue  # perfil apagado: a janela do envio explica
            last = self.follow_last.get(uid, _aware(created))
            if (now - last).total_seconds() >= follow_interval((now - _aware(created)).total_seconds()):
                out.append(uid)
        return out

    def follow(self, uids: list[str]) -> None:
        """Consulta os envios sem fila e aplica as travas da janela: para no 1º erro que não seja "fora do ar" e depois
        de FOLLOW_TRIES "fora do ar" seguidos, com um aviso só (o de parar)."""
        state = self.app.state
        result = check(state.db, state.settings, uids, announce=False)
        failed = {e["pipeline_uid"]: e["error"] for e in result["errors"]}
        busy = set(result.get("busy") or [])
        now = datetime.now(timezone.utc)
        for uid in uids:
            self.follow_last[uid] = now
            if uid in busy:
                continue  # a janela consultava ao mesmo tempo: a contagem de "fora do ar" fica como estava
            message = failed.get(uid)
            with self._lock:
                if message is None:
                    self.follow_fails.pop(uid, None)
                    continue
                self.follow_fails[uid] = self.follow_fails.get(uid, 0) + 1
                if is_offline_message(message) and self.follow_fails[uid] < FOLLOW_TRIES:
                    continue
                self.stopped[uid] = message
            _notice(state.db, state.settings, uid, "parei de acompanhar o cálculo sozinho",
                    f"{message.rstrip('.')}. Para tentar de novo, abra o envio e clique em Atualizar andamento.")

    def due(self, now: datetime | None = None) -> list[str]:
        state = self.app.state
        cfg = load_schedule(state.settings)
        if not cfg["enabled"]:
            return []
        now = now or datetime.now(timezone.utc)
        out = []
        for uid, _job, prof, created in _pending_rows(state.db):
            try:
                profile = env.get_profile(state.settings, prof)
            except ValueError:
                profile = {}
            if profile and not queued(profile):
                continue  # Censor (#57 r2): sem fila, quem consulta é o seguimento (following), com as travas dele
            walltime = walltime_hours(profile.get("walltime")) if profile else 24.0
            last, checks = self.history.get(uid, (None, 0))
            if next_check(created, walltime, cfg, last, checks) <= now:
                out.append(uid)
        return out

    def _run(self) -> None:
        state = self.app.state
        try:  # ao abrir: uma consulta do que ficou pendente
            uids = [uid for uid, _job in _pending(state.db)]
            tick(state.db, state.settings)
            self._record(uids)
            opened = datetime.now(timezone.utc)
            for uid in uids:  # Censor (#57 r1): o seguimento não repete, logo em seguida, a consulta de abertura
                self.follow_last.setdefault(uid, opened)
        except Exception:  # noqa: BLE001 - o vigia nunca morre por uma rodada ruim
            log.exception("vigia: consulta inicial falhou")
        while not self._stop.wait(self.wake):
            try:
                sessions = getattr(state, "sessions", None)
                if sessions is not None:  # sessão vencida apaga as senhas mesmo sem ninguém voltar ao app (revisão de segurança A2)
                    sessions.sweep()
                box = getattr(state, "mailbox", None)
                if box is not None:
                    ids = {job_number(j) for j in box.new_job_ids()} - {""}
                    if ids:
                        uids = [uid for uid, job in _pending(state.db) if job_number(job) in ids]
                        check(state.db, state.settings, uids)
                        self._record(uids)
                due = self.due()
                if due:
                    check(state.db, state.settings, due)
                    self._record(due)
                follow = self.following()
                if follow:
                    self.follow(follow)
            except Exception:  # noqa: BLE001
                log.exception("vigia: rodada falhou")
