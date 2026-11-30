"""Guarda de valência (E15-S04): nenhuma geometria com carbono terminal de valência livre entra num cálculo.

O erro que estes testes impedem de voltar: os geradores de XYZ antigos trocavam ``[*:1]``/``[*:2]`` por Fr/Cs e
descartavam os marcadores sem pôr H no lugar. Cada oligômero saía com dois carbonos de valência livre; como o
número de elétrons continuava par, xTB e ORCA rodavam, e o sintoma era um gap xTB perto de zero.

As geometrias "à mão" abaixo foram montadas a partir da geometria experimental do tiofeno (S–C 1,714 Å,
C=C 1,370 Å, C–C 1,423 Å), não geradas pelo PolyCalc. As fórmulas esperadas do PTQ10 vêm da regra de
propagação (cada ligação entre unidades consome 2 H), não da implementação.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from polycalc.chem.valence import ValenceError, check_valence, valence_warnings

# 3-metiltiofeno, C5H6S: anel no plano xy, metila no C3, H nas posições α (C2 e C5) e em C4.
RING = [("S", 0.0000, 0.0000, 0.0000), ("C", 1.2350, -1.1885, 0.0000), ("C", 0.7115, -2.4545, 0.0000),
        ("C", -0.7115, -2.4545, 0.0000), ("C", -1.2350, -1.1885, 0.0000)]
METHYL = [("C", 1.5827, -3.6757, 0.0000), ("H", 2.6305, -3.3751, 0.0000), ("H", 1.3758, -4.2703, 0.8898),
          ("H", 1.3758, -4.2703, -0.8898)]
H_BETA = [("H", -1.3387, -3.3337, 0.0000)]
H_ALPHA = [("H", 2.2903, -0.9589, 0.0000), ("H", -2.2903, -0.9589, 0.0000)]


def xyz(atoms, title="feito à mão") -> str:
    return f"{len(atoms)}\n{title}\n" + "\n".join(f"{s} {x:.4f} {y:.4f} {z:.4f}" for s, x, y, z in atoms) + "\n"


METHYLTHIOPHENE = xyz(RING + METHYL + H_BETA + H_ALPHA)
WITHOUT_ALPHA_H = xyz(RING + METHYL + H_BETA)  # o defeito dos geradores antigos: C5H4S


# ---------------------------------------------------------------- tarefa 1: a guarda


def test_correct_methylthiophene_passes():
    report = check_valence(METHYLTHIOPHENE)
    assert report.ok and report.undercoordinated == []
    assert report.formula == "C5H6S" and report.n_atoms == 12
    assert report.n_electrons == 5 * 6 + 6 + 16 and report.even_electrons is True


def test_ring_without_the_two_alpha_hydrogens_fails_and_names_both_carbons():
    report = check_valence(WITHOUT_ALPHA_H)
    assert not report.ok and report.formula == "C5H4S"
    assert [(a["index"], a["symbol"], a["neighbors"], a["minimum"]) for a in report.undercoordinated] == [
        (2, "C", 2, 3), (5, "C", 2, 3)]
    # A armadilha: faltam DOIS H, então o número de elétrons continua par e os programas rodam.
    assert report.even_electrons is True
    message = report.message()
    assert "C2" in message and "C5" in message and "2 vizinho" in message and "C5H4S" in message


def test_one_missing_hydrogen_is_also_caught_and_electrons_become_odd():
    report = check_valence(xyz(RING + METHYL + H_BETA + H_ALPHA[:1]))
    assert [a["index"] for a in report.undercoordinated] == [5]
    assert report.even_electrons is False


@pytest.mark.parametrize(("atoms", "bad"), [
    ([("N", 0, 0, 0), ("H", 1.01, 0, 0)], [(1, "N")]),  # N com 1 vizinho
    ([("O", 0, 0, 0), ("C", 5, 0, 0), ("H", 5, 1.09, 0), ("H", 5, -0.55, 0.94), ("H", 5, -0.55, -0.94), ("H", 6.09, 0, 0)],
     [(1, "O")]),  # O solto
    ([("S", 0, 0, 0), ("O", 9, 9, 9), ("H", 9.96, 9, 9), ("H", 8.76, 9.93, 9)], [(1, "S")]),  # S solto, água correta
])
def test_minimum_neighbors_for_n_o_s(atoms, bad):
    report = check_valence(xyz(atoms))
    assert [(a["index"], a["symbol"]) for a in report.undercoordinated] == bad


def test_bond_threshold_is_1_2_times_the_sum_of_covalent_radii():
    # C–H: (0,76 + 0,31) × 1,2 = 1,284 Å. Metano com um H a 1,28 Å passa; a 1,29 Å o carbono fica com 3 vizinhos...
    def methane(d):
        return xyz([("C", 0, 0, 0), ("H", d, 0, 0), ("H", -0.36, 1.03, 0), ("H", -0.36, -0.51, 0.89), ("H", -0.36, -0.51, -0.89)])

    assert check_valence(methane(1.28)).ok
    far = check_valence(methane(1.29))
    assert far.ok, "3 vizinhos ainda satisfazem o mínimo do carbono"
    # ...e o etileno com um H afastado deixa o carbono com 2.
    ethylene = [("C", 0, 0, 0), ("C", 1.33, 0, 0), ("H", -0.57, 0.92, 0), ("H", -0.57, -1.6, 0), ("H", 1.9, 0.92, 0), ("H", 1.9, -0.92, 0)]
    assert [a["index"] for a in check_valence(xyz(ethylene)).undercoordinated] == [1]


def test_unknown_element_and_bad_input():
    report = check_valence(xyz([("Xx", 0, 0, 0), ("C", 5, 0, 0), ("H", 5, 1.09, 0), ("H", 5, -0.55, 0.94), ("H", 5, -0.55, -0.94),
                                ("H", 6.09, 0, 0)]))
    assert report.unknown_elements == ["Xx"] and report.n_electrons is None and report.even_electrons is None
    with pytest.raises(ValueError):
        check_valence("isto não é um xyz")


def test_leftover_connection_marker_is_refused():
    """O outro jeito de errar: o marcador (Fr/Cs do construtor por unidades) fica na geometria em vez de virar H."""
    with_marker = xyz(RING + METHYL + H_BETA + H_ALPHA[:1] + [("Fr", -2.9, -0.83, 0.0)])
    report = check_valence(with_marker)
    assert not report.ok and report.undercoordinated == [] and report.markers == [{"index": 12, "symbol": "Fr"}]
    assert "Fr12" in report.message() and "marcador" in report.message()


def test_guard_does_not_import_rdkit():
    import polycalc.chem.valence as valence

    source = Path(valence.__file__).read_text()
    assert "rdkit" not in source.lower() and "import numpy" in source


# ---------------------------------------------------------------- tarefa 1 e 5: geometrias do PolyCalc

rdkit = pytest.importorskip("rdkit")
from polycalc.pipeline import geometry  # noqa: E402

THIOPHENE = "[*:1]c1ccc([*:2])s1"
EXAMPLES = Path(__file__).resolve().parents[1] / "exemplos" / "polimeros_teste.csv"


def test_n2_oligomer_from_build_3d_units_passes():
    result = geometry.build_3d_units(THIOPHENE, 2)
    report = check_valence(result.xyz)
    assert report.ok and report.formula == "C8H6S2" and report.even_electrons


def ptq10_truncated() -> str:
    """PTQ10 de ``exemplos/polimeros_teste.csv`` com a cadeia lateral capeada (CH3) pela regra do PolyCalc."""
    import csv

    from polycalc.chem.capping import cap_side_chains

    with EXAMPLES.open(newline="") as fh:
        row = next(r for r in csv.DictReader(fh) if r["mol_name"] == "PTQ10")
    return cap_side_chains(row["smiles_F*"], cap="CH3").smiles


def element_counts(xyz_block: str) -> Counter:
    lines = xyz_block.splitlines()
    return Counter(line.split()[0] for line in lines[2:2 + int(lines[0])])


# N = 1: C13H8F2N2OS, 27 átomos. Cada ligação entre unidades consome 2 H (um de cada ponta):
# N unidades = N × C13H6F2N2OS + 2 H das duas extremidades.
UNIT = Counter({"C": 13, "H": 6, "F": 2, "N": 2, "O": 1, "S": 1})


@pytest.mark.parametrize(("n", "formula", "n_atoms"), [
    (1, "C13H8F2N2OS", 27), (2, "C26H14F4N4O2S2", 52), (4, "C52H26F8N8O4S4", 102)])
def test_ptq10_truncated_units_builder_has_hydrogens_on_both_ends(n, formula, n_atoms):
    expected = Counter({k: v * n for k, v in UNIT.items()})
    expected["H"] += 2
    assert sum(expected.values()) == n_atoms  # a regra de propagação fecha com o número de átomos esperado
    result = geometry.build_3d("", "UFF", 50, 2000, 42, template=ptq10_truncated(), n_units=n, builder="units")
    assert element_counts(result.xyz) == expected and result.n_atoms == n_atoms
    report = check_valence(result.xyz)
    assert report.ok, report.message()
    assert report.formula == formula and report.even_electrons
    assert result.valence["ok"] is True and result.valence["formula"] == formula


def test_ptq10_without_terminal_h_would_be_the_old_formula_and_fails():
    """A fórmula antiga (C13H6 no monômero, C52H24 em N = 4) é exatamente a geometria atual menos os 2 H das pontas."""
    result = geometry.build_3d("", "UFF", 50, 2000, 42, template=ptq10_truncated(), n_units=1, builder="units")
    atoms = [line.split() for line in result.xyz.splitlines()[2:]]
    assert len(atoms) == 27 and [a[0] for a in atoms[-2:]] == ["H", "H"]
    # Os H das pontas são os dois últimos átomos: o construtor os acrescenta por último (AddHs com coordenadas).
    broken = atoms[:-2]
    report = check_valence(f"{len(broken)}\nsem H das pontas\n" + "\n".join(" ".join(a) for a in broken) + "\n")
    assert report.formula == "C13H6F2N2OS" and len(report.undercoordinated) == 2
    assert {a["symbol"] for a in report.undercoordinated} == {"C"}


# ---------------------------------------------------------------- tarefa 2: ligada ao pipeline


def broken_result(*args, **kwargs):
    return geometry.GeometryResult(xyz=WITHOUT_ALPHA_H, method="UFF", energy=0.0, energy_unit="kcal/mol",
                                   n_conformers_requested=1, n_conformers_embedded=1, converged=True,
                                   formula="C5H4S", n_atoms=10, seed=42)


@pytest.mark.parametrize("builder", ["units", "whole"])
def test_build_3d_refuses_a_geometry_with_free_valence_in_both_builders(monkeypatch, builder):
    monkeypatch.setattr(geometry, "build_3d_units", broken_result)
    monkeypatch.setattr(geometry, "_build_3d_whole", broken_result)
    with pytest.raises(ValenceError) as err:
        geometry.build_3d("Cc1ccsc1", "UFF", 1, 200, 42, template=THIOPHENE, n_units=1, builder=builder)
    assert isinstance(err.value, geometry.GeometryError)
    assert "C2" in str(err.value) and "C5" in str(err.value) and "valência livre" in str(err.value)


def result_with(xyz_block, formula):
    return lambda *a, **k: geometry.GeometryResult(
        xyz=xyz_block, method="UFF", energy=0.0, energy_unit="kcal/mol", n_conformers_requested=1,
        n_conformers_embedded=1, converged=True, formula=formula, n_atoms=int(xyz_block.split()[0]), seed=42)


def test_missing_atom_that_neighbors_do_not_reveal_is_caught_by_the_formula(monkeypatch):
    """Um H a menos na metila deixa o carbono com 3 vizinhos (passa no mínimo), mas a fórmula não fecha com o SMILES."""
    without_methyl_h = xyz(RING + METHYL[:-1] + H_BETA + H_ALPHA)
    assert check_valence(without_methyl_h).ok
    monkeypatch.setattr(geometry, "build_3d_units", result_with(without_methyl_h, "C5H5S"))
    with pytest.raises(ValenceError, match="C5H5S.*C5H6S"):
        geometry.build_3d("Cc1ccsc1", "UFF", 1, 200, 42, template="[*:1]c1scc(C)c1[*:2]", n_units=1, builder="units")


def test_message_tells_missing_atoms_from_broken_bonds(monkeypatch):
    monkeypatch.setattr(geometry, "build_3d_units", result_with(WITHOUT_ALPHA_H, "C5H4S"))
    with pytest.raises(ValenceError, match="fórmula do oligômero é C5H6S"):
        geometry.build_3d("Cc1ccsc1", "UFF", 1, 200, 42, template=THIOPHENE, n_units=1, builder="units")
    # Todos os átomos presentes, mas um H foi parar a 3 Å do carbono: ligação rompida, não átomo faltando.
    stretched = xyz(RING + METHYL + H_BETA + [H_ALPHA[0], ("H", -4.2, -0.5, 0.0)])
    monkeypatch.setattr(geometry, "build_3d_units", result_with(stretched, "C5H6S"))
    with pytest.raises(ValenceError, match="ligações rompidas") as err:
        geometry.build_3d("Cc1ccsc1", "UFF", 1, 200, 42, template=THIOPHENE, n_units=1, builder="units")
    assert "C5" in str(err.value) and "átomos estão todos presentes" in str(err.value)


@pytest.mark.parametrize("smiles", ["[*:1]c1ccc([*:2])s1", "*c1ccc(*)s1"])
def test_whole_builder_refuses_a_repeat_unit_with_connection_points(smiles):
    with pytest.raises(geometry.GeometryError, match="pontos de conexão"):
        geometry.build_3d(smiles, "UFF", 3, 200, 42, builder="whole")


@pytest.mark.parametrize("builder", ["units", "whole"])
def test_both_builders_record_the_valence_check_when_the_geometry_is_fine(builder):
    result = geometry.build_3d("c1ccsc1", "UFF", 5, 500, 42, template=THIOPHENE, n_units=1, builder=builder)
    assert result.valence == {"ok": True, "formula": "C4H4S", "n_atoms": 9, "n_electrons": 44, "even_electrons": True,
                              "undercoordinated": [], "unknown_elements": [], "markers": []}
    assert result.report()["valence"]["ok"] is True  # vai para o ff_report.json do pacote


def test_package_is_not_generated_when_the_geometry_has_free_valence(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.db import Database, PipelineRun
    from polycalc.pipeline.schema import default_config
    from polycalc.runners import InlineRunner

    from .conftest import login

    monkeypatch.setattr(geometry, "build_3d_units", broken_result)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    cfg = default_config()
    for sid in ("dft", "stda", "tddft", "desc"):
        cfg["stages"][sid]["enabled"] = False
    cfg["stages"]["oligomer"]["params"]["n_units"] = [1]
    cfg["stages"]["ff"]["params"]["builder"] = "units"  # montagem quebrada acima
    with TestClient(app) as c:
        login(c)
        project = c.post("/api/projects", json={"name": "Guarda"}).json()["uid"]
        out = c.post("/api/pipeline/batch", json={"project_uid": project, "mode": "package", "config": cfg,
                                                  "polymers": [{"name": "TH", "smiles": THIOPHENE}]}).json()
        uid = out["created"][0]["uid"]
        with app.state.db.session() as s:
            pipe = s.query(PipelineRun).filter_by(uid=uid).one()
            status, errors, zip_path, package_dir = pipe.status, list(pipe.errors or []), pipe.zip_path, pipe.package_dir
    assert status == "failed" and not zip_path
    assert any("valência livre" in e and "C2" in e and "C5" in e for e in errors), errors
    assert not (settings.home / "pipelines" / uid).exists(), "nenhum pacote pode ficar para ser executado"
    assert not package_dir or not Path(package_dir).exists()


# ---------------------------------------------------------------- tarefa 2: aviso na importação


def test_valence_warnings_for_a_file(tmp_path):
    good, bad = tmp_path / "bom.xyz", tmp_path / "xtbopt.xyz"
    good.write_text(METHYLTHIOPHENE)
    bad.write_text(WITHOUT_ALPHA_H)
    assert valence_warnings(good) == []
    warnings = valence_warnings(bad)
    assert len(warnings) == 1 and "xtbopt.xyz" in warnings[0] and "C2" in warnings[0] and "valência livre" in warnings[0]
    assert valence_warnings(tmp_path / "nao_existe.xyz") == []
    (tmp_path / "lixo.xyz").write_text("não é xyz")
    assert valence_warnings(tmp_path / "lixo.xyz") == []  # importação nunca quebra por causa da guarda


XTB_OUT = """\
          program call               : xtb input.xyz --gfn 2 --opt
    * Orbital Energies and Occupations

         #    Occupation            Energy/Eh            Energy/eV
      -------------------------------------------------------------
        46        2.0000           -0.3674932             -10.0000
        47        {homo_occ}           -0.3631705              -9.8824 (HOMO)
        48        {lumo_occ}           -0.3554146              {lumo_ev} (LUMO)
        49                         -0.3123690              -8.5000
      -------------------------------------------------------------
                  HL-Gap            0.0077559 Eh            0.2110 eV
             Fermi-level           -0.3592925 Eh           -9.7768 eV

           -------------------------------------------------
          | TOTAL ENERGY              -50.000000000000 Eh   |
          | HOMO-LUMO GAP               0.211047681025 eV   |
           -------------------------------------------------
 * finished run on 2026/01/01 at 00:00:00.000
