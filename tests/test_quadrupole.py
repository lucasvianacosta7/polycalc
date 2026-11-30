"""Invariantes do quadrupolo do xTB e origem (E15-S02: AC-15-6, AC-15-7).

O texto do bloco ``molecular quadrupole`` segue o formato real do xtb 6.x (cabeçalho xx xy yy xz yz zz), com
números inventados. Autovalores esperados calculados à mão.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from polycalc.parsers.xtb import parse_xtb_run

HEADER = """molecular dipole:
                 x           y           z       tot (Debye)
 q only:        0.0         0.0         0.0
   full:        0.0         0.0         0.0         0.000
molecular quadrupole (traceless):
                xx          xy          yy          xz          yz          zz
"""


def out_text(tensor) -> str:
    q = np.array(tensor, float)
    line = " ".join(f"{v:11.3f}" for v in (q[0, 0], q[0, 1], q[1, 1], q[0, 2], q[1, 2], q[2, 2]))
    return HEADER + f" q only:       0.000       0.000       0.000       0.000       0.000       0.000\n   full: {line}\n"


def write(tmp_path, tensor):
    path = tmp_path / "mol.out"
    path.write_text(out_text(tensor))
    return path


def values(result):
    return {r.key: r.value for r in result.properties}


def rotation(seed=0):
    q, _ = np.linalg.qr(np.random.default_rng(seed).normal(size=(3, 3)))
    return q if np.linalg.det(q) > 0 else -q


DIAG = np.diag([2.0, -1.0, -1.0])


def test_ac15_6_eigenvalues_trace_and_anisotropy_of_a_known_tensor(tmp_path):
    v = values(parse_xtb_run(write(tmp_path, DIAG)))
    assert (v["quad_q1"], v["quad_q2"], v["quad_q3"]) == pytest.approx((-1.0, -1.0, 2.0), abs=1e-3)
    assert v["quad_trace"] == pytest.approx(0.0, abs=1e-3)
    # sqrt(((-1+1)² + (-1-2)² + (2+1)²) / 2) = sqrt(9) = 3
    assert v["quad_anisotropy"] == pytest.approx(3.0, abs=1e-3)


@pytest.mark.parametrize("seed", range(4))
def test_ac15_6_rotating_the_tensor_changes_components_but_not_invariants(tmp_path, seed):
    r = rotation(seed)
    base = values(parse_xtb_run(write(tmp_path, DIAG)))
    rotated_tensor = r @ DIAG @ r.T
    other = values(parse_xtb_run(write(tmp_path, rotated_tensor)))
    assert other["Qxx_raw"] != pytest.approx(base["Qxx_raw"], abs=1e-2) or other["Qxy_raw"] != pytest.approx(base["Qxy_raw"], abs=1e-2)
    for key in ("quad_q1", "quad_q2", "quad_q3", "quad_trace", "quad_anisotropy"):
        assert other[key] == pytest.approx(base[key], abs=2e-3), key


def test_ac15_6_missing_quadrupole_gives_no_invariants(tmp_path):
    path = tmp_path / "mol.out"
    path.write_text("nada de quadrupolo aqui\n")
    v = values(parse_xtb_run(path))
    assert v.get("quad_q1") is None and v.get("quad_anisotropy") is None


# ---------------------------------------------------------------- AC-15-7


def xyz(shift=(0.0, 0.0, 0.0)):
    atoms = [("C", -0.7), ("C", 0.7)]  # duas massas iguais: CM no ponto médio
    body = "\n".join(f"{s} {x + shift[0]:.6f} {shift[1]:.6f} {shift[2]:.6f}" for s, x in atoms)
    return f"2\nteste\n{body}\n"


def test_ac15_7_origin_offset_is_measured_and_warned_when_above_0_05_angstrom(tmp_path):
    out = write(tmp_path, DIAG)
    (tmp_path / "xtbopt.xyz").write_text(xyz((1.0, 0.0, 0.0)))
    result = parse_xtb_run(out, opt_xyz=tmp_path / "xtbopt.xyz")
    assert values(result)["quad_origin_offset_A"] == pytest.approx(1.0, abs=1e-4)
    assert any("centro de massa" in w for w in result.warnings)


def test_ac15_7_centered_geometry_gives_no_warning(tmp_path):
    out = write(tmp_path, DIAG)
    (tmp_path / "xtbopt.xyz").write_text(xyz())
    result = parse_xtb_run(out, opt_xyz=tmp_path / "xtbopt.xyz")
    assert values(result)["quad_origin_offset_A"] == pytest.approx(0.0, abs=1e-4)
    assert not any("centro de massa" in w for w in result.warnings)


def test_ac15_7_without_xtbopt_the_origin_is_unknown_and_warned(tmp_path):
    result = parse_xtb_run(write(tmp_path, DIAG))
    assert values(result).get("quad_origin_offset_A") is None
    assert any("origem" in w for w in result.warnings)
    assert math.isfinite(values(result)["quad_anisotropy"])
