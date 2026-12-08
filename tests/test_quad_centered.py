"""Opção ``xtb.quad_centered``: quadrupolo num ponto único sobre a cópia centrada da geometria final.

Garantias testadas: (1) ligada por padrão (GFN2 e g-xTB) e, desligada, o script da etapa xTB não muda; (2) só aparece para métodos
que imprimem o quadrupolo; (3) o centrador dá a mesma geometria para qualquer translação/rotação da molécula;
(4) com ``quad.out`` presente, o parser usa dipolo e quadrupolo dele e mede a origem na cópia centrada.
"""

from __future__ import annotations

import math
import subprocess
import sys

import numpy as np

from polycalc.parsers.xtb import parse_xtb_run
from polycalc.pipeline import inputs
from polycalc.pipeline.schema import STAGES

PRM = dict(method="gfn2", opt_level="tight", charge=0, uhf=0, etemp=300, solvation="none", solvent=None, acc=1.0,
           iterations=1000, cycles=0, gfnff_preopt_min_n=0, max_restarts=2, hessian_max_n=2, vipea=True,
           vipea_method="same", vipea_solvents="chloroform", threads=4, extra_args="")

# 2,2'-bitiofeno com metilas (HT), geometria qualquer
MOL = """C 0.0000 0.0000 0.0000
C 1.3700 0.0000 0.0000
C 1.9000 1.2900 0.0000
C 0.8900 2.2300 0.0100
S -0.6200 1.5900 0.0000
C 3.3600 1.6400 0.0200
C 4.0000 2.8600 0.3100
C 5.3800 2.7700 0.2400
C 5.8200 1.4900 -0.1000
S 4.4800 0.5000 -0.2700
C 3.2500 4.1200 0.6200
H -0.5300 -0.9500 0.0000
H 1.9600 -0.9100 0.0000
H 1.0000 3.3100 0.0200
H 6.0500 3.6000 0.4300
H 6.8500 1.1600 -0.2300
H 3.9000 4.9900 0.7500
H 2.6200 4.0000 1.5100
H 2.5900 4.3300 -0.2300"""


def _xtb_param(key):
    stage = next(s for s in STAGES if s["id"] == "xtb")
    return next(p for p in stage["params"] if p["key"] == key)


def test_option_is_on_by_default_and_limited_to_methods_with_quadrupole():
    """Nexus (08/12): o xtb refere o quadrupolo à origem das coordenadas (molmom soma sobre xyz sem deslocar); a cópia
    centrada vira o padrão no GFN2 e no g-xTB, e o aviso de origem deixa de aparecer no cálculo padrão."""
    prm = _xtb_param("quad_centered")
    assert prm["type"] == "toggle" and prm["default"] is True
    assert "μ·d" in prm["help"] and "quad_origin_offset_A" in prm["help"] and "Se, Br, I" in prm["help"]
    assert set(prm["show_if"]["method"]) == {"gfn2", "gxtb_tblite"}


def test_script_unchanged_when_option_off():
    base = inputs.xtb_stage_script(PRM)
    assert inputs.xtb_stage_script({**PRM, "quad_centered": False}) == base
    assert "quad" not in base and "POLYCALC_CENTER" not in base


def test_script_adds_single_point_in_subfolder_when_on():
    on = inputs.xtb_stage_script({**PRM, "quad_centered": True})
    base = inputs.xtb_stage_script(PRM)
    assert on.startswith(base.rsplit("test -s xtbopt.xyz", 1)[0])  # tudo o que vinha antes fica igual
    assert "mkdir -p quad" in on and "> ../quad.out" in on and "--opt" not in on.split("mkdir -p quad", 1)[1]
    assert on.rstrip().endswith("test -s xtbopt.xyz")
    # métodos sem quadrupolo: nada muda
    assert inputs.xtb_stage_script({**PRM, "method": "gfn1", "quad_centered": True}) == inputs.xtb_stage_script({**PRM, "method": "gfn1"})


