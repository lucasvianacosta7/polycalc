"""R7 (M5, privacidade): Avançado → Ambiente mostrava endereço, usuário e pasta de cada perfil, e o e-mail lido, à vista
em capturas e apresentações. Ocultos por padrão, com "mostrar endereço e pastas"; cada visita começa oculta de novo.
Roteador real de app.js num DOM mínimo (tests/js/ux2_nav.mjs), perfil fictício."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web"


def test_environment_hides_address_user_folder_and_mail_until_asked():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    out = subprocess.run([node, str(Path(__file__).parent / "js" / "ux2_nav.mjs"), str(WEB)], capture_output=True,
                         text=True, check=True, timeout=60)
    m5 = json.loads(out.stdout)["results"]["env-m5"]
    nothing = {"host": False, "user": False, "dir": False, "mail": False, "home": False}
    assert m5["toggle"] and m5["hint"]
    # Venustas e Custos (#62 r1): também o valor dos campos (formulário do e-mail, caminho dos programas) e as dicas
    assert m5["hidden"] == nothing, "ao abrir, nada da conta à vista"
    assert m5["shown"] == {"host": True, "user": True, "dir": True, "mail": True, "home": True}, "depois de pedir, tudo"
    assert m5["again"] == nothing, "voltar à tela oculta de novo"
    assert m5["mailClosed"], "com a caixa ligada, o formulário preenchido fica fechado"
    assert m5["sameToggle"] and m5["keptPage"], "o botão troca só os trechos ocultáveis, sem redesenhar a tela"
    t = m5["tests"]
    assert t["ok"] == "Conexão OK com calc (fila: sem fila)."
    assert t["fail"].startswith("Falhou: não consegui conectar com calc.") and "port 22" not in t["fail"]
    assert "mudou desde a última conexão" in t["changed"] and "servidor falso" in t["changed"], "o alerta não se perde"


def test_connection_test_failure_goes_without_user_and_host(settings, monkeypatch):
    """Custos (#62 r1): a falha do teste de conexão trazia usuário@host do ssh; vai sem eles (o original fica no log)."""
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.db import Database
    from polycalc.pipeline import environment as env
    from polycalc.runners import InlineRunner

    from .conftest import login

    profile = {"name": "calc", "host": "calc.test", "port": 22, "username": "fulano", "auth": "key", "scheduler": "slurm",
               "remote_dir": "/trabalho/fulano"}
    env.save_profile(settings, profile)

    def refuse(p):
        raise env.RemoteError("ssh fulano@calc.test: Permission denied (publickey) em /trabalho/fulano")

    monkeypatch.setattr(env, "connect", refuse)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"}, watch_interval=0)
    with TestClient(app) as c:
        login(c)
        r = c.post("/api/environment/profiles/calc/test").json()
    assert r["ok"] is False and "Permission denied" in r["message"]
    assert "fulano" not in r["message"] and "calc.test" not in r["message"]
