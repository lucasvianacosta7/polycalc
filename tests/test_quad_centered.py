"""Opção ``xtb.quad_centered``: quadrupolo num ponto único sobre a cópia centrada da geometria final.

Garantias testadas: (1) desligada por padrão e, desligada, o script da etapa xTB não muda; (2) só aparece para métodos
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


def test_option_is_off_by_default_and_limited_to_methods_with_quadrupole():
    prm = _xtb_param("quad_centered")
    assert prm["type"] == "toggle" and prm["default"] is False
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
