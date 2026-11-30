"""Camada de plataforma (E10-S01: AC-10-1, AC-10-4; ADR-005; risco R-22).

O ramo do sistema atual roda de verdade;
o ramo do outro sistema é exercitado com o módulo do SO (``fcntl``/``msvcrt``) trocado por um falso.
"""

from __future__ import annotations

import multiprocessing
import re
import stat
import sys
import types
from pathlib import Path

import pytest

from polycalc import platform as plat

SRC = Path(plat.__file__).resolve().parent


# ---------------------------------------------------------------- U1 sistema


@pytest.mark.parametrize(("value", "expected"), [
    ("win32", "windows"), ("cygwin", "windows"), ("darwin", "macos"), ("linux", "linux"), ("freebsd14", "linux"),
])
def test_u1_os_name(monkeypatch, value, expected):
    monkeypatch.setattr(sys, "platform", value)
    assert plat.os_name() == expected


# ---------------------------------------------------------------- U2/U3 trava


def test_u2_lock_is_exclusive_and_released(tmp_path):
    path = tmp_path / ".migrate.lock"
    with plat.exclusive_lock(path):
        with pytest.raises(plat.LockBusy):
            with plat.exclusive_lock(path):
                pass
    with plat.exclusive_lock(path):  # liberada ao sair
        pass


def _hold_lock(path, ready, release):
    with plat.exclusive_lock(Path(path)):
        ready.set()
        release.wait(10)


def test_u2_lock_held_by_other_process(tmp_path):
    path = tmp_path / ".migrate.lock"
    ctx = multiprocessing.get_context("spawn")
    ready, release = ctx.Event(), ctx.Event()
    proc = ctx.Process(target=_hold_lock, args=(str(path), ready, release))
    proc.start()
    try:
        assert ready.wait(20)
        with pytest.raises(plat.LockBusy):
            with plat.exclusive_lock(path):
                pass
    finally:
        release.set()
        proc.join(20)


def test_u3_windows_branch_uses_msvcrt(tmp_path, monkeypatch):
    calls = []
    fake = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0)

    def locking(fd, mode, nbytes):
        calls.append((mode, nbytes))
        if mode == fake.LK_NBLCK and sum(1 for m, _ in calls if m == fake.LK_NBLCK) > 1:
            raise OSError(36, "Resource deadlock avoided")

    fake.locking = locking
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(sys, "platform", "win32")
    path = tmp_path / ".migrate.lock"
    with plat.exclusive_lock(path):
        with pytest.raises(plat.LockBusy):
            with plat.exclusive_lock(path):
                pass
    assert (fake.LK_NBLCK, 1) in calls and (fake.LK_UNLCK, 1) in calls


def test_u3_unix_branch_uses_fcntl(tmp_path, monkeypatch):
    calls = []
    fake = types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8)
    fake.flock = lambda fd, op: calls.append(op)
    monkeypatch.setitem(sys.modules, "fcntl", fake)
    monkeypatch.setattr(sys, "platform", "linux")
    with plat.exclusive_lock(tmp_path / "x.lock"):
        pass
    assert calls == [fake.LOCK_EX | fake.LOCK_NB, fake.LOCK_UN]


# ---------------------------------------------------------------- U4 permissões


def test_u4_restrict_permissions(tmp_path, monkeypatch):
    path = tmp_path / "perfis.json"
    path.write_text("{}")
    if plat.os_name() != "windows":
        plat.restrict_permissions(path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    monkeypatch.setattr(sys, "platform", "win32")
    plat.restrict_permissions(path)  # no Windows não faz nada e não falha


# ---------------------------------------------------------------- U5/U6 arquivo aberto em outro programa


@pytest.mark.parametrize("exc", [
    PermissionError(13, "Permission denied"),
    OSError(13, "Access is denied"),
])
def test_u5_atomic_write_with_locked_target(tmp_path, monkeypatch, exc):
    from polycalc import files

    target = tmp_path / "dataset.xlsx"
    target.write_text("versão anterior")

    def locked(*_):
        raise exc

    monkeypatch.setattr(files.os, "replace", locked)
    with pytest.raises(OSError) as raised:
        files.atomic_write_text(target, "novo")
    assert target.read_text() == "versão anterior"
    assert list(tmp_path.glob("*.tmp")) == []
    message = files.write_error_message(target, raised.value)
    assert "dataset.xlsx" in message and "aberto em outro programa" in message


def test_u6_windows_sharing_violation_message():
    from polycalc import files

    exc = OSError(13, "The process cannot access the file because it is being used by another process")
    exc.winerror = 32
    assert "aberto em outro programa" in files.write_error_message(Path("C:/x/run.ps1"), exc)


def test_u6_disk_full_message_unchanged():
    from polycalc import files

    assert "Sem espaço" in files.write_error_message(Path("a.csv"), OSError(28, "No space left on device"))


# ---------------------------------------------------------------- U7 arquitetura

OS_CHECKS = re.compile(r"sys\.platform|os\.name\s*==|^\s*import (fcntl|msvcrt)|^\s*from (fcntl|msvcrt) ", re.M)


def test_u7_only_platform_module_checks_the_os():
    offenders = [str(p.relative_to(SRC)) for p in SRC.rglob("*.py")
                 if p.name != "platform.py" and OS_CHECKS.search(p.read_text(encoding="utf-8"))]
    assert offenders == []

# I3 (export com o XLSX aberto em outro programa) fica em tests/test_api.py::test_e10_s01_i3_*.
