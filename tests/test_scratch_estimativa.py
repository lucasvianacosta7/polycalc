"""Pedido 2012, item 3: scratch estimado pelo tamanho da base e conferido contra o espaço livre antes do envio.

Moléculas e números sintéticos (benzeno genérico, saídas de df inventadas). As contagens de funções de base são
públicas (Basis Set Exchange)."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from polycalc.pipeline import inputs, scratch, service, sizing

BENZENE = "12\nbenzeno sintético\n" + "".join(f"C {i:.1f} 0.0 0.0\n" for i in range(6)) \
    + "".join(f"H {i:.1f} 1.0 0.0\n" for i in range(6))
N_BF_SVP = 6 * 14 + 6 * 5  # def2-SVP: C 14, H 5
MATRIX_MB = 8.0 * N_BF_SVP**2 / 2**20
DF = "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/sda1 1000000 1000 {free} 1% /home\n"

requires_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="sem bash")


def _orca(keywords: str, extra: str = "") -> str:
    return f"! {keywords}\n\n%pal nprocs 4 end\n%maxcore 1000\n\n{extra}* xyzfile 0 1 geom.xyz\n"


def _package(root: Path, text: str, *, geometry: bool = True) -> Path:
    stage = root / "MOL_N1" / "04_dft"
    stage.mkdir(parents=True)
    (stage / "dft.inp").write_text(text, encoding="utf-8")
    if geometry:
        (root / "MOL_N1" / "00_ff").mkdir()
        (root / "MOL_N1" / "00_ff" / "geom.xyz").write_text(BENZENE, encoding="utf-8")
    return stage / "dft.inp"


def test_basis_table_counts_spherical_functions():
    assert scratch.count_basis_functions(["C"] * 6 + ["H"] * 6, "def2-SVP") == N_BF_SVP
    assert scratch.count_basis_functions(["C", "H"], "DEF2-svp") == 19  # nome sem diferença de caixa
    # derivadas: def2-TZVP(-f) tira as f do grupo principal; ma-def2 soma s e p difusas fora do H
    tzvp = scratch.basis_table()["def2-tzvp"]
    assert scratch.basis_table()["def2-tzvp(-f)"]["C"] == tzvp["C"] - 7
    assert scratch.basis_table()["def2-tzvp(-f)"]["H"] == tzvp["H"]
    assert scratch.basis_table()["ma-def2-svp"]["C"] == 18 and scratch.basis_table()["ma-def2-svp"]["H"] == 5
    assert scratch.count_basis_functions(["C"], "base-inexistente") is None
    assert scratch.count_basis_functions(["Xe"], "def2-SVP") is None  # elemento fora da tabela (H–Kr)


def test_every_basis_of_the_orca_catalog_has_a_table():
    catalog = json.loads((Path(inputs.__file__).with_name("catalogs") / "orca-6.1.json").read_text())
    names = [b for group in catalog["basis_sets"].values() for b in group]
    assert {n.lower() for n in names} <= set(scratch.basis_table())


@pytest.mark.parametrize("keywords, extra, expected", [
    ("B3LYP def2-SVP", "", scratch.SCF_MATRICES),
    ("B3LYP def2-SVP Opt Freq", "", scratch.SCF_MATRICES + scratch.FREQ_MATRICES_PER_COORD * 3 * 12),
    ("B3LYP def2-SVP Opt NumFreq", "", scratch.SCF_MATRICES),
    ("B3LYP def2-SVP", "%tddft\n  nroots 8\n  tda true\nend\n", scratch.SCF_MATRICES + 8 * scratch.TDDFT_MATRICES_PER_ROOT),
    ("B3LYP def2-SVP", "%tddft\n  Mode sTDA\n  EThresh 7\nend\n", scratch.SCF_MATRICES),
], ids=["scf", "freq", "numfreq", "tddft", "stda"])
def test_matrices_by_task(keywords, extra, expected):
    assert scratch.matrices(_orca(keywords, extra), 12) == expected


def test_estimate_uses_the_initial_geometry_and_the_local_factor(tmp_path):
    inp = _package(tmp_path, _orca("B3LYP def2-SVP D3BJ"))
    est = scratch.estimate_input(inp, "MOL_N1/04_dft/dft.inp", factor=2.0)
    assert (est.basis, est.n_atoms, est.n_basis) == ("def2-SVP", 12, N_BF_SVP)
    assert est.mb == pytest.approx(2.0 * scratch.SCF_MATRICES * MATRIX_MB, rel=1e-12)


def test_no_estimate_for_composite_methods_or_missing_geometry(tmp_path):
    inp = _package(tmp_path / "a", _orca("r2SCAN-3c"))
    assert scratch.estimate_input(inp, "x").reason == "base sem tabela de funções"
    inp = _package(tmp_path / "b", _orca("B3LYP def2-SVP"), geometry=False)
    assert scratch.estimate_input(inp, "x").reason == "geometria inicial não encontrada"


def test_df_parser():
    assert scratch.parse_df_free_mb(DF.format(free=2048)) == 2.0
    assert scratch.parse_df_free_mb("df: /x: No such file or directory\n") is None
    assert scratch.parse_df_free_mb("") is None
    assert scratch.free_space_command("/home/u/pacotes") == (
        "d=/home/u/pacotes; while [ ! -d \"$d\" ] && [ \"$d\" != / ]; do d=$(dirname \"$d\"); done; df -Pk \"$d\"")


def _check(root: Path, free_kb: int | None, node_scratch: bool = False) -> sizing.SizingReport:
    return sizing.check_package(root, "nohup", node_text=None, config=sizing.LocalConfig(),
                                free_text=None if free_kb is None else DF.format(free=free_kb), free_path="/home/u",
                                node_scratch=node_scratch)


def test_free_space_below_the_estimate_blocks_and_below_twice_warns(tmp_path):
    need_kb = scratch.SCF_MATRICES * MATRIX_MB * 1024
    _package(tmp_path / "p1", _orca("B3LYP def2-SVP"))
    rep = _check(tmp_path / "p1", int(need_kb) - 1)
    assert not rep.ok and any("Espaço livre em /home/u" in e and "114 funções de base em def2-SVP" in e
                              for e in rep.errors)
    assert rep.scratch["estimativa_mb"] == pytest.approx(scratch.SCF_MATRICES * MATRIX_MB)
    # gravou a estimativa ao lado do input, para o run.sh
    assert (tmp_path / "p1" / "MOL_N1" / "04_dft" / scratch.ESTIMATE_FILE).read_text() == f"{math.ceil(scratch.SCF_MATRICES * MATRIX_MB)}\n"
    rep = _check(tmp_path / "p1", int(1.5 * need_kb))
    assert rep.ok and any("menos que o dobro" in w for w in rep.warnings)
    rep = _check(tmp_path / "p1", int(3 * need_kb))
    assert rep.ok and not any("Espaço livre" in w for w in rep.warnings)
    assert any("scratch estimado (maior input)" in line for line in rep.lines())


def test_node_scratch_only_warns_and_unknown_free_space_warns(tmp_path):
    _package(tmp_path / "p", _orca("B3LYP def2-SVP"))
    rep = _check(tmp_path / "p", 1, node_scratch=True)
    assert rep.ok and any("disco do nó" in w for w in rep.warnings)
    rep = _check(tmp_path / "p", None)
    assert rep.ok and any("Espaço livre da pasta do pacote não conferido" in w for w in rep.warnings)


def test_missing_estimate_warns_and_removes_an_old_estimate_file(tmp_path):
    inp = _package(tmp_path / "p", _orca("r2SCAN-3c"))
    (inp.parent / scratch.ESTIMATE_FILE).write_text("999\n")
    rep = _check(tmp_path / "p", 10)
    assert rep.ok and any("Scratch não estimado: MOL_N1/04_dft/dft.inp (base sem tabela" in w for w in rep.warnings)
    assert not (inp.parent / scratch.ESTIMATE_FILE).exists()


def test_local_factor_is_validated(tmp_path):
    (tmp_path / sizing.CONFIG_NAME).write_text(json.dumps({"fator_scratch": 3}))
    assert sizing.load_local_config(tmp_path).scratch_factor == 3.0
    for bad in (0, -1, True, "x", 1e9):
        (tmp_path / sizing.CONFIG_NAME).write_text(json.dumps({"fator_scratch": bad}))
        with pytest.raises(sizing.ServiceError, match="Fator do scratch"):
            sizing.load_local_config(tmp_path)


class DfConn:
    def __init__(self, free_kb: int):
        self.free_kb, self.commands = free_kb, []

    def run(self, command, timeout=120):
        self.commands.append(command)
        return (0, DF.format(free=self.free_kb), "") if "df -Pk" in command else (127, "", "")


def test_preflight_runs_df_on_the_package_folder_and_blocks(settings, tmp_path):
    settings.ensure_dirs()
    _package(tmp_path / "p", _orca("B3LYP def2-SVP"))
    conn = DfConn(1)
    with pytest.raises(sizing.PreflightError, match="Espaço livre em /scratch/u"):
        service._preflight_remote(settings, tmp_path / "p", "nohup", {"remote_dir": "/scratch/u/"}, conn,
                                  lambda _m: None)
    assert any(c.startswith("d=/scratch/u;") for c in conn.commands)
    logs: list[str] = []  # com POLYCALC_SCRATCH no perfil: só aviso (o run.sh confere o disco do nó)
    service._preflight_remote(settings, tmp_path / "p", "nohup",
                              {"remote_dir": "/scratch/u", "env_exports": "POLYCALC_SCRATCH=/tmp/no"}, conn, logs.append)
    assert any("AVISO" in line and "disco do nó" in line for line in logs)


def _scratch_fits(tmp_path: Path, need: str | None) -> subprocess.CompletedProcess:
    stage = tmp_path / "stage"
    stage.mkdir(exist_ok=True)
    if need is not None:
        (stage / scratch.ESTIMATE_FILE).write_text(need)
    header = inputs.RUN_HEADER.format(uid="X", version="0", created="agora")
    script = header + f'cd {stage}\nif scratch_fits {tmp_path}; then echo NO; else echo PASTA; fi\n'
    return subprocess.run(["bash", "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=30)


@requires_bash
def test_run_sh_falls_back_to_the_stage_folder_when_the_node_disk_is_short(tmp_path):
    out = _scratch_fits(tmp_path, "999999999999\n")
    assert out.stdout.strip() == "PASTA" and "o ORCA roda na pasta da etapa" in out.stderr
    assert "MB estimados" in (tmp_path / "stage" / "polycalc_scratch.log").read_text()
    out = _scratch_fits(tmp_path, "1\n")
    assert out.stdout.strip() == "NO" and not (tmp_path / "stage" / "polycalc_scratch.log").exists()


@requires_bash
def test_run_sh_without_estimate_keeps_the_node_disk(tmp_path):
    assert _scratch_fits(tmp_path, None).stdout.strip() == "NO"
    assert 'scratch_fits "$POLYCALC_SCRATCH"; then' in inputs.orca_stage_script("dft", {
        "geometry": "xtb", "restart_from_last": False, "freq_imag_tol": 0, "freq_imag_max": 0})
