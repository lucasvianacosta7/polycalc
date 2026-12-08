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
    "/Users/fulano/PolyCalc-local/data/pipelines/PIPE-AB/P_N3/01_xtb": "…/PIPE-AB/P_N3/01_xtb",
    "/Users/Ana Souza/PolyCalc-local/data/PIPE-9/P_N1": "…/PIPE-9/P_N1",           # nome com espaço
    "cd: /home/ana/runs/PIPE-X: No such file": "cd: …/PIPE-X: No such file",
    # Venustas (#48 r1): pasta de cluster com o usuário no meio — só da pasta do pacote em diante
    "/scratch/ana/PIPE-1/P_N3/01_xtb": "…/PIPE-1/P_N3/01_xtb",
    "/scratch/proj/ana/PIPE-ABC123": "…/PIPE-ABC123",
    "/scratch/ana/dados": "…",
    "/scratch/ana/dados/saida.out": "…/saida.out",
    "/home/ana": "…",
    "/home/ana/x": "…",
    "~/PolyCalc-local/data/x/y": "…",
    "C:\\Users\\Ana Souza\\xtb\\xtb.exe": "…/xtb.exe",
    # Venustas (#48 r3): login nome.sobrenome, caminho entre aspas ou parênteses, mensagem depois do caminho
    "/scratch/proj/ana.souza": "…",
    "mkdir: cannot create directory ‘/scratch/ana/polycalc’: Permission denied":
        "mkdir: cannot create directory ‘…’: Permission denied",
    "arquivo “/scratch/ana/x/saida.out” vazio": "arquivo “…/saida.out” vazio",
    "pacote (/scratch/ana/PIPE-1/P_N1) enviado": "pacote (…/PIPE-1/P_N1) enviado",
    "Não foi possível criar /home/ana: sem permissão. Libere espaço e tente de novo.":
        "Não foi possível criar …: sem permissão. Libere espaço e tente de novo.",
    # Censor (#48 r3): parênteses fora da pasta pessoal, mensagem depois de /home/<usuário>, URL com /users/
    "(/scratch/ana/PIPE-1/xtb.out)": "(…/PIPE-1/xtb.out)",
    "cd: /home/ana: No such file or directory": "cd: …: No such file or directory",
    "https://exemplo.org/users/ana/x": "https://exemplo.org/users/ana/x",
    # Venustas (#48 r7): home dentro de outra pasta ou colada a uma opção continua escondida
    "(/gpfs/home/ana/job/x.out)": "(…/x.out)",
    # Censor (#48 r4): parênteses antes de outras pastas de cluster
    "(/lustre/proj/ana/saida.out)": "(…/saida.out)",
    "(/gpfs/ana/PIPE-2/P_N1)": "(…/PIPE-2/P_N1)",
    "erro (/gpfs/ana/x)": "erro (…)",
    # Venustas (#50 r1): "(" colado a texto ou a colchetes, antes de pasta de cluster
    "open(/scratch/ana/x.out)": "open(…/x.out)",
    "[(/scratch/ana/PIPE-1/P_N1)]": "[(…/PIPE-1/P_N1)]",
    "{(/gpfs/ana/x)}": "{(…)}",
    "CC(/C=C/C)C": "CC(/C=C/C)C",
    "`/nfs/home/ana/x.out`": "`/nfs…/x.out`",
    "-I/home/ana/include": "-I…/include",
    "[/export/home/ana/x]": "[/export…/x]",
    # linha de comando: o programa continua legível
    "/opt/orca_6/orca job.inp": "…/orca job.inp",
    "/home/ana/bin/xtb geom.xyz --opt": "…/xtb geom.xyz --opt",
    "Conectando a ana@hpc.exemplo.br": "Conectando a <usuário>@<computador de cálculo>",
    # R6 (Venustas): mensagem de tarefa com IP, usuário e caminho da chave
    "ssh: connect to host 192.0.2.10 port 22: Connection refused":
        "ssh: connect to host <endereço IP> port 22: Connection refused",
    "ana@192.0.2.10: Permission denied (publickey); chave ~/.ssh/id_ed25519":
        "<usuário>@<computador de cálculo>: Permission denied (publickey); chave …",
    "xtb 6.7.1, orca 6.1.0": "xtb 6.7.1, orca 6.1.0",
    # Censor (#51 r1): IP no fim da frase; sequência de 5 números não é IP
    "Não consegui conectar a 192.0.2.10.": "Não consegui conectar a <endereço IP>.",
    "versão 1.2.3.4.5": "versão 1.2.3.4.5",
    # o que não é caminho nem usuário@host fica como está (Censor, #48 r1: SMILES com / e @)
    "c1ccc(/C=C/c2ccc(Br)cc2)cc1": "c1ccc(/C=C/c2ccc(Br)cc2)cc1",
    "F/C=C/F": "F/C=C/F",
    "C(/C=C/c1ccccc1)Br": "C(/C=C/c1ccccc1)Br",
    "N[C@@H](C)C(=O)O e [C@H](F)Cl": "N[C@@H](C)C(=O)O e [C@H](F)Cl",
    "Eh/bohr": "Eh/bohr",
    "λ (1/N)": "λ (1/N)",
    "B3LYP/def2-SVP": "B3LYP/def2-SVP",
    "https://exemplo.org/a/b": "https://exemplo.org/a/b",
    "xtb geom.xyz --opt": "xtb geom.xyz --opt",
    "/sk": "/sk",
}
JSON_IN = {"exe": "C:\\Users\\ana\\xtb\\xtb.exe", "smiles": "[*:1]c1ccc(/C=C/c2ccc([*:2])cc2)cc1",
           "dir": "/scratch/ana/PIPE-1/P_N1", "n": 3}
