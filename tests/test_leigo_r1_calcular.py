"""Sprint leigo R1, itens 2 e 3: botão Calcular (onde rodar), computador ocupado (código 75) e fora do ar.

Tudo com perfis e programas sintéticos: nenhum host, usuário ou cálculo real.
"""

from __future__ import annotations

import subprocess

import pytest

from polycalc.pipeline import diagnose as D
from polycalc.pipeline import environment as env
from polycalc.pipeline import inputs
from polycalc.pipeline import service as P
from polycalc.pipeline.schema import default_config

from .conftest import requires_bash

PROFILE = {"host": "maquina.exemplo", "username": "usuario", "auth": "key", "scheduler": "none", "remote_dir": "/trabalho"}
CALC_BINS = {"XTB": "/opt/bin/xtb", "XTB4STDA": "/opt/bin/xtb4stda", "STDA": "/opt/bin/stda"}


def test_default_profile_is_the_marked_one_or_the_first_with_programs(settings):
    assert env.default_profile(settings) is None
    env.save_profile(settings, {**PROFILE, "name": "B-sem-programas"})
    assert env.default_profile(settings) is None                       # sem marca e sem programas: nenhum
    env.save_profile(settings, {**PROFILE, "name": "C-com-programas", "binaries": CALC_BINS})
    assert env.default_profile(settings)["name"] == "C-com-programas"
    env.save_profile(settings, {**PROFILE, "name": "A-marcado", "default": True})
    env.save_profile(settings, {**PROFILE, "name": "D-marcado", "default": True})   # marcar outro tira a marca do anterior
    assert [p["name"] for p in env.list_profiles(settings) if p["default"]] == ["D-marcado"]
    env.save_profile(settings, {**PROFILE, "name": "D-marcado"})                      # cliente sem o campo: a marca fica
    assert env.default_profile(settings)["name"] == "D-marcado"


def test_where_to_run(settings, monkeypatch):
    found = {"found": True, "label": "x"}
    absent = {"found": False, "label": "sTDA"}
    tools = {"XTB": found, "XTB4STDA": found, "STDA": absent}
    monkeypatch.setattr(env, "load_tools", lambda _s: tools)
    assert P.where_to_run(settings) == {"choice": "none", "profile": None, "missing_local": ["sTDA"]}
    env.save_profile(settings, {**PROFILE, "name": "calc", "binaries": CALC_BINS})
    assert P.where_to_run(settings)["choice"] == "remote" and P.where_to_run(settings)["profile"] == "calc"
    tools["STDA"] = found
    assert P.where_to_run(settings)["choice"] == "local"                       # programas aqui vêm primeiro


@requires_bash
def test_exit_75_is_busy_not_a_calculation_error(tmp_path):
    """O wrapper do computador de cálculo sai com 75 quando a máquina fica ocupada: o run.sh deixa o aviso, o
    diagnóstico reconhece "Computador de cálculo ocupado" e o plano é só tentar de novo (sem mudar parâmetro)."""
    script = inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora") + (
        "stage_ocupado() {\n  exit 75\n}\n"
        "stage_falha() {\n  exit 1\n}\n"
        'run_stage P_N1 01_xtb "" stage_ocupado\n'
        'run_stage P_N2 01_xtb "" stage_falha\n')
    for mol in ("P_N1", "P_N2"):
        (tmp_path / mol / "01_xtb").mkdir(parents=True)
    (tmp_path / "run.sh").write_text(script)
    subprocess.run(["bash", str(tmp_path / "run.sh")], check=True, capture_output=True)
    busy, failed = tmp_path / "P_N1" / "01_xtb", tmp_path / "P_N2" / "01_xtb"
    assert (busy / ".polycalc_status").read_text().strip() == "failed" and (busy / "polycalc_busy.log").is_file()
    assert not (failed / "polycalc_busy.log").exists()
    config = default_config()
    found = [d for d in D.diagnose(tmp_path, config) if d.mol_dir == "P_N1"]
    assert [d.rule for d in found] == ["busy"]
    plan = D.plan(config, found)
    assert plan.can_auto and plan.changes == [] and [d.rule for d in plan.fixed] == ["busy"]


class _Conn:
    def __init__(self, fail: str | None = None):
        self.fail, self.commands = fail, []

    def run(self, command, timeout=120):
        self.commands.append(command)
        return 0, "4242\n", ""

    def put_dir(self, local, remote_parent):
        if self.fail:
            raise env.RemoteError(self.fail)


@pytest.fixture()
def package(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(P, "_preflight_remote", lambda *a, **k: None)
    monkeypatch.setattr(P, "_set", lambda *a, **k: None)
    env.save_profile(settings, {**PROFILE, "name": "calc", "binaries": CALC_BINS,
                                "env_exports": "POLYCALC_OMP_STACKSIZE=1G"})
    root = tmp_path / "polycalc_PIPE-X"
    root.mkdir()
    return root


def test_no_queue_submission_carries_the_profile_variables(settings, package):
    conn = _Conn()
    P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=conn)
    line = conn.commands[-1]
    assert "XTB=/opt/bin/xtb" in line and 'POLYCALC_OMP_STACKSIZE="1G"' in line and "nohup bash run.sh" in line


@pytest.mark.parametrize("stderr", ["ssh: connect to host maquina.exemplo port 22: Operation timed out",
                                    "ssh: Could not resolve hostname maquina.exemplo: nodename nor servname provided"])
def test_unreachable_machine_is_offline_without_host(settings, package, stderr):
    with pytest.raises(env.RemoteError) as caught:
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=_Conn(fail=f"Não foi possível criar /x: {stderr}"))
    message = str(caught.value)
    assert message.startswith("Computador de cálculo fora do ar") and "calc" in message and "maquina.exemplo" not in message


def test_other_remote_errors_pass_through(settings, package):
    with pytest.raises(env.RemoteError, match="Permission denied"):
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=_Conn(fail="scp: /trabalho: Permission denied"))


def test_where_to_run_route(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.db import Database
    from polycalc.runners import InlineRunner

    from .conftest import login

    monkeypatch.setattr(P, "where_to_run", lambda _s: {"choice": "none", "profile": None, "missing_local": []})
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        assert c.get("/api/environment/where-to-run").json()["choice"] == "none"

