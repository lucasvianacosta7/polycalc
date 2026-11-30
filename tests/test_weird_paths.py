"""Caminhos com espaço e acento (E10-S03: AC-10-3; risco R-22).

Cada operação roda numa pasta como
``Laboratório Polímeros/Meus Dados/Configurações`` e o resultado é comparado com o de uma pasta comum.
"""

from __future__ import annotations


from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.config import load_settings
from polycalc.db import Database
from polycalc.runners import InlineRunner

from .conftest import login
from .test_api import PTQ10_T, new_project, seed


def client_at(home):
    settings = load_settings(home)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    return TestClient(app), settings


def import_runs(home, results_root):
    """Importa o xTB do PTQ10 e devolve (n_execuções, sha256 dos arquivos, valores)."""
    client, _ = client_at(home)
    with client:
        login(client)  # E11-S01: a API exige sessão
        project = new_project(client)
        seed(client, project, "PTQ10", "truncated", {1: PTQ10_T[1][1], 4: PTQ10_T[4][1]})
        job = client.post(f"/api/projects/{project}/imports", json={"module": "xtb", "root": str(results_root / "xtb")}).json()
        assert client.get(f"/api/jobs/{job['job_uid']}").json()["status"] in ("completed", "completed_with_warnings")
        runs = client.get(f"/api/projects/{project}/runs?module=xtb").json()
        run = client.get(f"/api/runs/{runs[0]['uid']}").json()
        return (len(runs), sorted(f["sha256"] for f in run["files"]),
                {r["key"]: r["value"] for r in run["results"]})


# ---------------------------------------------------------------- bordas


def test_e2_app_boots_and_migrates_in_weird_home(weird_dir):
    client, settings = client_at(weird_dir / "home")
    with client:
        login(client)  # E11-S01: a API exige sessão
        assert client.get("/api/health").json()["app"] == "PolyCalc"
    assert (settings.home / "polycalc.sqlite3").exists()
