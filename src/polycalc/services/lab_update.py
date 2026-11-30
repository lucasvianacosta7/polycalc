"""Atualização do PolyCalc instalado (Linux e macOS), a partir do repositório por tags assinadas.

Divisão de papéis:

- ``~/PolyCalc/bin/lab_git.py`` (vai com o runtime, fora das atualizações): busca as tags ``v*``
  do repositório, confere a assinatura SSH com ``trust/allowed_signers``, só avança e prepara ``versions/<tag>`` como
  git worktree. Este módulo o chama por **subprocesso**: o servidor em uso nunca importa código da versão nova.
- **Este módulo:** decide o que mostrar, grava o pedido em ``state/request.json`` e reinicia (código 75).
- ``bin/polycalc-supervisor.py``: confere a pasta preparada, faz backup do banco, troca ``current`` de forma
  atômica, checa a saúde e, se falhar, volta o código e restaura o banco.

Nada é apagado: versões antigas, pedidos e backups ficam no disco (limpeza é decisão humana).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from .errors import ServiceError

EXIT_RESTART = 75
TIMEOUT = 180
VERSION_RE = re.compile(r"^v?(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})$")


def parse_version(text: str | None) -> tuple[int, int, int]:
    m = VERSION_RE.match(str(text or ""))
    if not m:
        raise ServiceError(f"Versão inválida: {text!r}.", code="UPDATE_INVALID")
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]


@dataclass(frozen=True)
class Layout:
    root: Path

    @classmethod
    def from_env(cls) -> "Layout | None":
        raw = os.environ.get("POLYCALC_APP_ROOT")
        return cls(Path(raw).expanduser().resolve()) if raw else None

    @property
    def versions(self) -> Path:
        return self.root / "versions"

    @property
    def current(self) -> Path:
        return self.root / "current"

    @property
    def previous(self) -> Path:
        return self.root / "previous"

    @property
    def state(self) -> Path:
        return self.root / "state"

    @property
    def log_file(self) -> Path:
        return self.root / "update.log"

    @property
    def lab_git(self) -> Path:
        return self.root / "bin" / "lab_git.py"

    def runtime_version(self) -> int:
        try:
            return int(json.loads((self.root / "runtime" / "polycalc-runtime.json").read_text())["runtime"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def highest_seen(self) -> str | None:
        try:
            return str(json.loads((self.state / "highest.json").read_text())["version"])
        except (OSError, ValueError, KeyError):
            return None

    def active(self) -> dict:
        """Prova da versão ativa (tag, commit, versão), gravada por ``lab_git.prepare``."""
        return _install_info(Path(os.path.realpath(self.current))) if self.current.exists() else {}


def log(layout: Layout, message: str) -> None:
    layout.root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with open(layout.log_file, "a", encoding="utf-8") as fh:
        fh.write(f"{stamp} [servidor] {message}\n")


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _install_info(folder: Path) -> dict:
    try:
        return json.loads((folder / ".polycalc-install.json").read_text())
    except (OSError, ValueError):
        return {}


# --------------------------------------------------------------------------- #
# Verificar e preparar (por subprocesso, no lab_git.py do runtime)
# --------------------------------------------------------------------------- #

def _run_lab_git(layout: Layout, *args: str, runner=subprocess.run) -> dict:
    if not layout.lab_git.is_file():
        raise ServiceError("Instalação sem bin/lab_git.py: reinstale o PolyCalc.", code="NOT_INSTALLED")
    active = layout.active()
    cmd = [sys.executable, "-I", str(layout.lab_git), "--root", str(layout.root), *args]
    if active.get("commit"):
        cmd += ["--current-commit", active["commit"], "--current-version", active.get("version", "")]
    highest = layout.highest_seen()
    if highest:
        cmd += ["--highest", highest]
    proc = runner(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    try:
        out = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise ServiceError(f"Falha ao consultar as versões: {(proc.stderr or '').strip()[-300:]}",
                           code="UPDATE_FAILED") from exc
    if not out.get("ok"):
        raise ServiceError(out.get("message") or "Atualização recusada.", code=out.get("code") or "UPDATE_REFUSED")
    return out


def check(layout: Layout, **kw) -> dict:
    """Há versão nova válida (assinada, só avanço, runtime suficiente)? Não muda nada além do espelho."""
    out = _run_lab_git(layout, "check", **kw)
    active = layout.active()
    return {"newer": out.get("newer", False), "latest": out.get("latest"), "tag": out.get("tag"),
            "current": active.get("version") or __version__}


def apply(layout: Layout, **kw) -> dict:
    """Prepara a próxima versão válida e pede a troca ao supervisor."""
    info = check(layout, **kw)
    if not info["newer"]:
        raise ServiceError("O PolyCalc já está na versão mais nova publicada.", code="CANNOT_UPDATE")
    prepared = _run_lab_git(layout, "prepare", "--tag", info["tag"], **kw)
    req = request_switch(layout, Path(prepared["target"]), prepared)
    log(layout, f"versão {prepared['tag']} (commit {prepared['commit'][:12]}) verificada e preparada em "
                f"{prepared['target']}; pedido de troca enviado ao supervisor")
    return {"version": prepared["version"], "tag": prepared["tag"], "restart": True, "migrates": req["migrates"],
            "message": f"Versão {prepared['tag']} verificada. O PolyCalc vai reiniciar"
                       + (" e atualizar o banco (com backup antes)." if req["migrates"] else ".")}


def request_switch(layout: Layout, target: Path, prepared: dict) -> dict:
    active = layout.active()
    req = {"action": "update", "to": str(target), "version": prepared["version"], "tag": prepared["tag"],
           "commit": prepared["commit"], "alembic_head": prepared.get("alembic_head"),
           "migrates": bool(prepared.get("alembic_head") and prepared.get("alembic_head") != active.get("alembic_head")),
           "from": os.path.realpath(layout.current) if layout.current.exists() else None,
           "requested_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _atomic_json(layout.state / "request.json", req)
    return req


# --------------------------------------------------------------------------- #
# Voltar e estado
# --------------------------------------------------------------------------- #

def _transition_backup(layout: Layout) -> str | None:
    """Backup do banco feito na atualização que trouxe a versão EM USO (e só ela).

    Vem de ``state/last-ok-update.json``, que o supervisor grava quando uma atualização fica saudável e que um
    pedido recusado não sobrescreve. Só vale se o destino daquela transição for exatamente a pasta ativa.
    """
    try:
        rec = json.loads((layout.state / "last-ok-update.json").read_text())
    except (OSError, ValueError):
        return None
    to, backup = rec.get("to"), rec.get("db_backup")
    if not to or not backup or not layout.current.exists():
        return None
    if os.path.realpath(to) != os.path.realpath(layout.current) or not Path(backup).is_file():
        return None
    return backup


def request_rollback(layout: Layout, db_revision: str | None, *, confirm_data_loss: bool = False,
                     current_version: str | None = None) -> dict:
    """Pede ao supervisor para voltar à versão anterior.

    - A anterior precisa ser mais antiga que a atual: "voltar" nunca avança (use Atualizar para isso).
    - Se o banco já foi migrado pela versão atual, o backup a restaurar é o da transição que trouxe a versão
      atual, gravado no próprio pedido; sem ele, a volta é recusada. Exige confirmação explícita.
    """
    current_version = current_version or layout.active().get("version") or __version__
    if not layout.previous.exists():
        raise ServiceError("Não há versão anterior guardada neste computador.", code="NO_PREVIOUS")
    prev = Path(os.path.realpath(layout.previous))
    info = _install_info(prev)
    if not info.get("version"):
        raise ServiceError("A versão anterior não tem registro de instalação verificada: não dá para voltar a ela.",
                           code="NO_PREVIOUS")
    if parse_version(info["version"]) >= parse_version(current_version):
        raise ServiceError(f"A versão guardada como anterior ({info['version']}) não é mais antiga que a atual "
                           f"({current_version}). Para ir a uma versão mais nova, use Atualizar.",
                           code="ROLLBACK_TO_NEWER", status_code=409)
    prev_head = info.get("alembic_head")
    migrated = prev_head is None or prev_head != db_revision
    backup = None
    if migrated:
        backup = _transition_backup(layout)
        if backup is None:
            raise ServiceError("O banco já foi atualizado por esta versão e não há o backup da atualização que a "
                               "trouxe: voltar perderia dados. Nada foi alterado.", code="ROLLBACK_NO_BACKUP",
                               status_code=409)
        if not confirm_data_loss:
            raise ServiceError("O banco já foi atualizado por esta versão. Voltar restaura o backup feito antes da "
                               "atualização e perde o que foi gravado depois. Confirme para continuar.",
                               code="ROLLBACK_NEEDS_CONFIRMATION", status_code=409)
    req = {"action": "rollback", "to": str(prev), "from": os.path.realpath(layout.current),
           "restore_backup": backup,
           "requested_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _atomic_json(layout.state / "request.json", req)
    log(layout, f"pedido de volta para {prev} (restaurar banco: {backup or 'não'})")
    return {"restart": True, "message": "O PolyCalc vai reiniciar na versão anterior."}


def status(layout: Layout | None) -> dict:
    if layout is None:
        return {"installed": False}
    active = layout.active()
    out = {"installed": True, "current": active.get("version") or __version__, "tag": active.get("tag"),
           "commit": active.get("commit"), "runtime": layout.runtime_version(),
           "previous": _install_info(Path(os.path.realpath(layout.previous))).get("version") if layout.previous.exists() else None,
           "pending": (layout.state / "request.json").exists()}
    try:
        out["last_update"] = json.loads((layout.state / "last-update.json").read_text())
    except (OSError, ValueError):
        out["last_update"] = None
    try:
        out["log_tail"] = layout.log_file.read_text(encoding="utf-8").splitlines()[-10:]
    except OSError:
        out["log_tail"] = []
    return out


def schedule_restart(delay: float = 1.5) -> None:
    """Sai com o código combinado depois de a resposta HTTP ser enviada; o supervisor sobe de novo."""
    import threading

    threading.Timer(delay, os._exit, args=(EXIT_RESTART,)).start()
