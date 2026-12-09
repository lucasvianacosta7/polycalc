"""Pedido 2012, item 3: scratch estimado pelo tamanho da base e conferido contra o espaço livre antes do envio.

Moléculas e números sintéticos (benzeno genérico, saídas de df inventadas). As contagens de funções de base são
públicas (Basis Set Exchange)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from polycalc.pipeline import inputs, scratch, service, sizing
from polycalc.pipeline.schema import default_config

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
    ("B3LYP def2-SVP", "%tddft\n  nroots 8\n  triplets true\nend\n",
     scratch.SCF_MATRICES + 2 * 8 * scratch.TDDFT_MATRICES_PER_ROOT),
    ("B3LYP def2-SVP", "%tddft nroots 8 end\n", scratch.SCF_MATRICES + 8 * scratch.TDDFT_MATRICES_PER_ROOT),
    ("B3LYP def2-SVP", "%TDDFT\n  NRoots 3\n  Triplets false\nEND\n%cis nroots 50 end\n",
     scratch.SCF_MATRICES + 3 * scratch.TDDFT_MATRICES_PER_ROOT),
], ids=["scf", "freq", "numfreq", "tddft", "stda", "tripletos", "uma-linha", "so-o-primeiro-bloco"])
def test_matrices_by_task(keywords, extra, expected):
    assert scratch.matrices(_orca(keywords, extra), 12) == expected


def test_the_tddft_generator_of_polycalc_counts_singlets_and_triplets():
    td = {**default_config()["stages"]["tddft"]["params"], "functional": "B3LYP", "basis": "def2-SVP", "nroots": 6}
    single = scratch.matrices(inputs.orca_tddft_input({**td, "triplets": False}), 12)
    both = scratch.matrices(inputs.orca_tddft_input({**td, "triplets": True}), 12)
    assert single == scratch.SCF_MATRICES + 6 * scratch.TDDFT_MATRICES_PER_ROOT
    assert both == scratch.SCF_MATRICES + 12 * scratch.TDDFT_MATRICES_PER_ROOT


@pytest.mark.parametrize("text", [
    "! B3LYP def2-SVP\n" + "\n" * 300_000 + "* xyzfile 0 1 geom.xyz\n",
    "! B3LYP def2-SVP\n" + "%tddft\n" * 60_000,
    " \t\n" * 200_000 + "%tddft\n" + "nroots\n" * 100_000,
], ids=["linhas-vazias", "tddft-sem-end", "espacos-e-nroots"])
def test_reading_a_forged_input_is_linear(text):
    start = time.perf_counter()
    scratch.basis_in_keywords(text)
    scratch.matrices(text, 12)
    scratch._XYZFILE.search(text)
    assert time.perf_counter() - start < 2.0


def test_the_last_basis_of_the_keyword_lines_wins():
    assert scratch.basis_in_keywords("! B3LYP def2-SVP\n! def2-TZVP TightSCF\n") == "def2-TZVP"
    assert scratch.basis_in_keywords("! B3LYP def2-SVP def2/J\n") == "def2-SVP"
    assert scratch.basis_in_keywords("# ! def2-TZVP\n! r2SCAN-3c\n") is None


def test_xyz_reader_refuses_links(tmp_path):
    real = tmp_path / "real.xyz"
    real.write_text(BENZENE, encoding="utf-8")
    assert scratch.read_xyz_elements(real) == ["C"] * 6 + ["H"] * 6
    (tmp_path / "link.xyz").symlink_to(real)
    assert scratch.read_xyz_elements(tmp_path / "link.xyz") is None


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
        "d=/home/u/pacotes; while [ ! -d \"$d\" ] && [ \"$d\" != / ]; do d=$(dirname -- \"$d\"); done; "
        "df -Pk -- \"$d\"")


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
    block = next(e for e in rep.errors if "Espaço livre em" in e)
    assert "POLYCALC_SCRATCH" in block and "fator_scratch" in block and "Libere espaço" in block
    texts = [block]
    rep = _check(tmp_path / "p1", int(1.5 * need_kb))
    assert rep.ok and any("menos que o dobro dos" in w and "piso" in w for w in rep.warnings)
    texts += rep.warnings
    rep = _check(tmp_path / "p1", int(3 * need_kb))
    assert rep.ok and not any("Espaço livre" in w for w in rep.warnings)
    assert any("scratch estimado (piso, maior input)" in line for line in rep.lines())
    texts += _check(tmp_path / "p1", None).warnings + _check(tmp_path / "p1", 1, node_scratch=True).warnings
    texts = [s for s in texts if "scratch (disco temporário) estimados" in s]
    assert len(texts) == 4 and not any("de o " in s or "do o " in s for s in texts)


def test_node_scratch_only_warns_and_unknown_free_space_warns(tmp_path):
    _package(tmp_path / "p", _orca("B3LYP def2-SVP"))
    rep = _check(tmp_path / "p", 1, node_scratch=True)
    assert rep.ok and any("disco do nó" in w for w in rep.warnings)
    rep = _check(tmp_path / "p", None)
    assert rep.ok and any("Espaço livre da pasta do pacote não conferido; confira à mão" in w for w in rep.warnings)


def test_missing_estimate_warns_and_removes_an_old_estimate_file(tmp_path):
    inp = _package(tmp_path / "p", _orca("r2SCAN-3c"))
    (inp.parent / scratch.ESTIMATE_FILE).write_text("999\n")
    rep = _check(tmp_path / "p", 10)
    assert rep.ok and any("Scratch (disco temporário) não estimado: MOL_N1/04_dft/dft.inp (base sem tabela" in w
                          and "desse input não foi conferido" in w for w in rep.warnings)
    assert not (inp.parent / scratch.ESTIMATE_FILE).exists()


def test_estimate_file_never_writes_through_a_link(tmp_path):
    inp = _package(tmp_path / "p", _orca("B3LYP def2-SVP"))
    outside = tmp_path / "de_fora.txt"
    outside.write_text("conteúdo de fora\n", encoding="utf-8")
    digest = hashlib.sha256(outside.read_bytes()).hexdigest()
    target = inp.parent / scratch.ESTIMATE_FILE
    for make in (os.link, os.symlink):
        target.unlink(missing_ok=True)
        make(outside, target)
        _check(tmp_path / "p", 10**9)
        assert hashlib.sha256(outside.read_bytes()).hexdigest() == digest
        assert not target.is_symlink() and target.stat().st_ino != outside.stat().st_ino
        assert target.read_text() == f"{math.ceil(scratch.SCF_MATRICES * MATRIX_MB)}\n"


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


def _df_free_kb(path: Path) -> int:
    out = subprocess.run(["df", "-Pk", str(path)], capture_output=True, text=True, timeout=30, check=True).stdout
    return int(out.splitlines()[-1].split()[3])


@requires_bash
def test_run_sh_falls_back_to_the_stage_folder_when_the_node_disk_is_short(tmp_path):
    free_mb = _df_free_kb(tmp_path) // 1024
    out = _scratch_fits(tmp_path, f"{2 * free_mb + 2}\n")  # o dobro do livre (a estimativa está em MB, o df em KB)
    assert out.stdout.strip() == "PASTA" and "o ORCA roda na pasta da etapa" in out.stderr
    assert "estimados" in (tmp_path / "stage" / "polycalc_scratch.log").read_text()
    out = _scratch_fits(tmp_path, f"{free_mb // 2}\n")  # a metade do livre
    assert out.stdout.strip() == "NO" and not (tmp_path / "stage" / "polycalc_scratch.log").exists()


@requires_bash
def test_run_sh_reads_the_estimate_safely(tmp_path):
    out = _scratch_fits(tmp_path, "089\n")  # zero à esquerda: decimal, não octal
    assert out.returncode == 0 and out.stdout.strip() == "NO" and "value too great" not in out.stderr
    target = tmp_path / "stage" / scratch.ESTIMATE_FILE
    target.unlink()
    target.symlink_to("/dev/zero")  # link (para algo sem fim) não é lido: usa o disco do nó como sem estimativa
    out = _scratch_fits(tmp_path, None)
    assert out.stdout.strip() == "NO"


def test_run_sh_shows_large_sizes_in_gb(tmp_path):
    if shutil.which("bash") is None or shutil.which("awk") is None:
        pytest.skip("sem bash/awk")
    header = inputs.RUN_HEADER.format(uid="X", version="0", created="agora")
    out = subprocess.run(["bash", "-c", header + "polycalc_size_mb 20480; echo; polycalc_size_mb 3\n"],
                         cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert out.stdout.split("\n")[:2] == ["20.0 GB", "3 MB"]


@requires_bash
def test_run_sh_without_estimate_keeps_the_node_disk(tmp_path):
    assert _scratch_fits(tmp_path, None).stdout.strip() == "NO"
    assert 'scratch_fits "$POLYCALC_SCRATCH"; then' in inputs.orca_stage_script("dft", {
        "geometry": "xtb", "restart_from_last": False, "freq_imag_tol": 0, "freq_imag_max": 0})
