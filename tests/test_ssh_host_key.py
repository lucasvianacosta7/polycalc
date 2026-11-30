"""Modo senha: a chave do servidor é conferida antes de a senha sair do computador (E11-S05, AC-11-6).

Um servidor SSH de verdade (paramiko) escuta em 127.0.0.1; o ``known_hosts`` fica numa pasta pessoal temporária.
"""

from __future__ import annotations

import socket
import subprocess
import threading

import pytest

paramiko = pytest.importorskip("paramiko")

from polycalc.pipeline import environment as env  # noqa: E402

USER, PASSWORD = "pesquisador", "senha-do-cluster-de-teste"


class _Server(paramiko.ServerInterface):
    def __init__(self, seen: list):
        self.seen = seen

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def get_allowed_auths(self, username):
        return "password"

    def check_auth_password(self, username, password):
        self.seen.append(password)  # se a senha chegou aqui, ela saiu do computador
        return paramiko.AUTH_SUCCESSFUL if (username, password) == (USER, PASSWORD) else paramiko.AUTH_FAILED

    def check_channel_exec_request(self, channel, command):
        def answer():
            out = subprocess.run(["bash", "-c", command.decode()], capture_output=True)
            channel.sendall(out.stdout)
            channel.send_exit_status(out.returncode)
            channel.close()

        threading.Thread(target=answer, daemon=True).start()
        return True


@pytest.fixture()
def server():
    """Servidor SSH com senha; devolve a porta, a chave dele e as senhas que recebeu."""
    key, seen = paramiko.RSAKey.generate(2048), []
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)

    def loop():
        while True:
            try:
                client, _ = sock.accept()
            except OSError:
                return
            t = paramiko.Transport(client)
            t.add_server_key(key)
            t.set_subsystem_handler("sftp", paramiko.SFTPServer, paramiko.SFTPServerInterface)
            t.start_server(server=_Server(seen))

    threading.Thread(target=loop, daemon=True).start()
    yield {"port": sock.getsockname()[1], "key": key, "seen": seen}
    sock.close()


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".ssh").mkdir()
    return tmp_path


def _profile(port):
    return {"name": "pbs1", "host": "127.0.0.1", "port": port, "username": USER, "auth": "password"}


def _trust(home, port, key):
    """O que o ``ssh`` do terminal grava quando o pesquisador confirma a chave na primeira vez."""
    hosts = paramiko.HostKeys()
    hosts.add(f"[127.0.0.1]:{port}", key.get_name(), key)
    hosts.save(str(home / ".ssh" / "known_hosts"))


def test_ac11_6_unknown_server_is_refused_before_the_password_is_sent(server, home):
    with pytest.raises(env.RemoteError) as err:
        env.ParamikoSSH(_profile(server["port"]), PASSWORD)
    message = str(err.value)
    assert "ainda não é conhecida" in message
    assert f"ssh -p {server['port']} {USER}@127.0.0.1" in message, "diz como confirmar a chave pelo terminal"
    assert server["seen"] == [], "a senha não pode sair antes de a chave ser conferida"


def test_ac11_6_known_server_connects(server, home):
    _trust(home, server["port"], server["key"])
    conn = env.ParamikoSSH(_profile(server["port"]), PASSWORD)
    assert conn.run("echo polycalc-ok")[1].strip() == "polycalc-ok"
    assert server["seen"] == [PASSWORD]


def test_ac11_6_changed_server_key_blocks_the_connection(server, home):
    _trust(home, server["port"], paramiko.RSAKey.generate(2048))  # o registrado não é o que respondeu
    with pytest.raises(env.RemoteError) as err:
        env.ParamikoSSH(_profile(server["port"]), PASSWORD)
    assert "mudou" in str(err.value)
    assert server["seen"] == []


def test_paramiko_is_a_required_dependency():
    """No PC do lab a senha é o único modo (conta compartilhada, ADR-006): a instalação sempre traz o paramiko."""
    import tomllib
    from pathlib import Path

    deps = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())["project"]["dependencies"]
    assert any(d.split(">")[0].split("=")[0].strip() == "paramiko" for d in deps)