def _center(tmp_path, coords, name):
    lines = MOL.splitlines()
    el = [line.split()[0] for line in lines]
    xyz = tmp_path / f"{name}.xyz"
    xyz.write_text(f"{len(el)}\n{name}\n" + "".join(f"{e} {x:.8f} {y:.8f} {z:.8f}\n" for e, (x, y, z) in zip(el, coords)))
    out = subprocess.run([sys.executable, "-", str(xyz)], input=inputs.CENTER_XYZ_PY, capture_output=True, text=True, check=True)
    body = out.stdout.splitlines()[2:]
    return el, np.array([[float(v) for v in line.split()[1:4]] for line in body])


def test_centering_is_invariant_to_translation_and_rotation(tmp_path):
    X = np.array([[float(v) for v in line.split()[1:4]] for line in MOL.splitlines()])
    a, b = 0.9, -0.4
    R = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]]) @ \
        np.array([[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]])
    el, A = _center(tmp_path, X, "a")
    _, B = _center(tmp_path, X @ R.T + np.array([3.0, -7.0, 2.5]), "b")
    assert np.abs(A - B).max() < 1e-6
    m = np.array([{"H": 1.008, "C": 12.011, "S": 32.06}[e] for e in el])
    assert np.linalg.norm((m[:, None] * A).sum(0) / m.sum()) < 1e-8
    inertia = sum(mi * (np.dot(c, c) * np.eye(3) - np.outer(c, c)) for mi, c in zip(m, A))
    off = inertia - np.diag(np.diag(inertia))
    assert np.abs(off).max() < 1e-6 and np.diag(inertia)[0] <= np.diag(inertia)[1] <= np.diag(inertia)[2]


QBLOCK = """molecular dipole:
                 x           y           z       tot (Debye)
 q only:        0.073       0.094       0.000
   full:        0.073       0.060       0.001       0.240
molecular quadrupole (traceless):
                xx          xy          yy          xz          yz          zz
 q only:        3.674      -3.280      -0.030       0.019      -0.006      -3.644
  q+dip:        8.358      -4.020      -2.299       0.040      -0.013      -6.059
   full:        {xx}      -3.904      -3.375       0.037      -0.011      -4.521
"""


def test_parser_prefers_quad_out_and_checks_origin_on_centered_copy(tmp_path):
    (tmp_path / "xtb.out").write_text(QBLOCK.format(xx="9.001"))
    (tmp_path / "xtbopt.xyz").write_text("2\nfora da origem\nH 1.0 0.0 0.0\nH 1.74 0.0 0.0\n")
    without = {p.key: p.value for p in parse_xtb_run(tmp_path / "xtb.out", None, tmp_path / "xtbopt.xyz").properties}
    assert math.isclose(without["Qxx_raw"], 9.001) and without["quad_origin_offset_A"] > 1.0

    (tmp_path / "quad.out").write_text(QBLOCK.format(xx="7.896"))
    (tmp_path / "quad").mkdir()
    (tmp_path / "quad" / "input.xyz").write_text("2\ncentrado\nH -0.37 0.0 0.0\nH 0.37 0.0 0.0\n")
    res = parse_xtb_run(tmp_path / "xtb.out", None, tmp_path / "xtbopt.xyz")
    got = {p.key: p for p in res.properties}
    assert math.isclose(got["Qxx_raw"].value, 7.896) and got["Qxx_raw"].source_file == "quad.out"
    assert got["quad_origin_offset_A"].value < 1e-9
    assert res.metadata["quadrupole_reference"].startswith("centro de massa")
    assert not any("centro de massa de xtbopt.xyz" in w for w in res.warnings)


def test_default_xtb_stage_runs_the_centered_single_point():
    from polycalc.pipeline.schema import default_config

    prm = default_config()["stages"]["xtb"]["params"]
    assert prm["quad_centered"] is True and prm["method"] in inputs.QUAD_METHODS
    script = inputs.xtb_stage_script(prm)
    assert "POLYCALC_CENTER" in script and "elemento sem massa na tabela" in script


ENERGY = "          | TOTAL ENERGY             {e} Eh   |\n"


