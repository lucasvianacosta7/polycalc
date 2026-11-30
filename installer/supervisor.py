#!/usr/bin/env python3
"""Supervisor do PolyCalc instalado. Só biblioteca padrão; vai com o runtime, fora das atualizações.

    ~/PolyCalc/bin/polycalc  →  runtime/bin/python bin/polycalc-supervisor.py [--home ~/polycalc_data] [--port 8765]

Laço:
1. Se houver ``state/request.json`` (deixado pelo servidor antes de sair com 75):
   - ``update``: backup do banco SQLite, ``previous`` ← versão em uso, ``current`` ← versão nova (troca atômica
     por ``rename``), grava ``state/pending.json``;
   - ``rollback``: ``current`` ← versão anterior e, se pedido, restaura o backup do banco.
2. Sobe ``python -m polycalc.cli serve`` com ``PYTHONPATH=current/src``.
3. Com atualização pendente: em até ``--health-timeout`` s a versão nova precisa responder ``/api/health`` com a
   versão esperada. Se não responder (ou cair), o supervisor para o processo, volta ``current`` para a versão
   anterior, restaura o banco se a revisão mudou (guardando antes uma cópia do banco migrado) e sobe a anterior.
4. Saída 75 → volta ao passo 1. Saída 0 → termina. Outra saída sem atualização pendente → termina com ela.

Nada é apagado: pedidos e estados viram histórico em ``state/history/``; versões antigas ficam em ``versions/``.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_git  # noqa: E402  (mesma pasta: ~/PolyCalc/bin no lab, installer/ no repositório)

EXIT_RESTART = 75
DEFAULT_PORT = 8765


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class Supervisor:
    def __init__(self, root: Path, home: Path, port: int = DEFAULT_PORT, *, health_timeout: float = 30.0,
                 server_cmd: list[str] | None = None, extra_args: list[str] | None = None):
        self.root, self.home, self.port = Path(root), Path(home), port
        self.health_timeout = health_timeout
        self.server_cmd = server_cmd
        self.extra_args = extra_args or []
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)

    # ------------------------------------------------------------------ registro
    def log(self, message: str) -> None:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with open(self.root / "update.log", "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} [supervisor] {message}\n")

    def _write_json(self, path: Path, data: dict) -> None:
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def _archive(self, path: Path, label: str) -> None:
        hist = self.state / "history"
        hist.mkdir(mode=0o700, exist_ok=True)
        os.replace(path, hist / f"{now()}-{label}-{secrets.token_hex(2)}.json")

    # ------------------------------------------------------------------ links
    def _target(self, name: str) -> Path | None:
        link = self.root / name
        return Path(os.path.realpath(link)) if link.exists() or link.is_symlink() else None

    def _verified_target(self, target: Path) -> Path:
        """Destino de update/rollback: pasta em versions/ com o PolyCalc e com prova de instalação verificada
        (``.polycalc-install.json`` de ``lab_git.prepare``: tag assinada conferida) e exatamente no commit verificado,
        sem arquivo rastreado modificado (revisão de segurança B4)."""
        target = Path(target).resolve()
        versions = (self.root / "versions").resolve()
        if versions not in target.parents or not (target / "src" / "polycalc" / "__init__.py").is_file():
            raise RuntimeError(f"destino fora de versions/ ou sem o PolyCalc: {target}")
        try:
            info = json.loads((target / ".polycalc-install.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        if info.get("verified") != "ssh-tag" or not info.get("commit"):
            raise RuntimeError(f"destino sem prova de instalação verificada: {target}")
        try:
            lab_git.check_worktree(target, info["commit"])
        except lab_git.LabGitError as exc:
            raise RuntimeError(str(exc)) from exc
        return target

    def _point(self, name: str, target: Path) -> None:
        """Troca atômica: cria o link novo ao lado e renomeia por cima (rename é atômico no mesmo disco)."""
        target = Path(target).resolve()
        versions = (self.root / "versions").resolve()
        if versions not in target.parents or not (target / "src" / "polycalc" / "__init__.py").is_file():
            raise RuntimeError(f"destino inválido para {name}: {target}")
        tmp = self.root / f".{name}.{secrets.token_hex(4)}"
        os.symlink(target, tmp, target_is_directory=True)
        os.replace(tmp, self.root / name)

    # ------------------------------------------------------------------ banco
    @property
    def db(self) -> Path | None:
        url = os.environ.get("POLYCALC_DB_URL")
        if url and not url.startswith("sqlite:///"):
            return None  # PostgreSQL: backup é de quem administra o banco (como em migrate.py)
        return Path(url[len("sqlite:///"):]) if url else self.home / "polycalc.sqlite3"

    def db_revision(self) -> str | None:
        db = self.db
        if not db or not db.exists():
            return None
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                row = con.execute("SELECT version_num FROM alembic_version").fetchone()
            finally:
                con.close()
            return row[0] if row else None
        except sqlite3.Error:
            return None

    def _sqlite_copy(self, src: Path, dest: Path) -> None:
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.tmp")
        with sqlite3.connect(str(src)) as source, sqlite3.connect(str(tmp)) as target:
            source.backup(target)
        os.replace(tmp, dest)

    def backup_db(self, label: str) -> str | None:
        db = self.db
        if not db or not db.exists():
            return None
        dest = self.home / "backups" / f"polycalc-{label}-{now()}.db"
        self._sqlite_copy(db, dest)
        return str(dest)

    def restore_db(self, backup: str) -> None:
        db = self.db
        if not db or not backup or not Path(backup).exists():
            raise RuntimeError("backup do banco indisponível")
        if db.exists():  # o banco migrado não se perde: fica guardado antes da restauração
            kept = self.home / "backups" / f"polycalc-falhou-{now()}.db"
            self._sqlite_copy(db, kept)
            self.log(f"banco migrado guardado em {kept}")
        tmp = db.with_name(f".{db.name}.restore")
        shutil.copyfile(backup, tmp)
        for side in (db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
            if side.exists():
                os.replace(side, self.home / "backups" / f"{side.name}-{now()}")
        os.replace(tmp, db)

    # ------------------------------------------------------------------ pedidos
    def handle_request(self) -> dict | None:
        req_file = self.state / "request.json"
        if not req_file.exists():
            return None
        try:
            req = json.loads(req_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.log("pedido ilegível ignorado")
            self._archive(req_file, "ilegivel")
            return None
        try:
            if req.get("action") == "update":
                target = self._verified_target(Path(req["to"]))  # valida antes de mexer em previous
                current = self._target("current")
                backup = self.backup_db(f"antes-de-{req.get('version')}")
                pending = {"from": str(current) if current else None, "to": req["to"], "version": req.get("version"),
                           "db_backup": backup, "db_revision_before": self.db_revision(), "started": now()}
                if current:
                    self._point("previous", current)
                self._point("current", target)
                self._write_json(self.state / "pending.json", pending)
                self.log(f"troca para {req['to']} (backup do banco: {backup or 'sem banco SQLite'})")
            elif req.get("action") == "rollback":
                target = self._verified_target(Path(req["to"]))
                current = self._target("current")
                if req.get("from") and current and str(current) != os.path.realpath(req["from"]):
                    raise RuntimeError("a versão ativa mudou depois do pedido de volta")
                backup = req.get("restore_backup")
                if backup:
                    backups = (self.home / "backups").resolve()
                    if backups not in Path(backup).resolve().parents:
                        raise RuntimeError("backup a restaurar fora de backups/")
                    self.restore_db(backup)
                    self.log(f"banco restaurado de {backup}")
                self._point("current", target)
                if current:
                    self._point("previous", current)
                self.log(f"volta para {req['to']}")
            else:
                raise RuntimeError(f"ação desconhecida: {req.get('action')!r}")
        except Exception as exc:  # noqa: BLE001 - pedido ruim nunca impede o PolyCalc de abrir
            self.log(f"pedido recusado: {exc}")
            self._write_json(self.state / "last-update.json", {"result": "refused", "reason": str(exc), "at": now()})
            self._archive(req_file, "recusado")
            return None
        self._archive(req_file, req.get("action", "pedido"))
        return req

    # ------------------------------------------------------------------ servidor
    def command(self) -> list[str]:
        if self.server_cmd:
            return list(self.server_cmd)
        python = self.root / "runtime" / "bin" / "python"
        return [str(python), "-m", "polycalc.cli", "serve", "--home", str(self.home), "--port", str(self.port), *self.extra_args]

    def start(self) -> subprocess.Popen:
        current = self._target("current")
        if current is None:
            raise SystemExit("PolyCalc sem versão ativa (link 'current' ausente): reinstale.")
        env = {**os.environ, "PYTHONPATH": str(current / "src"), "POLYCALC_APP_ROOT": str(self.root),
               "POLYCALC_HOME": str(self.home)}
        return subprocess.Popen(self.command(), env=env)

    def healthy(self, proc: subprocess.Popen, expect_version: str | None) -> bool:
        deadline = time.monotonic() + self.health_timeout
        url = f"http://127.0.0.1:{self.port}/api/health"
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:  # noqa: S310 - localhost fixo
                    data = json.loads(resp.read().decode())
                if not expect_version or data.get("version") == expect_version:
                    return True
            except Exception:  # noqa: BLE001 - ainda subindo
                pass
            time.sleep(0.5)
        return False

    def rollback(self, pending: dict, reason: str) -> None:
        self.log(f"versão {pending.get('version')} não ficou saudável ({reason}): voltando")
        restored = False
        if pending.get("from"):
            self._point("current", Path(pending["from"]))
        if pending.get("db_backup") and self.db_revision() != pending.get("db_revision_before"):
            self.restore_db(pending["db_backup"])
            restored = True
        self._write_json(self.state / "last-update.json", {
            "result": "rolled_back", "version": pending.get("version"), "reason": reason,
            "db_restored": restored, "db_backup": pending.get("db_backup"), "at": now()})
        self._archive(self.state / "pending.json", "revertido")
        self.log(f"revertido para {pending.get('from')} (banco restaurado: {'sim' if restored else 'não'})")

    def run(self, max_cycles: int | None = None) -> int:
        cycles = 0
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            self.handle_request()
            pending_file = self.state / "pending.json"
            pending = json.loads(pending_file.read_text()) if pending_file.exists() else None
            proc = self.start()
            if pending:
                if self.healthy(proc, pending.get("version")):
                    ok = {"result": "ok", "version": pending.get("version"), "db_backup": pending.get("db_backup"),
                          "previous": pending.get("from"), "to": pending.get("to"), "at": now()}
                    self._write_json(self.state / "last-update.json", ok)
                    self._write_json(self.state / "last-ok-update.json", ok)  # um pedido recusado não apaga este
                    self._write_json(self.state / "highest.json", {"version": pending.get("version")})
                    self._archive(pending_file, "ok")
                    self.log(f"versão {pending.get('version')} saudável")
                else:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    self.rollback(pending, "sem resposta em /api/health" if proc.returncode in (None, -15, -9)
                                  else f"saiu com o código {proc.returncode}")
                    continue
            code = proc.wait()
            if code == EXIT_RESTART:
                continue
            return code
        return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Supervisor do PolyCalc instalado")
    ap.add_argument("--home", default=os.environ.get("POLYCALC_HOME", str(Path.home() / "polycalc_data")))
    ap.add_argument("--port", type=int, default=int(os.environ.get("POLYCALC_PORT", DEFAULT_PORT)))
    ap.add_argument("--health-timeout", type=float, default=30.0)
    args, extra = ap.parse_known_args(argv)
    root = Path(__file__).resolve().parent.parent
    home = Path(args.home).expanduser()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Supervisor(root, home, args.port, health_timeout=args.health_timeout, extra_args=extra).run()


if __name__ == "__main__":
    sys.exit(main())
