"""Tudo o que depende do sistema operacional (ADR-005, D16).

Nenhum outro módulo do PolyCalc testa ``sys.platform`` ou importa ``fcntl``/``msvcrt``
(``tests/test_platform.py::test_u7`` garante isso). Os módulos do SO são importados na hora
da chamada, para que o ramo de cada sistema possa ser testado nos outros.
"""

from __future__ import annotations

import importlib
import os
import shlex
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class LockBusy(RuntimeError):
    """A trava já está com outro processo (ou com outra abertura no mesmo processo)."""


def os_name() -> str:
    """``windows``, ``macos`` ou ``linux`` (qualquer outro Unix conta como ``linux``)."""
    if sys.platform.startswith(("win", "cygwin")):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


@contextmanager
def exclusive_lock(path: Path | str) -> Iterator[None]:
    """Trava exclusiva e não bloqueante num arquivo; levanta :class:`LockBusy` se ocupada."""
    with open(path, "a+b") as handle:
        if os_name() == "windows":
            msvcrt = importlib.import_module("msvcrt")
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise LockBusy() from None
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl = importlib.import_module("fcntl")
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LockBusy() from None
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def restrict_permissions(path: Path | str) -> None:
    """Só o dono lê e escreve (Unix). No Windows vale a ACL da pasta do usuário."""
    if os_name() != "windows":
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def local_script_name() -> str:
    """Nome do script de execução local: PowerShell no Windows, bash no resto (D17)."""
    return "run.ps1" if os_name() == "windows" else "run.sh"


def script_command(path: Path | str) -> list[str]:
    """Comando que executa o script local gerado."""
    if os_name() == "windows":
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)]
    return ["bash", str(path)]


def ps_quote(value: str) -> str:
    """Texto literal para o PowerShell: aspas simples, com ``'`` dobrado. Nada é expandido."""
    return "'" + str(value).replace("'", "''") + "'"


def quote(value: str) -> str:
    """Cita um valor para o shell do sistema local (PowerShell no Windows, ``shlex`` no resto)."""
    return ps_quote(value) if os_name() == "windows" else shlex.quote(str(value))
