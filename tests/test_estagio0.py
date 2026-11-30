"""Estágio 0: CSV de SMILES congelado (pontas, carga, radicais, regra de truncamento, SHA-256)."""
import csv

from polycalc.chem.validation import check_unit, validate_csv
from polycalc.cli import main

P3HT = "[*:1]c1sc([*:2])cc1CCCCCC"
P3HT_T = "[*:1]c1sc([*:2])cc1C"
# Fenila lateral ligada em orto (o defeito suspeito de PTBOQ/PTTBOQ), exemplo sintético
ORTHO = "[*:1]c1ccc(s1)-c1ccccc1[*:2]"
PARA = "[*:1]c1ccc(s1)-c1ccc([*:2])cc1"


def test_p3ht_passes_and_matches_rule():
    c = check_unit("P3HT", P3HT, P3HT_T)
    assert c.ok and not c.review
    assert [s.ring for s in c.sites] == ["tiofeno", "tiofeno"] and c.removed_chains == ["C6H13"]


def test_truncated_must_follow_rule():
    c = check_unit("P3HT", P3HT, "[*:1]c1sc([*:2])cc1")  # H no lugar do CH3: não é a regra
    assert not c.ok and "difere da regra" in c.errors[0]


def test_charge_radical_and_wildcards():
    assert "carga total +1" in check_unit("X", "[*:1]c1ccc([*:2])s1.[NH4+]").errors[0]
    assert any("exatamente um" in e for e in check_unit("X", "[*:1]c1ccc([*:1])s1").errors)
    assert any("desemparelhado" in e for e in check_unit("X", "[*:1]c1ccc([*:2])s1.[CH3]").errors)


def test_ortho_phenyl_is_flagged_para_is_not():
    ortho, para = check_unit("O", ORTHO), check_unit("P", PARA)
    assert ortho.ok and ortho.review and "orto" in ortho.review[0]
    assert para.ok and not para.review
    assert para.sites[1].ring == "benzeno" and para.sites[1].ring_distance == 3


def test_csv_report_and_cli(tmp_path):
    path = tmp_path / "smiles.csv"
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["mol_name", "smiles_F*", "smiles_T*"])
        w.writerow(["P3HT", P3HT, P3HT_T])
        w.writerow(["ORTO", ORTHO, ""])
    r = validate_csv(path)
    assert r["n"] == 2 and r["n_ok"] == 2 and r["n_review"] == 1 and len(r["sha256"]) == 64
    assert main(["validar-smiles", str(path)]) == 0
    report = (tmp_path / "smiles_estagio0.csv").read_text()
    assert r["sha256"] in report and "orto" in report
