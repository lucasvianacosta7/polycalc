"""Cadastro, login e sessão do pesquisador (E11-S01: AC-11-1; ADR-006, D18; riscos R-19, R-2).

Middleware e cookie reais; o relógio da
sessão é injetável para testar a expiração sem esperar.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.config import load_settings

from .conftest import TEST_PASSWORD, login

WEB = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web"


@pytest.fixture()
def app(tmp_path):
    return create_app(load_settings(tmp_path / "home"), hosts={"testserver"})


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------- unidade


def test_u1_scrypt_hash_format_and_verification():
    from polycalc.services import users

    a, b = users.hash_password(TEST_PASSWORD), users.hash_password(TEST_PASSWORD)
    assert re.fullmatch(r"scrypt\$16384\$8\$1\$[A-Za-z0-9+/=]+\$[A-Za-z0-9+/=]+", a)
    assert a != b  # salt diferente
    assert users.verify_password(TEST_PASSWORD, a) and not users.verify_password("outra-senha-10", a)
    assert TEST_PASSWORD not in a


@pytest.mark.parametrize(("name", "password", "message"), [
    ("", TEST_PASSWORD, "Informe o nome"),
    ("   ", TEST_PASSWORD, "Informe o nome"),
    ("Ana", "123456789", "Pelo menos 10 caracteres"),
])
def test_u2_registration_validation(client, name, password, message):
    r = client.post("/api/auth/register", json={"name": name, "password": password})
    assert r.status_code == 400 and message in r.json()["error"]["message"]


def test_u2_duplicate_name_ignores_case(client):
    login(client, "Ana Souza")
    r = client.post("/api/auth/register", json={"name": "ana souza", "password": TEST_PASSWORD})
    assert r.status_code == 409 and "Já existe um pesquisador com esse nome." in r.json()["error"]["message"]


def test_u3_session_expires_after_idle_and_renews_on_use(app, client):
    clock = app.state.sessions
    login(client)
    clock.advance(7 * 3600)
    assert client.get("/api/projects").status_code == 200  # renova
    clock.advance(7 * 3600)
    assert client.get("/api/projects").status_code == 200
    clock.advance(8 * 3600 + 1)
    r = client.get("/api/projects")
    assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_EXPIRED"



def test_u3b_expired_session_wipes_cluster_passwords(app, client):
    """revisão de segurança A2: sessão vencida apaga as senhas de cluster da memória, como o Sair."""
    from polycalc.pipeline import environment as env

    login(client)
    env.unlock("pbs1", "senha-do-cluster")
    try:
        app.state.sessions.advance(4 * 3600)
        assert client.get("/api/projects").status_code == 200
        assert "pbs1" in env._SESSION_SECRETS  # sessão ativa: a senha continua
        app.state.sessions.advance(8 * 3600 + 1)
        assert client.get("/api/projects").json()["error"]["code"] == "SESSION_EXPIRED"
        assert env._SESSION_SECRETS == {}
    finally:
        env.lock_all()


def test_u3c_sweep_wipes_passwords_without_a_request():
    """revisão de segurança A2: o vigia chama ``sweep``; a senha some mesmo que ninguém volte ao app."""
    from polycalc.services.sessions import SessionStore

    wiped = []
    store = SessionStore(idle_seconds=60, on_expire=lambda: wiped.append(True))
    store.create("u1", "Ana")
    assert store.sweep() == set() and wiped == []
    store.advance(61)
    assert len(store.sweep()) == 1 and wiped == [True]
    assert store.sweep() == set() and wiped == [True]  # nada venceu de novo: não chama outra vez


def test_u3d_expired_message_survives_the_watcher_sweep(app, client):
    """revisão de código D1: o vigia remove a sessão vencida antes de a pessoa voltar; a resposta continua SESSION_EXPIRED."""
    from polycalc.pipeline import environment as env
    from polycalc.services.sessions import SessionStore

    login(client)
    env.unlock("pbs1", "senha-do-cluster")
    try:
        app.state.sessions.advance(8 * 3600 + 1)
        assert len(app.state.sessions.sweep()) == 1  # o que o vigia faz a cada rodada
        assert env._SESSION_SECRETS == {}  # as senhas continuam apagadas
        r = client.get("/api/projects")
        assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_EXPIRED"
    finally:
        env.lock_all()

    store = SessionStore(idle_seconds=60)
    token = store.create("u1", "Ana")
    store.advance(61)
    store.sweep()
    assert store.lookup(token) == ("expired", None)
    store.advance(61)
    store.sweep()  # depois de mais um prazo, o token esquecido vira "missing" (a lista não cresce sem limite)
    assert store.lookup(token) == ("missing", None)
    assert store.lookup("token-que-nunca-existiu") == ("missing", None)


def test_u4_tokens_are_random_and_long(client):
    login(client, "Ana Souza")
    t1 = client.cookies.get("polycalc_session")
    client.post("/api/auth/logout")
    login(client, "Ana Souza")
    t2 = client.cookies.get("polycalc_session")
    assert t1 and t2 and t1 != t2 and len(t1) >= 40


def test_u5_cli_reset_password(tmp_path, monkeypatch, capsys):
    from polycalc import cli

    home = tmp_path / "home"
    app = create_app(load_settings(home), hosts={"testserver"})
    with TestClient(app) as c:
        login(c, "Bruno")
    monkeypatch.setenv("POLYCALC_HOME", str(home))
    answers = iter(["nova-senha-123", "nova-senha-123"])
    monkeypatch.setattr("getpass.getpass", lambda *_a, **_k: next(answers))
    assert cli.main(["user", "reset-password", "Bruno"]) == 0
    with TestClient(create_app(load_settings(home), hosts={"testserver"})) as c:
        assert c.post("/api/auth/login", json={"name": "Bruno", "password": TEST_PASSWORD}).status_code == 401
        assert c.post("/api/auth/login", json={"name": "Bruno", "password": "nova-senha-123"}).status_code == 200
    assert cli.main(["user", "reset-password", "Ninguém"]) == 1
    assert "não encontrado" in capsys.readouterr().err


def test_u6_pipeline_draft_is_per_researcher():
    js = (WEB / "assets" / "pipeline.js").read_text(encoding="utf-8")
    assert "draftKey()" in js and "polycalc-pipeline-draft\"" not in js  # chave vem de session.js, com o uid
    session_js = (WEB / "assets" / "session.js").read_text(encoding="utf-8")
    sign_out = session_js[session_js.index("async function signOut"):]
    assert "clearDraft()" in sign_out and "localStorage.removeItem(draftKey())" in session_js


# ---------------------------------------------------------------- integração


def test_i1_register_sets_hardened_cookie(client):
    r = client.post("/api/auth/register", json={"name": "Ana Souza", "password": TEST_PASSWORD})
    assert r.status_code == 201 and r.json()["name"] == "Ana Souza" and r.json()["uid"].startswith("USR-")
    cookie = r.headers["set-cookie"].lower()
    assert "polycalc_session=" in cookie and "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie


def test_i2_login_right_and_wrong_password(app):
    with TestClient(app) as c:
        login(c)
    with TestClient(app) as c:
        bad = c.post("/api/auth/login", json={"name": "Ana Souza", "password": "errada-errada"})
        assert bad.status_code == 401 and bad.json()["error"]["message"] == "Senha incorreta."
        assert "set-cookie" not in bad.headers
        ok = c.post("/api/auth/login", json={"name": "Ana Souza", "password": TEST_PASSWORD})
        assert ok.status_code == 200 and "polycalc_session=" in ok.headers["set-cookie"]
        assert c.get("/api/auth/me").json()["name"] == "Ana Souza"


OPEN = {"/api/health", "/api/auth/login", "/api/auth/register", "/api/auth/users", "/api/auth/logout", "/api/auth/me"}


def api_routes(app):
    """Todas as rotas da API, lidas do esquema OpenAPI do próprio app (rota nova entra sozinha)."""
    for path, ops in app.openapi()["paths"].items():
        if path.startswith("/api/") and path not in OPEN:
            for method in sorted(m.upper() for m in ops):
                yield method, re.sub(r"\{[^}]+\}", "X", path)


def test_i3_every_api_route_requires_a_session(app, client):
    routes = list(api_routes(app))
    assert len(routes) > 30  # a lista vem do app, não de uma lista escrita à mão
    wrong = [(m, p, client.request(m, p).status_code) for m, p in routes]
    assert [w for w in wrong if w[2] != 401] == []


def test_i3_me_without_session_is_401(client):
    assert client.get("/api/auth/me").status_code == 401


def test_i5_logout_invalidates_the_token(client):
    login(client)
    token = client.cookies.get("polycalc_session")
    assert client.post("/api/auth/logout").status_code == 204
    client.cookies.set("polycalc_session", token)
    assert client.get("/api/projects").status_code == 401


def test_i6_author_is_recorded_on_projects(client):
    me = login(client)
    project = client.post("/api/projects", json={"name": "Doadores"}).json()
    assert project["owner"] == {"uid": me["uid"], "name": "Ana Souza"}
    assert client.get(f"/api/projects/{project['uid']}").json()["owner"]["name"] == "Ana Souza"


# ---------------------------------------------------------------- bordas


def test_e1_accented_name(client):
    assert login(client, "Ana Souza Ângelo")["name"] == "Ana Souza Ângelo"


def test_e2_password_length_boundary(client):
    assert client.post("/api/auth/register", json={"name": "A", "password": "x" * 9}).status_code == 400
    assert client.post("/api/auth/register", json={"name": "A", "password": "x" * 10}).status_code == 201


def test_e3_foreign_host_is_refused_before_session(client):
    login(client)
    assert client.get("/api/projects", headers={"host": "evil.example"}).status_code == 403


def test_e4_logout_in_one_tab_ends_the_other(app):
    with TestClient(app) as tab1, TestClient(app) as tab2:
        login(tab1)
        tab2.cookies.set("polycalc_session", tab1.cookies.get("polycalc_session"))
        assert tab2.get("/api/projects").status_code == 200
        tab1.post("/api/auth/logout")
        assert tab2.get("/api/projects").status_code == 401


def test_e5_first_install_has_no_researchers(client):
    assert client.get("/api/auth/users").json() == []
    login(client, "Bruno")
    login(client, "Ana")
    assert [u["name"] for u in client.get("/api/auth/users").json()] == ["Ana", "Bruno"]  # só nomes, em ordem


def test_e6_password_never_stored_logged_or_returned(app, client):
    r = client.post("/api/auth/register", json={"name": "Ana Souza", "password": TEST_PASSWORD})
    assert TEST_PASSWORD not in r.text
    client.post("/api/auth/login", json={"name": "Ana Souza", "password": "tentativa-errada-1"})
    import logging

    for handler in logging.getLogger("polycalc").handlers:
        handler.flush()
    home = app.state.settings.home
    for path in [p for p in home.rglob("*") if p.is_file()]:
        data = path.read_bytes()
        assert TEST_PASSWORD.encode() not in data and b"tentativa-errada-1" not in data, path