JSON_OUT = {"exe": "…/xtb.exe", "smiles": "[*:1]c1ccc(/C=C/c2ccc([*:2])cc2)cc1", "dir": "…/PIPE-1/P_N1", "n": 3}


def test_hide_paths_shortens_absolute_paths_and_user_at_host(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    script = tmp_path / "hp.mjs"
    script.write_text(
        "globalThis.document = { addEventListener() {} };\n"
        f"const {{ hidePaths, hideJson }} = await import({json.dumps((ASSETS / 'ui.js').as_uri())});\n"
        f"const cases = {json.dumps(list(CASES))};\n"
        f"const obj = {json.dumps(JSON_IN)};\n"
        "const big = (unit) => unit.repeat(Math.ceil(100000 / unit.length));\n"
        "const slow = ['a.a.', '/a', 'a@', '/Users/x', '[C@H]', '(/scratch/a', '‘/a', '/home/a b', 'http://a/', 'https://' + 'x'.repeat(300) + '/home/a '].map((u) => { const t0 = performance.now(); hidePaths(big(u));"
        " return performance.now() - t0; });\n"
        "console.log(JSON.stringify({ got: cases.map((c) => hidePaths(c)), json: JSON.parse(hideJson(obj)), slow }));\n",
        encoding="utf-8")
    out = json.loads(subprocess.run([node, str(script)], capture_output=True, text=True, check=True, timeout=60).stdout)
    assert dict(zip(CASES, out["got"])) == CASES
    assert out["json"] == JSON_OUT          # valor por valor: barras do Windows não dobram, SMILES intacto
    assert max(out["slow"]) < 500, out["slow"]   # Custos (#48 r1): 100 kB em tempo linear (antes, 16 s)


def _show_run() -> str:
    text = (ASSETS / "app.js").read_text(encoding="utf-8")
    start = text.index("async function showRun(")
    return text[start:text.index("\n}\n", start)]


def test_run_sheet_passes_folder_files_metadata_and_warnings_through_hide_paths():
    body = _show_run()
    for field in ("r.source_dir", "f.original_path)"):
        assert re.search(r"hidePaths\([^;]*" + re.escape(field), body), field
    for field in ("hideJson(r.metadata", "hideJson(r.parameters", "hideJson(r.software"):
        assert field in body, field
    assert "hidePaths(e)" in body and "hidePaths(w)" in body
    assert "title: f.original_path" not in body


def test_no_screen_writes_username_at_host_for_a_profile_outside_the_settings_screens():
    text = (ASSETS / "pipeline.js").read_text(encoding="utf-8")
    hits = [m.start() for m in re.finditer(r"\$\{\w+\.username\}@\$\{\w+\.host\}", text)]
    settings = text.index("export async function viewEnvironment(")  # Ambiente: onde o perfil é configurado
    assert all(pos > settings for pos in hits), "seletor e desbloqueio mostram só o nome do perfil"



def test_r6_job_messages_and_plan_notes_pass_through_hide_paths():
    """R6 (Venustas): Visão geral e Cálculos mostravam j.message cru (IP, usuário, caminho da chave)."""
    app = (ASSETS / "app.js").read_text(encoding="utf-8")
    assert "hidePaths(j.message" in app and app.count("hidePaths(job.message") == 2
    assert not re.search(r"[^(]\b(?:j|job)\.message \|\| \"\"\)", app.replace("hidePaths(j.message || \"\")", "")
                         .replace("hidePaths(job.message || \"\")", ""))
    assert "hidePaths(item.message)" in (ASSETS / "tracking.js").read_text(encoding="utf-8")
    assert "hidePaths(job.message)" in (ASSETS / "analysis.js").read_text(encoding="utf-8")


def test_transition_bar_title_uses_the_same_share_as_the_label():
    """Censor (#50 r1): a dica da faixa usa shares[i] (maiores restos), não Math.round do peso."""
    text = (ASSETS / "analysis.js").read_text(encoding="utf-8")
    start = text.index("async function drawTransitions(")
    body = text[start:text.index("\n  }\n", start)]
    assert "${shares[i]}% (orbitais" in body and "Math.round(100 * c.weight" not in body