def _quad_run(tmp_path, e_opt, e_quad):
    (tmp_path / "xtb.out").write_text(QBLOCK.format(xx="9.001") + ENERGY.format(e=e_opt))
    (tmp_path / "xtbopt.xyz").write_text("2\nfora da origem\nH 1.0 0.0 0.0\nH 1.74 0.0 0.0\n")
    (tmp_path / "quad.out").write_text(QBLOCK.format(xx="7.896") + ENERGY.format(e=e_quad))
    (tmp_path / "quad").mkdir(exist_ok=True)
    (tmp_path / "quad" / "input.xyz").write_text("2\ncentrado\nH -0.37 0.0 0.0\nH 0.37 0.0 0.0\n")
    return parse_xtb_run(tmp_path / "xtb.out", None, tmp_path / "xtbopt.xyz")


def test_centered_single_point_energy_matches_and_gives_no_note(tmp_path):
    res = _quad_run(tmp_path, "-10.123456789012", "-10.123457989012")              # |ΔE| = 1,2e-6 Eh (inventado)
    got = {p.key: p.value for p in res.properties}
    assert math.isclose(got["quad_sp_energy_delta_Eh"], 1.2e-6, rel_tol=1e-6)
    assert "notes" not in res.metadata
    # o bloco sintético não tem orbitais ("Features ausentes"); fora isso, nada de aviso de origem nem de energia
    assert not any("centro de massa" in w or "energia" in w for w in res.warnings)


def test_centered_single_point_energy_mismatch_is_a_note_and_never_demotes(tmp_path):
    res = _quad_run(tmp_path, "-10.123456789012", "-10.120456789012")              # |ΔE| = 3e-3 Eh (inventado)
    assert not any("centro de massa" in w or "energia" in w for w in res.warnings)  # nota, não aviso: não rebaixa
    assert len(res.metadata["notes"]) == 1 and "quad/input.xyz" in res.metadata["notes"][0]
    from polycalc.parsers.xtb import QUAD_ENERGY_TOL_EH

    assert 1e-6 < QUAD_ENERGY_TOL_EH <= 1e-4    # acima do ruído do SCF em gás; com folga para o solvente implícito


def test_run_sh_with_the_default_xtb_stage_runs_the_centering_for_real(tmp_path):
    """O run.sh do padrão é bash válido e a etapa xTB, rodada com um xtb falso, grava quad/input.xyz centrada.
    Antes, o corpo da etapa era indentado inteiro dentro da função: o fim do heredoc do centrador (POLYCALC_CENTER)
    saía com recuo e o run.sh não fechava (bash -n: "unexpected end of file") — a opção nunca tinha funcionado."""
    import os
    import shutil

    from polycalc.pipeline.schema import default_config

    if shutil.which("bash") is None:
        import pytest

        pytest.skip("bash não encontrado")
    config = default_config()
    run_sh = inputs.run_script("PIPE-X", "0", "agora", config, ["P_N1"], {"P_N1": 0})
    assert subprocess.run(["bash", "-n"], input=run_sh, text=True, capture_output=True).returncode == 0
    fake = tmp_path / "xtb_falso.sh"
    fake.write_text("#!/usr/bin/env bash\n"
                    'in="$1"; shift\n'
                    'case " $* " in *" --opt "*) cp "$in" xtbopt.xyz; echo "GEOMETRY OPTIMIZATION CONVERGED";; esac\n'
                    'echo "molecular quadrupole (traceless):"\n'
                    'echo "TOTAL ENERGY -1.0 Eh"\n')
    fake.chmod(0o755)
    body = inputs.xtb_stage_script(config["stages"]["xtb"]["params"])
    script = inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora") + (
        "stage_xtb() {\n" + inputs._indent_stage(body) + "\n}\n" 'run_stage P_N1 01_xtb "" stage_xtb\n')
    stage = tmp_path / "P_N1" / "01_xtb"
    stage.mkdir(parents=True)
    (tmp_path / "P_N1" / "00_ff").mkdir()
    (tmp_path / "P_N1" / "00_ff" / "geom.xyz").write_text(f"{len(MOL.splitlines())}\nqualquer\n{MOL}\n")
    (tmp_path / "run.sh").write_text(script)
    path = f"{os.path.dirname(sys.executable)}:/usr/bin:/bin"
    run = subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True,
                         env={"PATH": path, "XTB": str(fake)})
    centered = stage / "quad" / "input.xyz"
    assert centered.is_file(), run.stdout + run.stderr + (stage / "xtb.err").read_text(errors="replace")
    assert "quadrupolo centrado:" not in (stage / "xtb.err").read_text(errors="replace")
    masses = {"C": 12.011, "H": 1.008, "S": 32.06}
    rows = [line.split() for line in centered.read_text().splitlines()[2:] if line.strip()]
    total = sum(masses[r[0]] for r in rows)
    com = [sum(masses[r[0]] * float(r[k]) for r in rows) / total for k in (1, 2, 3)]
    assert max(abs(c) for c in com) < 1e-6


