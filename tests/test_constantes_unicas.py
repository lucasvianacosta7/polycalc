"""Pedido 1616 (adendo 2), item 2: cada constante física mora num lugar só (``polycalc.constants``).

Procura cópias literais no código e confere que os scripts que rodam fora do PolyCalc (cluster, navegador)
recebem o mesmo número."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from polycalc import constants as C
from polycalc.pipeline import swap_guard

SRC = Path(__file__).resolve().parents[1] / "src" / "polycalc"

# primeiros dígitos de cada constante (e da recíproca, quando alguém a escreve à mão)
FINGERPRINTS = {
    "BOHR_TO_ANGSTROM": r"0\.52917", "ANGSTROM_TO_BOHR": r"1\.88972", "HARTREE_TO_EV": r"27\.211",
    "HARTREE_TO_KCAL_MOL": r"627\.50?9", "EV_TO_KCAL_MOL": r"23\.060", "HC_EV_NM": r"1239\.84",
    "GAS_CONSTANT_KCAL_MOL_K": r"1\.987\d", "HARTREE_J": r"4\.3597", "PLANCK_J_S": r"6\.626\d",
    "ELEMENTARY_CHARGE_C": r"1\.602\d", "AVOGADRO_PER_MOL": r"6\.022\d", "BOLTZMANN_J_K": r"1\.380\d",
}
# a única outra cópia permitida: o navegador não importa Python; o valor é conferido abaixo
ALLOWED = {("web/assets/analysis.js", "HC_EV_NM")}


def test_no_literal_copies_outside_constants_module():
    found = []
    for path in sorted(SRC.rglob("*")):
        if path.suffix not in {".py", ".js"} or path.name == "constants.py":
            continue
        rel = path.relative_to(SRC).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for name, pattern in FINGERPRINTS.items():
                if re.search(rf"(?<![\d.]){pattern}", line) and (rel, name) not in ALLOWED:
                    found.append(f"{rel}:{lineno} ({name})")
    assert not found, "use polycalc.constants em vez da cópia: " + ", ".join(found)


def test_derived_values_follow_from_codata():
    assert C.BOHR_TO_ANGSTROM == C.BOHR_RADIUS_ANGSTROM == 0.529177210903
    assert C.ANGSTROM_TO_BOHR * C.BOHR_TO_ANGSTROM == pytest.approx(1.0, rel=1e-15)
    assert C.HARTREE_TO_EV == pytest.approx(C.HARTREE_J / C.ELEMENTARY_CHARGE_C, rel=1e-15)
    kcal_mol = C.THERMOCHEMICAL_CALORIE_J * 1000 / C.AVOGADRO_PER_MOL
    assert C.HARTREE_TO_KCAL_MOL == pytest.approx(C.HARTREE_J / kcal_mol, rel=1e-15)
    assert C.EV_TO_KCAL_MOL == pytest.approx(C.HARTREE_TO_KCAL_MOL / C.HARTREE_TO_EV, rel=1e-15)
    assert C.HC_EV_NM == pytest.approx(C.PLANCK_J_S * C.SPEED_OF_LIGHT_M_S / C.ELEMENTARY_CHARGE_C * 1e9, rel=1e-15)
    assert C.GAS_CONSTANT_KCAL_MOL_K == pytest.approx(C.BOLTZMANN_J_K * C.AVOGADRO_PER_MOL / 4184, rel=1e-15)
    assert "CODATA 2018" in C.SOURCE


def test_browser_copy_matches():
    js = (SRC / "web" / "assets" / "analysis.js").read_text(encoding="utf-8")
    m = re.search(r"export const HC_EV_NM = ([0-9.]+);", js)
    assert m and float(m.group(1)) == C.HC_EV_NM


def test_cluster_script_receives_the_constant():
    m = re.search(r"^EH_KCAL = (\S+)", swap_guard.SWAP_GUARD_PY, re.M)
    assert m and float(m.group(1)) == C.HARTREE_TO_KCAL_MOL
    assert "@EH_KCAL@" not in swap_guard.SWAP_GUARD_PY
