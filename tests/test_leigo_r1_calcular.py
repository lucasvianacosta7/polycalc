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
    assert P.where_to_run(settings)["choice"] == "local"                       # sem marca, programas aqui vêm primeiro
    env.save_profile(settings, {**PROFILE, "name": "marcado", "default": True})
    assert P.where_to_run(settings) == {"choice": "remote", "profile": "marcado", "missing_local": []}  # a marca vence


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


@requires_bash
@pytest.mark.parametrize("method", ["gfn2", "gxtb"])
def test_exit_75_inside_the_real_xtb_stage_is_busy(tmp_path, method):
    """O 75 do programa chega ao run_stage mesmo nas chamadas que antes engoliam a falha ("|| true") e com o set -e
    ignorado dentro do "if" do run_stage: a etapa deixa o aviso de ocupado, não "otimização sem convergir"."""
    config = default_config()
    prm = {**config["stages"]["xtb"]["params"], "method": method}
    body = inputs.xtb_stage_script(prm)
    fake = tmp_path / "ocupado.sh"
    fake.write_text("#!/usr/bin/env bash\nexit 75\n")
    fake.chmod(0o755)
    script = inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora") + (
        "stage_xtb() {\n" + inputs._indent_stage(body) + "\n}\n"
        'run_stage P_N1 01_xtb "" stage_xtb\n')
    stage = tmp_path / "P_N1" / "01_xtb"
    stage.mkdir(parents=True)
    (stage / "input.xyz").write_text("1\n\nH 0 0 0\n")
    (tmp_path / "P_N1" / "00_ff").mkdir()
    (tmp_path / "P_N1" / "00_ff" / "geom.xyz").write_text("1\n\nH 0 0 0\n")
    (tmp_path / "run.sh").write_text(script)
    run = subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "XTB": str(fake), "GXTB": str(fake)})
    assert (stage / "polycalc_busy.log").is_file(), run.stdout + run.stderr
    assert "sem convergir" not in run.stdout


@pytest.mark.parametrize("program", ["XTB4STDA", "ORCA"])
def test_every_program_call_passes_the_busy_code(program):
    """Todas as chamadas de programa nos scripts das etapas repassam o 75 (nenhuma "|| true" sozinha)."""
    import re

    source = inputs.__file__
    text = open(source, encoding="utf-8").read()
    calls = [line for line in text.splitlines() if re.search(r'"\$(XTB|GXTB|XTB4STDA|STDA|DFTBPLUS|ORCA)"', line)
             and "driver" not in line and not line.lstrip().startswith("#")]
    assert calls and all("BUSY_OR_" in line for line in calls), [c for c in calls if "BUSY_OR_" not in c]
    assert any(f'"${program}"' in c for c in calls)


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



def test_machine_off_during_password_connection_is_offline(settings, package, monkeypatch):
    """Na conexão por senha (paramiko) a máquina desligada levanta OSError já no connect: mesma mensagem, sem host."""
    def refuse(_profile):
        raise TimeoutError("[Errno 60] Operation timed out connecting to maquina.exemplo")
    monkeypatch.setattr(env, "connect", refuse)
    with pytest.raises(env.RemoteError) as caught:
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None)
    assert str(caught.value).startswith("Computador de cálculo fora do ar") and "maquina.exemplo" not in str(caught.value)


def test_missing_key_file_is_not_offline(settings, package, monkeypatch):
    """Erro local (arquivo da chave ausente) não vira "fora do ar": a mensagem original passa."""
    def no_key(_profile):
        raise FileNotFoundError("chave ausente")
    monkeypatch.setattr(env, "connect", no_key)
    with pytest.raises(FileNotFoundError):
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None)


def test_paramiko_unable_to_connect_is_offline(settings, package, monkeypatch):
    """O paramiko recusa com um OSError comum ("Unable to connect to port 22 on …"): é rede, vira "fora do ar"."""
    def refused(_profile):
        raise OSError(None, "Unable to connect to port 22 on maquina.exemplo")
    monkeypatch.setattr(env, "connect", refused)
    with pytest.raises(env.RemoteError) as caught:
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None)
    assert str(caught.value).startswith("Computador de cálculo fora do ar") and "maquina.exemplo" not in str(caught.value)


# ---------------------------------------------------------------- R6: início sem fila que não volta


def test_r6_no_queue_launch_returns_at_once_even_while_run_sh_is_running(tmp_path):
    """R6 (Venustas): o comando de início segurava o canal do ssh até o run.sh acabar e estourava os 120 s. A linha nova
    redireciona entrada, saída e erro, põe só o run.sh no fundo e roda em sh -c (o shell de login pode ser csh)."""
    import shlex
    import shutil
    import time

    (tmp_path / "run.sh").write_text("sleep 5\necho fim\n")
    line = P.nohup_command(shlex.quote(str(tmp_path)), {"binaries": {"XTB": "/opt/bin/xtb"}, "env_exports": "A=1"})
    assert line.startswith("sh -c ") and "< /dev/null" in line and "|| exit 1" in line
    for shell in [s for s in ("bash", "zsh", "dash", "tcsh") if shutil.which(s)]:
        start = time.monotonic()
        run = subprocess.run([shell, "-c", line], capture_output=True, text=True, timeout=10, stdin=subprocess.PIPE)
        assert time.monotonic() - start < 3, shell
        assert run.returncode == 0 and run.stdout.strip().isdigit(), (shell, run.stdout, run.stderr)