class _ShellConn:
    """Conexão de mentira que roda o comando da coleta (find + tar) num shell local: o caminho remoto de verdade, sem ssh."""

    def run_bytes(self, command, timeout=3600):
        run = subprocess.run(["sh", "-c", command], capture_output=True, timeout=60)
        return run.returncode, run.stdout, run.stderr.decode(errors="replace")


def test_default_remote_fetch_brings_the_centered_quadrupole_files(tmp_path):
    """R6 (Venustas): a coleta padrão ("summary") não trazia quad.out, quad/input.xyz nem xtb.err; o parser não os via e
    o cálculo remoto padrão voltava com o aviso de origem. Aqui a coleta roda o mesmo find + tar do computador de
    cálculo sobre um pacote sintético e o parser lê o resultado baixado."""
    import shutil

    import pytest

    from polycalc.pipeline import environment as env

    if not (shutil.which("find") and shutil.which("tar")):
        pytest.skip("find ou tar não encontrado")
    stage = tmp_path / "remoto" / "PIPE-X" / "P_N1" / "01_xtb"
    (stage / "quad").mkdir(parents=True)
    (stage / "hess").mkdir()
    (stage / "xtb.out").write_text(QBLOCK.format(xx="9.001") + ENERGY.format(e="-10.123456789012"))
    (stage / "xtbopt.xyz").write_text("2\nfora da origem\nH 1.0 0.0 0.0\nH 1.74 0.0 0.0\n")
    (stage / "quad.out").write_text(QBLOCK.format(xx="7.896") + ENERGY.format(e="-10.123457989012"))  # inventado
    (stage / "quad" / "input.xyz").write_text("2\ncentrado\nH -0.37 0.0 0.0\nH 0.37 0.0 0.0\n")
    (stage / "xtb.err").write_text("normal termination of xtb\n")
    (stage / "input.xyz").write_text("2\nentrada\nH 0 0 0\nH 0.74 0 0\n")           # não é do resumo
    (stage / "hess" / "input.xyz").write_text("2\nhessiana\nH 0 0 0\nH 0.74 0 0\n")  # não é do resumo
    (stage / "quad" / "xtb.err").write_text("")                                     # o nome casa: vem junto, é pequeno

    local = tmp_path / "local"
    env.fetch_results(_ShellConn(), str(tmp_path / "remoto" / "PIPE-X"), local)
    got = local / "PIPE-X" / "P_N1" / "01_xtb"
    for name in ("xtb.out", "xtbopt.xyz", "quad.out", "quad/input.xyz", "xtb.err"):
        assert (got / name).is_file(), name
    assert not (got / "input.xyz").exists() and not (got / "hess" / "input.xyz").exists()

    res = parse_xtb_run(got / "xtb.out", None, got / "xtbopt.xyz")
    props = {p.key: p for p in res.properties}
    assert math.isclose(props["Qxx_raw"].value, 7.896) and props["Qxx_raw"].source_file == "quad.out"
    assert props["quad_origin_offset_A"].value < 1e-9
    assert res.metadata["quadrupole_reference"].startswith("centro de massa")
    assert not any("centro de massa de xtbopt.xyz" in w for w in res.warnings)