"""


def xtb_run(tmp_path, xyz_block=None, homo_occ="1.9668", lumo_occ="0.0332", lumo_ev=" -9.6713"):
    from polycalc.parsers.xtb import parse_xtb_run

    out = tmp_path / "xtb.out"
    out.write_text(XTB_OUT.format(homo_occ=homo_occ, lumo_occ=lumo_occ, lumo_ev=lumo_ev))
    opt = None
    if xyz_block:
        opt = tmp_path / "xtbopt.xyz"
        opt.write_text(xyz_block)
    return parse_xtb_run(out, None, opt)


def test_importing_xtbopt_with_free_valence_warns_but_does_not_block(tmp_path):
    result = xtb_run(tmp_path, WITHOUT_ALPHA_H, homo_occ="2.0000", lumo_occ="0.0000", lumo_ev=" -7.0000")
    assert not result.errors
    assert any("valência livre" in w and "C2" in w and "C5" in w for w in result.warnings)
    assert result.metadata["valence"]["ok"] is False
    clean = xtb_run(tmp_path, METHYLTHIOPHENE, homo_occ="2.0000", lumo_occ="0.0000", lumo_ev=" -7.0000")
    assert not any("valência" in w for w in clean.warnings) and clean.metadata["valence"]["ok"] is True


ORCA_OUT = """\
                                 *****************
                                 * O   R   C   A *
                                 *****************
                         Program Version 6.1.1  - RELEASE -
