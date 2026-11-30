"""Upgrade v1.1, lacuna 6: cabeçalhos de segurança e limite de senhas erradas no login.

App real (middleware e cookie de verdade); o relógio do limite é avançado com ``advance``, sem esperar.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.api.app import CSP
from polycalc.config import load_settings
from polycalc.services.sessions import LoginThrottle

from .conftest import TEST_PASSWORD, login

LOCAL = "http://127.0.0.1:8765"


@pytest.fixture()
def client(tmp_path):
    app = create_app(load_settings(tmp_path / "home"), hosts={"testserver"})
    with TestClient(app) as c:
        yield c


def _try(client, password, name="Ana Souza"):
    return client.post("/api/auth/login", json={"name": name, "password": password})


# ---------------------------------------------------------------- limite de login


def test_throttle_locks_on_the_max_attempt_and_unlocks_after_time():
    t = LoginThrottle(max_failures=3, lock_seconds=60)
    assert [t.begin("ana") for _ in range(3)] == [0, 0, 0]  # a 3a ainda confere a senha
    assert t.begin("ana") == 60
    t.advance(59.5)
    assert t.begin("ana") == 1
    t.advance(1)
    assert t.begin("ana") == 0


def test_throttle_success_resets_the_count():
    t = LoginThrottle(max_failures=3, lock_seconds=60)
    t.begin("ana"), t.begin("ana")
    t.succeeded("ana")
    t.begin("ana"), t.begin("ana")
    assert t.begin("ana") == 0


def test_throttle_cancel_gives_the_reservation_back_and_lifts_its_lock():
    t = LoginThrottle(max_failures=3, lock_seconds=60)
    t.begin("ana"), t.begin("ana"), t.begin("ana")  # a 3a bloqueou
    t.cancel("ana")  # mas não conferiu a senha (erro de outro tipo)
    assert t.begin("ana") == 0


def test_throttle_parallel_attempts_check_at_most_max_passwords():
    # revisão de código M1 / revisão de segurança R1: a reserva e a consulta do bloqueio são atômicas.
    t = LoginThrottle(max_failures=5, lock_seconds=300)
    barrier = threading.Barrier(40)

    def attempt(_):
        barrier.wait()
        return t.begin("ana")

    with ThreadPoolExecutor(max_workers=40) as pool:
        results = list(pool.map(attempt, range(40)))
    assert results.count(0) == 5 and all(r > 0 for r in results if r)


def test_five_wrong_passwords_lock_that_name_even_for_the_right_password(client):
    login(client)
    client.post("/api/auth/logout")
    for _ in range(5):
        assert _try(client, "senha-errada-123").status_code == 401
    r = _try(client, TEST_PASSWORD)
    assert r.status_code == 429
    body = r.json()["error"]
    assert body["code"] == "TOO_MANY_ATTEMPTS" and "Espere 5 min" in body["message"]
    assert 290 <= int(r.headers["Retry-After"]) <= 300
    assert "polycalc_session" not in r.cookies


def test_lock_is_per_name_and_ignores_case_and_spaces(client):
    login(client, "Ana Souza")
    login(client, "Bruno Lima")
    client.post("/api/auth/logout")
    for _ in range(5):
        _try(client, "senha-errada-123", name="Ana Souza")
    assert _try(client, TEST_PASSWORD, name="  ana   SOUZA ").status_code == 429
    assert _try(client, TEST_PASSWORD, name="Bruno Lima").status_code == 200


def test_invented_names_do_not_reset_a_real_name_and_are_not_kept(client):
    # revisão de código B1 / revisão de segurança N1: só nomes cadastrados entram no limite.
    login(client)
    client.post("/api/auth/logout")
    for _ in range(4):
        _try(client, "senha-errada-123")
    for i in range(50):
        assert _try(client, "senha-errada-123", name=f"Inventado {i}").status_code == 401
    assert _try(client, "senha-errada-123").status_code == 401  # 5a com o nome real: ainda conferida e bloqueia
    assert _try(client, TEST_PASSWORD).status_code == 429
    assert set(client.app.state.login_throttle._attempts) == {"ana souza"}


def test_lock_ends_after_the_wait_and_right_password_works(client):
    login(client)
    client.post("/api/auth/logout")
    for _ in range(5):
        _try(client, "senha-errada-123")
    client.app.state.login_throttle.advance(301)
    r = _try(client, TEST_PASSWORD)
    assert r.status_code == 200 and "polycalc_session" in r.cookies


def test_failures_for_other_names_do_not_add_up(client):
    login(client)
    client.post("/api/auth/logout")
    for _ in range(10):
        _try(client, "senha-errada-123", name="Ninguém Cadastrado")  # conta para aquele nome, não para Ana
    for _ in range(4):
        _try(client, "senha-errada-123")
    assert _try(client, TEST_PASSWORD).status_code == 200


# ---------------------------------------------------------------- cabeçalhos


@pytest.mark.parametrize("path", ["/", "/assets/app.js", "/api/health"])
def test_security_headers_on_page_assets_and_api(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "same-origin"
    assert r.headers["Content-Security-Policy"] == CSP


def test_csp_blocks_inline_script_and_framing_but_allows_rdkit_svg_styles():
    directives = dict(d.strip().split(" ", 1) for d in CSP.split(";"))
    assert directives["script-src"] == "'self'"
    assert "'unsafe-inline'" in directives["style-src"]  # SVG do RDKit traz atributos style
    assert directives["frame-ancestors"] == "'none'" and directives["object-src"] == "'none'"


def test_referrer_policy_is_not_no_referrer():
    # Com no-referrer o navegador manda "Origin: null" nos POST e o ADR-003 recusaria a própria página.
    from polycalc.api.app import SECURITY_HEADERS

    assert SECURITY_HEADERS["Referrer-Policy"] != "no-referrer"


def test_headers_also_on_refusals_from_the_local_only_middleware(tmp_path):
    app = create_app(load_settings(tmp_path / "home"))
    with TestClient(app, base_url=LOCAL) as c:
        unauth = c.get("/api/projects")
        foreign = c.get("/api/health", headers={"host": "evil.example:8765"})
    for r in (unauth, foreign):
        assert r.status_code in (401, 403)
        assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Content-Security-Policy"] == CSP


def test_api_is_not_cached_and_page_keeps_no_cache(client):
    login(client)
    assert client.get("/api/projects").headers["Cache-Control"] == "no-store"
    assert client.get("/").headers["Cache-Control"] == "no-cache"


def test_docs_page_keeps_working_without_csp(client):
    r = client.get("/docs")
    assert r.status_code == 200
    assert "Content-Security-Policy" not in r.headers
    assert r.headers["X-Content-Type-Options"] == "nosniff"
