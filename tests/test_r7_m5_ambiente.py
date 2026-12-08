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
    nothing = {"host": False, "user": False, "dir": False, "mail": False}
    assert m5["toggle"] and m5["hint"]
    assert m5["hidden"] == nothing, "ao abrir, nada da conta à vista"
    assert m5["shown"] == {"host": True, "user": True, "dir": True, "mail": True}, "depois de pedir, tudo"
    assert m5["again"] == nothing, "voltar à tela oculta de novo"
