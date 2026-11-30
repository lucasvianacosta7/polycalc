"""Tabela de orbitais por spin (g-xTB do xtb 6.7.1+): camada fechada não pode virar birradical."""
from polycalc.parsers.xtb import extract_orbital_features

ROWS = """-------------------------------------------------------------
     59        1.0000           -0.3500000              -9.5240
     60        1.0000           -0.3400000              -9.2519
     61        1.0000           -0.3059515              -8.3254 (HOMO)
     62                         -0.0203301              -0.5532 (LUMO)
     63                         -0.0074672              -0.2032
-------------------------------------------------------------
               HL-Gap            0.2856214 Eh            7.7722 eV
"""


def _table(spin: str, rows: str = ROWS) -> str:
    return f"{spin} #    Occupation            Energy/Eh            Energy/eV\n{rows}"


def test_closed_shell_printed_per_spin_sums_occupations():
    text = "    * Orbital Energies and Occupations\n" + _table("alpha") + "\n" + _table(" beta")
    found = extract_orbital_features(text)
    assert found["HOMO_eV"] == -8.3254 and found["LUMO_eV"] == -0.5532
    assert found["_homo_occupation"] == 2.0


def test_open_shell_per_spin_keeps_single_occupation():
    beta = ROWS.replace("-8.3254 (HOMO)", "-7.9000 (HOMO)")
    text = _table("alpha") + "\n" + _table(" beta", beta)
    assert extract_orbital_features(text)["_homo_occupation"] == 1.0