----------------
ORBITAL ENERGIES
----------------

  NO   OCC          E(Eh)            E(eV)
   0   2.0000     -10.000000      -272.1100
   1   2.0000      -0.250000        -6.8028
   2   0.0000      -0.050000        -1.3606
   3   0.0000       0.100000         2.7211

FINAL SINGLE POINT ENERGY      -100.000000000000

                             ****ORCA TERMINATED NORMALLY****
"""


def test_importing_dft_xyz_with_free_valence_warns_but_does_not_block(tmp_path):
    from polycalc.pipeline.service import _parse_stage

    folder = tmp_path / "04_dft"
    folder.mkdir()
    (folder / "dft.out").write_text(ORCA_OUT)
    (folder / "dft.xyz").write_text(WITHOUT_ALPHA_H)
    parsed, roles, _ = _parse_stage("dft", folder)
    assert not parsed.errors and "geometry_xyz" in roles
    assert any("valência livre" in w and "dft.xyz" in w for w in parsed.warnings)
    (folder / "dft.xyz").write_text(METHYLTHIOPHENE)
    parsed, _, _ = _parse_stage("dft", folder)
    assert not any("valência" in w for w in parsed.warnings)


# ---------------------------------------------------------------- tarefa 3: sinal de birradical no xTB


def test_real_excerpt_with_1_9668_and_0_0332_is_flagged_as_possible_biradical(tmp_path):
    """Trecho no formato do xtb, valores sintéticos: camada aberta com gap de 0,211 eV (geometria sem os H das pontas)."""
    result = xtb_run(tmp_path)
    assert result.metadata["homo_occupation"] == 1.9668 and result.metadata["lumo_occupation"] == 0.0332
    assert result.metadata["biradical_suspect"] is True
    warning = next(w for w in result.warnings if "birradical" in w)
    assert "0,21" in warning and "valência livre" in warning


@pytest.mark.parametrize(("homo_occ", "lumo_occ", "lumo_ev", "suspect"), [
    ("2.0000", "0.0000", " -7.0000", False),  # camada fechada, gap de 2,88 eV
    ("1.8999", "0.0000", " -7.0000", True),   # HOMO abaixo de 1,9
    ("1.9000", "0.1001", " -7.0000", True),   # LUMO acima de 0,1
    ("2.0000", "0.0000", " -9.5825", True),   # gap de 0,2999 eV
    ("2.0000", "0.0000", " -9.5824", False),  # gap de 0,3000 eV: no limite, não avisa
    ("1.9000", "0.1000", " -7.0000", False),  # exatamente nos limites de ocupação
    ("2.0000", "      ", " -7.0000", False),  # o xtb deixa a ocupação do LUMO em branco na camada fechada
    ("2.0000", "      ", " -9.7000", True),   # ...e o gap sozinho basta para avisar
])
def test_biradical_thresholds(tmp_path, homo_occ, lumo_occ, lumo_ev, suspect):
    result = xtb_run(tmp_path, homo_occ=homo_occ, lumo_occ=lumo_occ, lumo_ev=lumo_ev)
    assert result.metadata["biradical_suspect"] is suspect
    assert any("birradical" in w for w in result.warnings) is suspect
