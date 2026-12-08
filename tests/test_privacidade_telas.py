"""R5 (Nexus): nenhuma tela mostra usuário, host ou /home/<usuário> — capturas do PolyCalc vão para figuras de artigo.

hidePaths (ui.js) encurta caminhos absolutos e troca usuário@host; a ficha da execução, o log e o seletor de perfil
passam por ela. Dados fictícios.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"
CASES = {
    "/Users/fulano/PolyCalc-local/data/pipelines/PIPE-AB/P_N3/01_xtb": "…/P_N3/01_xtb",
    "cd: /home/ana/runs/PIPE-X: No such file": "cd: …/runs/PIPE-X: No such file",
    "/scratch/ana/PIPE-1/P_N3/01_xtb": "…/P_N3/01_xtb",
    "/home/ana": "…",
    "/home/ana/x": "…",
    "~/PolyCalc-local/data/x/y": "…/x/y",
    '{"program_call": "/home/ana/bin/xtb geom.xyz"}': '{"program_call": "…/bin/xtb geom.xyz"}',
    "Conectando a ana@hpc.exemplo.br": "Conectando a <usuário>@<computador de cálculo>",
    # o que não é caminho absoluto fica como está
    "Eh/bohr": "Eh/bohr",
    "λ (1/N)": "λ (1/N)",
    "xtb geom.xyz --opt": "xtb geom.xyz --opt",
    "/sk": "/sk",
}


def test_hide_paths_shortens_absolute_paths_and_user_at_host(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    script = tmp_path / "hp.mjs"
    script.write_text(
        "globalThis.document = { addEventListener() {} };\n"
        f"const {{ hidePaths }} = await import({json.dumps((ASSETS / 'ui.js').as_uri())});\n"
        f"const cases = {json.dumps(list(CASES))};\n"
        "console.log(JSON.stringify(cases.map((c) => hidePaths(c))));\n", encoding="utf-8")
    got = json.loads(subprocess.run([node, str(script)], capture_output=True, text=True, check=True, timeout=60).stdout)
    assert dict(zip(CASES, got)) == CASES


def _show_run() -> str:
    text = (ASSETS / "app.js").read_text(encoding="utf-8")
    start = text.index("async function showRun(")
    return text[start:text.index("\n}\n", start)]


def test_run_sheet_passes_folder_files_metadata_and_warnings_through_hide_paths():
    body = _show_run()
    for field in ("r.source_dir", "f.original_path)", "r.metadata", "r.parameters"):
        assert re.search(r"hidePaths\([^;]*" + re.escape(field), body), field
    assert "hidePaths(e)" in body and "hidePaths(w)" in body
    assert "title: f.original_path" not in body


def test_no_screen_writes_username_at_host_for_a_profile_outside_the_settings_screens():
    text = (ASSETS / "pipeline.js").read_text(encoding="utf-8")
    hits = [m.start() for m in re.finditer(r"\$\{\w+\.username\}@\$\{\w+\.host\}", text)]
    settings = text.index("export async function viewEnvironment(")  # Ambiente: onde o perfil é configurado
    assert all(pos > settings for pos in hits), "seletor e desbloqueio mostram só o nome do perfil"
