"""Pedido 0812: proveniência por cálculo na exportação e portão de identidade da estrutura.

- Proveniência: versão do PolyCalc que importou, programa e versão, nível de convergência e identidade
  (fórmula esperada × obtida) por cálculo, na aba "proveniencia" e num CSV irmão do dataset.
- Identidade: fórmula esperada = n × unidade + terminais, conferida contra a do arquivo de saída; a auditoria de
  uma pasta antiga só lê (nada é gravado, movido ou apagado ali).

Só dados sintéticos: estruturas fictícias (um tiofeno "certo" e um com 2 H a menos), coordenadas inventadas.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from polycalc import __version__
from polycalc.cli import main
from polycalc.pipeline import identity as ID
from polycalc.pipeline.inputs import STAGE_DIRS
from polycalc.services import provenance as PROV

from .test_estagio7 import client  # noqa: F401 - fixture


def _xyz(path: Path, symbols: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"{s} {i:.1f} 0.0 0.0" for i, s in enumerate(symbols))
    path.write_text(f"{len(symbols)}\ncoordenadas inventadas\n{body}\n")
    return path


def _thiophene(n: int, missing_h: int = 0) -> list[str]:
    """n × C4H2S + H2 (terminais), com ``missing_h`` hidrogênios a menos."""
    return ["C"] * (4 * n) + ["S"] * n + ["H"] * (2 * n + 2 - missing_h)


def _package(root: Path, *, manifest: bool = True) -> Path:
    """Pacote fictício: A_N2 certo (xtb e dftb), B_N2 com 2 H a menos no xtb."""
    _xyz(root / "A_N2" / STAGE_DIRS["xtb"] / "xtbopt.xyz", _thiophene(2))
    _xyz(root / "A_N2" / STAGE_DIRS["dftb"] / "geo_end.xyz", _thiophene(2))
    _xyz(root / "B_N2" / STAGE_DIRS["xtb"] / "xtbopt.xyz", _thiophene(2, missing_h=2))
    if manifest:
        (root / "manifest.json").write_text(json.dumps({"oligomers": [
            {"dir": "A_N2", "n_units": 2, "formula": "C8H6S2"},
            {"dir": "B_N2", "n_units": 2, "formula": "C8H6S2"},
        ]}))
    return root


def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()}


# --------------------------------------------------------------------------- fórmulas


def test_parse_formula_ignora_carga_e_recusa_o_que_nao_e_formula():
    assert ID.parse_formula("C8H6S2") == {"C": 8, "H": 6, "S": 2}
    assert ID.parse_formula("C4H4S+") == {"C": 4, "H": 4, "S": 1}
    for bad in ("", "abc", "C4H4S;rm", "4CH"):
        with pytest.raises(ID.IdentityError):
            ID.parse_formula(bad)


def test_formula_esperada_e_n_vezes_a_unidade_mais_os_terminais():
    assert ID.expected_formula(1, "C4H2S", "H2") == "C4H4S"
    assert ID.expected_formula(3, "C4H2S", "H2") == "C12H8S3"
    assert ID.expected_formula(2, "C4H2S", "") == "C8H4S2"
    for bad in (0, 1001, True, 2.0, "2"):
        with pytest.raises(ID.IdentityError):
            ID.expected_formula(bad, "C4H2S", "H2")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- auditoria de pasta antiga


def test_auditoria_com_manifesto_acha_os_2_h_a_menos_e_nao_muda_nada(tmp_path: Path):
    root = _package(tmp_path / "pacote")
    before = _snapshot(root)
    result = ID.audit_folder(root)
    rows = {(r["pasta"], r["etapa"]): r for r in result["rows"]}
    assert rows[("A_N2", "xtb")]["resultado"] == ID.OK
    assert rows[("A_N2", "dftb")]["resultado"] == ID.OK
    bad = rows[("B_N2", "xtb")]
    assert bad["resultado"] == ID.FAIL
    assert (bad["formula_esperada"], bad["formula_obtida"]) == ("C8H6S2", "C8H4S2")
    assert bad["arquivo"] == f"{STAGE_DIRS['xtb']}/xtbopt.xyz" and bad["n_units"] == 2
    assert (result["ok"], result["falha"], result["nao_conferida"]) == (2, 1, 0)
    assert _snapshot(root) == before   # só leu


def test_sem_manifesto_usa_unidade_terminais_e_o_n_do_nome_da_pasta(tmp_path: Path):
    root = _package(tmp_path / "pacote", manifest=False)
    plain = ID.audit_folder(root)
    assert {r["resultado"] for r in plain["rows"]} == {ID.UNCHECKED}
    assert all("--unidade" in r["motivo"] for r in plain["rows"])
    result = ID.audit_folder(root, unit="C4H2S", terminals="H2")
    assert (result["ok"], result["falha"]) == (2, 1)
    with pytest.raises(ID.IdentityError):
        ID.audit_folder(root, unit="não é fórmula")


def test_pasta_com_varios_pacotes_e_dft_pelo_eco_do_orca(tmp_path: Path):
    _package(tmp_path / "lote" / "p1")
    dft = tmp_path / "lote" / "p1" / "A_N2" / STAGE_DIRS["dft"]
    dft.mkdir(parents=True)
    atoms = "\n".join(f"|  {i + 3}> {s} 0.0 0.0 {i:.1f}" for i, s in enumerate(_thiophene(2)))
    (dft / "dft.out").write_text(f"|  1> ! B3LYP TightSCF\n|  2> * xyz 0 1\n{atoms}\n|  99> *\n")
    result = ID.audit_folder(tmp_path / "lote")
    row = next(r for r in result["rows"] if r["etapa"] == "dft")
    assert row["pasta"] == os.path.join("p1", "A_N2") and row["resultado"] == ID.OK
    assert row["arquivo"].endswith("dft.out")


def test_atalho_nao_e_lido_e_vira_nao_conferida(tmp_path: Path):
    root = _package(tmp_path / "pacote")
    outside = _xyz(tmp_path / "fora.xyz", _thiophene(2))
    target = root / "A_N2" / STAGE_DIRS["dftb"] / "geo_end.xyz"
    target.unlink()
    try:
        target.symlink_to(outside)
    except OSError:
        pytest.skip("sem permissão para criar atalho neste sistema")
    row = next(r for r in ID.audit_folder(root)["rows"] if r["pasta"] == "A_N2" and r["etapa"] == "dftb")
    assert row["resultado"] == ID.UNCHECKED and "atalho" in row["motivo"]


def test_pasta_de_etapa_que_e_atalho_para_fora_nao_e_lida(tmp_path: Path):
    root = _package(tmp_path / "pacote")
    outside = tmp_path / "fora_dftb"
    _xyz(outside / "geo_end.xyz", _thiophene(2))
    stage = root / "A_N2" / STAGE_DIRS["dftb"]
    for f in stage.iterdir():
        f.unlink()
    stage.rmdir()
    try:
        stage.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("sem permissão para criar atalho neste sistema")
    rows = ID.audit_folder(root)["rows"]
    assert not any(r["pasta"] == "A_N2" and r["etapa"] == "dftb" for r in rows)
    counts, used, why = ID.stage_elements("dftb", stage, root.resolve())  # mesmo chamada direto, não sai da pasta
    assert counts is None and used is None and "fora da pasta" in why


def test_etapa_dft_vale_o_eco_do_orca_antes_do_geom_xyz(tmp_path: Path):
    root = _package(tmp_path / "pacote")
    dft = root / "A_N2" / STAGE_DIRS["dft"]
    atoms = "\n".join(f"|  {i + 3}> {s} 0.0 0.0 {i:.1f}" for i, s in enumerate(_thiophene(2)))
    dft.mkdir(parents=True)
    (dft / "dft.out").write_text(f"|  1> ! B3LYP\n|  2> * xyz 0 1\n{atoms}\n|  99> *\n")
    _xyz(dft / "geom.xyz", _thiophene(2, missing_h=2))  # diverge do eco: o eco é o que o ORCA calculou
    row = next(r for r in ID.audit_folder(root)["rows"] if r["pasta"] == "A_N2" and r["etapa"] == "dft")
    assert row["resultado"] == ID.OK and row["arquivo"].endswith("dft.out")


def test_teto_de_moleculas_por_pacote(tmp_path: Path, monkeypatch):
    root = _package(tmp_path / "pacote")
    monkeypatch.setattr(ID, "MAX_MOLECULES", 1)
    assert {r["pasta"] for r in ID.audit_folder(root)["rows"]} == {"A_N2"}


def test_pasta_raiz_que_e_atalho_diz_que_e_atalho(tmp_path: Path):
    root = _package(tmp_path / "pacote")
    link = tmp_path / "atalho"
    try:
        link.symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("sem permissão para criar atalho neste sistema")
    with pytest.raises(ID.IdentityError, match="atalho"):
        ID.audit_folder(link)


def test_arquivo_grande_demais_nao_e_lido(tmp_path: Path, monkeypatch):
    root = _package(tmp_path / "pacote")
    monkeypatch.setattr(ID, "MAX_XYZ_BYTES", 10)
    assert {r["resultado"] for r in ID.audit_folder(root)["rows"]} == {ID.UNCHECKED}


def test_relatorio_nao_pode_ficar_dentro_da_pasta_auditada(tmp_path: Path):
    root = _package(tmp_path / "pacote")
    result = ID.audit_folder(root)
    with pytest.raises(ID.IdentityError):
        ID.write_report(result, root / "rel.csv")
    out = ID.write_report(result, tmp_path / "rel.csv")
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert tuple(rows[0]) == ID.REPORT_COLUMNS and len(rows) == 3
    victim = tmp_path / "outro.txt"
    victim.write_text("não mexer")
    link = tmp_path / "rel_atalho.csv"
    try:
        link.symlink_to(victim)
    except OSError:
        pytest.skip("sem permissão para criar atalho neste sistema")
    with pytest.raises(ID.IdentityError, match="atalho"):
        ID.write_report(result, link)
    assert victim.read_text() == "não mexer"


def test_cli_sai_com_1_quando_ha_falha_e_grava_o_relatorio_fora(tmp_path: Path, capsys):
    root = _package(tmp_path / "pacote")
    before = _snapshot(root)
    assert main(["auditar-identidade", str(root), "--saida", str(tmp_path / "rel.csv")]) == 1
    out = capsys.readouterr().out
    assert "esperada C8H6S2, obtida C8H4S2" in out and "Nada foi alterado" in out
    assert (tmp_path / "rel.csv").is_file() and _snapshot(root) == before
    assert main(["auditar-identidade", str(root), "--saida", str(root / "rel.csv")]) == 2
    assert main(["auditar-identidade", str(root), "--terminais", "H2"]) == 2
    (root / "B_N2" / STAGE_DIRS["xtb"] / "xtbopt.xyz").unlink()
    _xyz(root / "B_N2" / STAGE_DIRS["xtb"] / "xtbopt.xyz", _thiophene(2))
    assert main(["auditar-identidade", str(root)]) == 0


def test_cli_explica_pasta_vazia_terminais_ausentes_e_saida_que_e_pasta(tmp_path: Path, capsys):
    empty = tmp_path / "vazia"
    empty.mkdir()
    assert main(["auditar-identidade", str(empty)]) == 2
    assert "Nenhum resultado para conferir nesta pasta" in capsys.readouterr().err

    root = _package(tmp_path / "pacote", manifest=False)
    assert main(["auditar-identidade", str(root), "--unidade", "C4H2S"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("Atenção: sem --terminais") and "esperada C8H4S2" in out

    assert main(["auditar-identidade", str(root), "--unidade", "C4H2S", "--terminais", "H2",
                 "--saida", str(empty)]) == 2
    got = capsys.readouterr()
    assert "esperada C8H6S2, obtida C8H4S2" in got.out  # o resultado sai mesmo sem relatório
    assert f"Não consegui gravar o relatório em {empty}" in got.err and "Errno" not in got.err


# --------------------------------------------------------------------------- proveniência


def test_nivel_de_convergencia_pelos_parametros_ou_pelas_palavras_do_orca():
    assert PROV.convergence_level({"opt_level": "tight", "acc": 0.5, "outro": 1}) == "opt_level=tight; acc=0.5"
    meta = {"keywords": ["! B3LYP def2-SVP TightSCF VeryTightOpt DefGrid3", "! TightSCF"]}
    assert PROV.convergence_level({}, meta) == "TightSCF VeryTightOpt DefGrid3"
    assert PROV.convergence_level(None, {"keywords": ["! B3LYP"]}) == PROV.NOT_RECORDED
    assert PROV.convergence_level({}, {"keywords": ["! B3LYP ExtremeSCF"]}) == "ExtremeSCF"
    assert PROV.convergence_level({}, {"keywords": ["! NormalSCF Grid5 FinalGrid6"]}) == "NormalSCF Grid5 FinalGrid6"
    assert PROV.convergence_level({}, {"keywords": ["! B3LYP Grid OptTS SCF"]}) == PROV.NOT_RECORDED


def test_verificacao_nao_feita_e_nao_conferida_e_nao_falha():
    assert PROV.identity({"structure_check": {"checked": False, "match": False}})["identity"] == "não conferida"
    assert PROV.identity({"structure_check": {"checked": True, "match": False}})["identity"] == "falha"
    assert PROV.identity({})["identity"] == "não conferida"


def test_campos_de_proveniencia_de_um_calculo():
    run = SimpleNamespace(polycalc_version="9.9.9", software={"name": "xtb", "version": "6.6.1"},
                          parameters={"opt_level": "vtight"},
                          run_metadata={"structure_check": {"checked": True, "match": False, "expected": "C8H6S2",
                                                            "observed": "C8H4S2"}})
    prov = PROV.run_provenance(run)
    assert tuple(prov) == PROV.FIELDS
    assert prov == {"polycalc_version": "9.9.9", "program": "xtb", "program_version": "6.6.1",
                    "convergence": "opt_level=vtight", "formula_expected": "C8H6S2", "formula_observed": "C8H4S2",
                    "identity": "falha", "opt_closure": None, "opt_residuals": None,
                    "scf_start": None, "solvation": None}
    empty = PROV.run_provenance(SimpleNamespace(polycalc_version=None, software=None, parameters=None,
                                                run_metadata=None))
    assert empty["identity"] == "não conferida" and empty["convergence"] == PROV.NOT_RECORDED


def test_exportacao_leva_a_proveniencia_e_avisa_a_falha_de_identidade(tmp_path: Path):
    pytest.importorskip("rdkit")
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.parsers.common import ParseResult
    from polycalc.parsers.geometry import compare_formula, hill_formula
    from polycalc.services import calculations as C
    from polycalc.services import datasets as D
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        proj = S.create_project(s, {"name": "Proveniencia", "code": "PV1"})
        mon = S.create_monomer(s, proj, name="Ficticio", smiles="[*:1]c1ccc([*:2])s1", variant="full")
        for olig in S.generate_oligomers(s, mon.templates[0], [1, 2]):
            pr = ParseResult(module="xtb")
            pr.add("hl_gap_eV", 1.0 / olig.n_units, "eV")
            observed = ID.parse_formula(olig.formula)
            if olig.n_units == 2:
                observed["H"] -= 2   # estrutura com 2 H a menos
            C.store_parse_result(s, settings, olig, pr, file_roles={}, parameters={"opt_level": "tight"},
                                 software={"name": "xtb", "version": "6.6.1"}, source_dir=None, copy_files=False,
                                 job_uid=None, mode="imported", structure_check=compare_formula(olig.formula, observed))
        ds = D.export_dataset(s, settings, proj.uid, "t", {"mode": "oligomer", "modules": [{"module": "xtb"}]})
        files, report = dict(ds.files), dict(ds.report)

    rows = list(csv.DictReader(Path(files["proveniencia"]).read_text(encoding="utf-8-sig").splitlines()))
    assert len(rows) == 2 and set(PROV.FIELDS) <= set(rows[0])
    by_n = {r["n_units"]: r for r in rows}
    assert by_n["1"]["identity"] == "ok" and by_n["2"]["identity"] == "falha"
    assert by_n["2"]["formula_observed"] == hill_formula({"C": 8, "H": 4, "S": 2})
    assert all(r["polycalc_version"] == __version__ and r["program_version"] == "6.6.1"
               and r["convergence"] == "opt_level=tight" for r in rows)
    assert report["identity"] == {"ok": 1, "falha": 1, "não conferida": 0}
    assert any("fórmula diferente da esperada" in w for w in report["warnings"])
    sobre = {r["campo"]: r["valor"] for r in json.loads(Path(files["sobre"]).read_text(encoding="utf-8"))}
    assert sobre["identidade"].startswith("1 ok, 1 com fórmula diferente")
    assert Path(files["proveniencia"]).name in sobre["proveniencia_por_calculo"]


def test_estagio7_grava_a_proveniencia_de_cada_calculo_usado(client, settings, tmp_path, capsys):  # noqa: F811
    from polycalc.db import CalculationRun, ExcitedState, Oligomer

    from .test_api import new_project, seed

    uid = new_project(client)
    olig_uid = seed(client, uid, "PolSintetico", "truncated", {1: "C4H4S"})[1]
    with client.app.state.db.session() as s:
        run = CalculationRun(oligomer_id=s.query(Oligomer).filter_by(uid=olig_uid).one().id, module="stda",
                             mode="imported", status="completed", protocol_signature="stda teste",
                             polycalc_version="9.9.9", software={"name": "stda", "version": "1.6.3"},
                             parameters={"method": "stda"},
                             run_metadata={"structure_check": {"checked": True, "match": False, "expected": "C4H4S",
                                                               "observed": "C4H2S"}})
        s.add(run)
        s.flush()
        run_uid = run.uid
        s.add(ExcitedState(run_id=run.id, state=1, energy_eV=3.0, wavelength_nm=1239.84198 / 3.0,
                           oscillator_strength=0.5))
    out = tmp_path / "e7"
    assert main(["estagio7", uid, "--saida", str(out), "--home", str(settings.home)]) == 0
    assert "1 cálculo(s) com fórmula diferente da esperada" in capsys.readouterr().out
    rows = list(csv.DictReader((out / "estagio7_proveniencia.csv").open(encoding="utf-8")))
    assert len(rows) == 1
    row = rows[0]
    assert (row["run_uid"], row["polymer"], row["module"]) == (run_uid, "PolSintetico", "stda")
    assert (row["polycalc_version"], row["program"], row["program_version"]) == ("9.9.9", "stda", "1.6.3")
    assert (row["formula_expected"], row["formula_observed"], row["identity"]) == ("C4H4S", "C4H2S", "falha")
    assert row["convergence"] == PROV.NOT_RECORDED and row["polycalc_version_export"] == __version__