class _SlowConn(_Conn):
    """Primeiro comando (o início) estoura o tempo; a conferência devolve o status dado."""

    def __init__(self, status: str):
        super().__init__()
        self.status = status

    def run(self, command, timeout=120):
        self.commands.append(command)
        if len(self.commands) == 1:
            raise subprocess.TimeoutExpired(command, timeout)
        return 0, self.status, ""


def test_r6_launch_timeout_but_package_started_counts_as_submitted(settings, package, monkeypatch):
    seen = {}
    monkeypatch.setattr(P, "_set", lambda db, uid, **f: seen.update(f))
    P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=_SlowConn("running\n"))
    assert seen["status"] == "submitted" and seen["remote_job_id"] == "iniciado" and seen["remote_dir"]


def test_r6_launch_timeout_and_package_not_started_is_a_clear_failure(settings, package):
    with pytest.raises(env.RemoteError) as caught:
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=_SlowConn(""))
    msg = str(caught.value)
    assert "recebeu o pacote, mas o cálculo não começou" in msg and "calc" in msg and "não foi enviado" not in msg


class _DeadConn(_SlowConn):
    """O início e a conferência estouram o tempo: não dá para saber se o pacote começou."""

    def run(self, command, timeout=120):
        self.commands.append(command)
        raise subprocess.TimeoutExpired(command, timeout)


def test_r6_launch_and_check_timeout_says_it_could_not_confirm(settings, package):
    """Condição da Venustas no #51: sem resposta da conferência, a mensagem diz que não deu para confirmar (o cálculo
    pode estar rodando) e não afirma que o pacote não começou nem que não foi enviado."""
    with pytest.raises(env.RemoteError) as caught:
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=_DeadConn(""))
    msg = str(caught.value)
    assert msg.startswith("Não consegui confirmar o início em calc") and "pode estar rodando" in msg
    assert "não começou" not in msg and "não foi enviado" not in msg and "pacote foi copiado" in msg


class _DroppedConn(_SlowConn):
    """O início estoura o tempo e a conferência volta com 255 (ssh sem conexão), sem exceção."""

    def run(self, command, timeout=120):
        self.commands.append(command)
        if len(self.commands) == 1:
            raise subprocess.TimeoutExpired(command, timeout)
        return 255, "", "ssh: connect to host maquina.exemplo port 22: Operation timed out"


def test_r6_check_answered_by_ssh_failure_is_not_a_machine_answer(settings, package):
    """Censor (#51 r2): o ssh devolve 255 sem exceção quando a conexão cai; isso não diz que o pacote não começou."""
    with pytest.raises(env.RemoteError) as caught:
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=_DroppedConn(""))
    msg = str(caught.value)
    assert msg.startswith("Não consegui confirmar o início em calc") and "não começou" not in msg


class _Ssh255Conn(_Conn):
    """O ssh cai no próprio início: sai 255 (ssh) ou -1 (paramiko, canal fechado sem status) sem estourar o tempo."""

    def __init__(self, code: int = 255):
        super().__init__()
        self.code = code

    def run(self, command, timeout=120):
        self.commands.append(command)
        return self.code, "", "ssh: connect to host maquina.exemplo port 22: Connection reset"


@pytest.mark.parametrize("code", [255, -1])
@pytest.mark.parametrize("scheduler", ["none", "slurm", "pbs"])
def test_r6_ssh_dropping_during_launch_is_unconfirmed_not_a_submission_failure(settings, package, code, scheduler):
    """Venustas (#51 r3): 255 no início não é "Falha na submissão": o comando pode ter rodado. Censor (#53 r3): o -1 da
    conexão por senha também, com e sem fila."""
    env.save_profile(settings, {**env.get_profile(settings, "calc"), "scheduler": scheduler})
    with pytest.raises(env.RemoteError) as caught:
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=_Ssh255Conn(code))
    msg = str(caught.value)
    assert msg.startswith("Não consegui confirmar o início em calc") and "maquina.exemplo" not in msg


def test_r6_queue_timeout_warns_the_job_may_have_been_accepted(settings, package):
    profile = env.get_profile(settings, "calc")
    env.save_profile(settings, {**profile, "scheduler": "slurm"})
    with pytest.raises(env.RemoteError) as caught:
        P._submit_remote(None, settings, "PIPE-X", package, "calc", None, conn=_SlowConn(""))
    msg = str(caught.value)
    assert "pode ter sido aceito" in msg and "squeue" in msg and msg.startswith("Não consegui confirmar o início")
