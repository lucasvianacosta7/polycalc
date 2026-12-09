"""Pacote com os dois padrões conformacionais (diedro ``anti+syn``): uma pasta e uma linha de manifesto por padrão.

Só moléculas genéricas (tiofeno e tertiofeno gerados pelo RDKit) e saídas de xTB escritas aqui com números redondos;
nenhum programa de química roda e nenhum valor vem de cálculo.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from polycalc.chem import torsions as T
from polycalc.config import load_settings
from polycalc.db import CalculationRun, Database
from polycalc.db.migrate import ensure_schema
from polycalc.pipeline import geometry as GEOM
from polycalc.pipeline import patterns as CP
from polycalc.pipeline import service as P
from polycalc.pipeline.schema import STAGES, validate_config
from polycalc.runners import InlineRunner
from polycalc.services import analysis as A
from polycalc.services import calculations as C
from polycalc.services import structures as S

pytest.importorskip("rdkit")
from rdkit import Chem  # noqa: E402
from rdkit.Chem import AllChem  # noqa: E402

THIOPHENE = "[*:1]c1ccc([*:2])s1"
TERTIOFENO = "c1ccc(s1)-c1ccc(s1)-c1cccs1"


def _config(n_units: list[int], dihedral: str = CP.BOTH, builder: str = "units", ff: bool = True) -> dict:
    return {"stages": {
        "oligomer": {"enabled": True, "params": {"n_units": n_units}},
        "ff": {"enabled": ff, "params": {"builder": builder, "method": "UFF", "dihedral": dihedral, "seed": 42}},
        "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0}},
        **{sid: {"enabled": False} for sid in ("stda", "dft", "tddft", "dftb", "md", "scan", "desc")},
    }}


# --------------------------------------------------------------------------- pastas e padrões


def test_cada_n_a_partir_de_2_vira_uma_pasta_por_padrao():
    dirs = CP.molecule_dirs("Tio", [(1, "o1"), (2, "o2"), (3, "o3")], CP.PATTERNS)
    assert dirs == {"Tio_N1": "o1", "Tio_N2_anti": "o2", "Tio_N2_syn": "o2", "Tio_N3_anti": "o3", "Tio_N3_syn": "o3"}
    assert CP.molecule_dirs("Tio", [(1, "o1"), (2, "o2")], ()) == {"Tio_N1": "o1", "Tio_N2": "o2"}


def test_padrao_da_pasta_so_num_pacote_com_os_dois():
    both, single = _config([1, 2]), _config([1, 2], dihedral="syn")
    full = validate_config(both)[0]
    assert CP.requested(full) == ("anti", "syn")
    assert [CP.dir_pattern(d, full) for d in ("Tio_N1", "Tio_N2_anti", "Tio_N2_syn")] == [None, "anti", "syn"]
    assert [CP.pattern_label(d, full) for d in ("Tio_N1", "Tio_N2_syn")] == [None, "syn"]
    one = validate_config(single)[0]
    assert CP.requested(one) == () and CP.dir_pattern("X_N2_syn", one) is None
    assert CP.pattern_label("Tio_N2", one) == "syn"   # um padrão só: o diedro pedido, para a linha dizer qual foi
    assert CP.pattern_label("Tio_N2", validate_config(_config([1, 2], dihedral="tabela"))[0]) == "tabela"
    assert CP.pattern_label("Tio_N2", validate_config(_config([1, 2], dihedral="none"))[0]) is None   # nada pedido
    whole = validate_config(_config([1, 2], builder="whole"))[0]
    assert CP.requested(whole) == () and CP.pattern_label("Tio_N2", whole) is None
    off = validate_config(_config([1, 2], ff=False))[0]
    assert CP.requested(off) == ()


def test_padrao_sem_geometria_em_nenhum_n_e_listado():
    full = validate_config(_config([1, 2, 3]))[0]
    dirs = ["Tio_N1", "Tio_N2_anti", "Tio_N2_syn", "Tio_N3_anti", "Tio_N3_syn"]
    assert CP.without_tasks(dirs, full) == []
    assert CP.without_tasks(["Tio_N1", "Tio_N3_anti", "Tio_N2_syn"], full) == []
    assert CP.without_tasks(["Tio_N1", "Tio_N2_anti", "Tio_N3_anti"], full) == ["syn"]
    assert CP.without_tasks(["Tio_N1"], full) == ["anti", "syn"]
    assert CP.without_tasks([], full) == ["anti", "syn"]


def test_opcao_aparece_na_tela_e_recusa_so_n_1():
    ff = next(s for s in STAGES if s["id"] == "ff")
    option = next(o for o in next(p for p in ff["params"] if p["key"] == "dihedral")["options"] if o["value"] == CP.BOTH)
    assert "uma pasta por padrão" in option["note"] and "N = 1" in option["note"] and "pasta só" in option["note"]
    _, errors, _ = validate_config(_config([1]))
    assert any("precisam de algum N a partir de 2" in e and "Inclua um N a partir de 2 ou escolha anti ou syn" in e
               for e in errors)
    assert not validate_config(_config([1, 2]))[1]
    assert not validate_config(_config([1], dihedral="anti"))[1]   # um padrão só com N = 1 segue como antes


# --------------------------------------------------------------------------- diedros com sinal


def _tertiofeno(phi1: float, phi2: float) -> bytes:
    mol = Chem.AddHs(Chem.MolFromSmiles(TERTIOFENO))
    assert AllChem.EmbedMolecule(mol, randomSeed=11) == 0
    conf = mol.GetConformer()
    rows = [f"{a.GetSymbol()} {conf.GetAtomPosition(i).x:.6f} {conf.GetAtomPosition(i).y:.6f} "
            f"{conf.GetAtomPosition(i).z:.6f}" for i, a in enumerate(mol.GetAtoms())]
    geo = T.read_xyz(("\n".join([str(mol.GetNumAtoms()), "sintetica", *rows]) + "\n").encode())
    first, second = [tuple(t["atomos"]) for t in T.inter_ring_torsions(geo) if t["parte"] == "esqueleto"]
    coords, _ = T.rotate_dihedrals(geo, [T.Request(first, phi1), T.Request(second, phi2)])
    return T.write_xyz(geo.symbols, coords, "sintetica").encode()


def test_torcao_de_anel_lateral_fica_fora():
    """Um fenil pendurado no anel do meio: a torção dele é entre anéis, mas não é do esqueleto, e não entra."""
    mol = Chem.AddHs(Chem.MolFromSmiles("c1ccc(s1)-c1cc(-c2ccccc2)c(s1)-c1cccs1"))
    assert AllChem.EmbedMolecule(mol, randomSeed=7) == 0
    conf = mol.GetConformer()
    rows = [f"{a.GetSymbol()} {conf.GetAtomPosition(i).x:.6f} {conf.GetAtomPosition(i).y:.6f} "
            f"{conf.GetAtomPosition(i).z:.6f}" for i, a in enumerate(mol.GetAtoms())]
    xyz = ("\n".join([str(mol.GetNumAtoms()), "sintetica", *rows]) + "\n").encode()
    every = T.inter_ring_torsions(T.read_xyz(xyz), include_lateral=True)
    lateral = [T.label(t["atomos"], 1) for t in every if t["parte"] == "lateral"]
    skeleton = [T.label(t["atomos"], 1) for t in every if t["parte"] == "esqueleto"]
    assert len(lateral) == 1 and len(skeleton) == 2
    text = CP.signed_torsions(xyz)
    assert text is not None and [p.split(":")[0] for p in text.split(";")] == skeleton
    ref = CP.reference(xyz)
    assert ref is not None and len(ref.torsions) == 2 and CP.signed_torsions(ref) == text   # lida uma vez, igual


def test_todas_as_torcoes_entre_aneis_saem_com_sinal_e_atomos_na_base_1():
    start = _tertiofeno(150.0, -30.0)
    text = CP.signed_torsions(start)
    assert text is not None
    parts = text.split(";")
    assert len(parts) == 2
    assert [p.split(":")[1] for p in parts] == ["+150.00", "-30.00"]
    geo = T.read_xyz(start)
    atoms = [t["atomos"] for t in T.inter_ring_torsions(geo) if t["parte"] == "esqueleto"]
    assert [p.split(":")[0] for p in parts] == [T.label(a, 1) for a in atoms]
    # depois da otimização: as mesmas quatro posições, medidas na geometria nova (a troca de sinal aparece)
    final = CP.signed_torsions(start, _tertiofeno(-150.0, -30.0))
    assert final is not None and [p.split(":")[1] for p in final.split(";")] == ["-150.00", "-30.00"]
    assert [p.split(":")[0] for p in final.split(";")] == [p.split(":")[0] for p in parts]


def test_torcoes_vazias_quando_a_geometria_nao_serve():
    start = _tertiofeno(150.0, 150.0)
    assert CP.signed_torsions(b"nao e xyz") is None
    assert CP.signed_torsions(start, b"3\nagua\nO 0 0 0\nH 0 0 1\nH 0 1 0\n") is None   # outra molécula
    assert CP.signed_torsions(b"3\nagua\nO 0 0 0\nH 0 0 0.96\nH 0 0.93 -0.24\n") is None   # sem anel


def test_assinatura_e_rotulo_separam_os_padroes():
    base = C.protocol_signature("xtb", {}, {"xtb_version": "6", "program_call": "xtb --gfn 2"}, {})
    anti = C.protocol_signature("xtb", {}, {"xtb_version": "6", "program_call": "xtb --gfn 2"},
                                {"conformer_pattern": "anti"})
    assert anti == f"{base} | padrão: anti"
    assert A.short_label("xtb", anti, None) == "xTB GFN2 · anti"
    assert A.short_label("xtb", base, None) == "xTB GFN2"


# --------------------------------------------------------------------------- pacote de ponta a ponta


def _xtb_out(energy: float, gap: float) -> str:
    return ("      * xtb version 6.6.1\n   GEOMETRY OPTIMIZATION CONVERGED AFTER 12 ITERATIONS\n"
            f"         | TOTAL ENERGY              {energy:16.8f} Eh   |\n"
            f"         | HOMO-LUMO GAP             {gap:16.6f} eV   |\n"
            " * wall-time:     0 d,  0 h,  0 min,  1.000 sec\n")


@pytest.fixture()
def lab(tmp_path: Path):
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        project_uid = S.create_project(s, {"name": "EstudoSintetico", "code": "MP1"}).uid
    return db, settings, project_uid


def _start(lab, n_units: list[int], name: str = "TioPadroes") -> dict:
    db, settings, project_uid = lab
    return P.start_pipeline(db, settings, InlineRunner(db), {
        "project_uid": project_uid, "name": name, "smiles": THIOPHENE, "mode": "package", "config": _config(n_units)})


def test_pacote_com_os_dois_padroes_tem_pasta_calculo_e_linha_por_padrao(lab):
    db, settings, _ = lab
    pipe = _start(lab, [1, 2, 3])
    with db.session() as s:
        stored = P.get_pipeline(s, pipe["uid"])
        assert stored.status == "ready", stored.errors
        dirs = dict(stored.molecule_dirs)
    assert sorted(dirs) == ["TioPadroes_N1", "TioPadroes_N2_anti", "TioPadroes_N2_syn", "TioPadroes_N3_anti",
                            "TioPadroes_N3_syn"]
    pkg = Path(stored.package_dir)
    manifest = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["conformer_patterns"] == ["anti", "syn"]
    assert {o["dir"]: o["conformer_pattern"] for o in manifest["oligomers"]} == {
        "TioPadroes_N1": None, "TioPadroes_N2_anti": "anti", "TioPadroes_N2_syn": "syn", "TioPadroes_N3_anti": "anti",
        "TioPadroes_N3_syn": "syn"}
    for d in dirs:   # cada padrão parte do seu quadrante
        report = json.loads((pkg / d / "00_ff" / "ff_report.json").read_text(encoding="utf-8"))
        assert all(row["target"] == CP.dir_pattern(d, manifest["config"]) for row in report["dihedrals"])
    assert "TioPadroes_N2_syn" in (pkg / "run.sh").read_text(encoding="utf-8")

    with db.session() as s:   # a pré-otimização de anti e a de syn ficam lado a lado (nenhuma substitui a outra)
        ff_runs = list(s.scalars(select(CalculationRun).where(CalculationRun.module == "ff")))
        assert len(ff_runs) == 5 and not any(r.superseded for r in ff_runs)
        assert sorted(str(r.parameters.get("conformer_pattern")) for r in ff_runs) == [
            "None", "anti", "anti", "syn", "syn"]
        assert all(r.parameters["dihedral"] == r.parameters["conformer_pattern"]
                   for r in ff_runs if r.parameters.get("conformer_pattern"))

    for d in dirs:   # saídas de xTB escritas aqui: a otimização devolve a geometria de partida
        xtb = pkg / d / "01_xtb"
        start = (pkg / d / "00_ff" / "geom.xyz").read_text(encoding="utf-8")
        (xtb / "xtbopt.xyz").write_text(start, encoding="utf-8")
        (xtb / "xtb.out").write_text(_xtb_out(-10.0, 4.0), encoding="utf-8")
        (xtb / ".polycalc_status").write_text("completed\n", encoding="utf-8")
    imported = P.import_results(db, settings, pipe["uid"], pkg, announce=False)
    assert len(imported["imported"]) == 5
    with db.session() as s:
        xtb_runs = list(s.scalars(select(CalculationRun).where(CalculationRun.module == "xtb")))
        assert len(xtb_runs) == 5 and not any(r.superseded for r in xtb_runs)
        assert sum(r.protocol_signature.endswith("| padrão: syn") for r in xtb_runs) == 2

    with open(pkg / "manifesto_calculos.csv", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    xtb_rows = {r["inchikey"] + "|" + r["padrao_conformacional"]: r for r in rows if r["etapa"] == "xtb"}
    assert len([r for r in rows if r["etapa"] == "xtb"]) == 5 and len(xtb_rows) == 5
    by_pattern = {r["padrao_conformacional"] for r in rows}
    assert by_pattern == {"", "anti", "syn"}
    for r in rows:
        if r["n"] == "1":
            assert r["diedros_partida"] == ""   # uma unidade: nenhuma torção entre anéis
            assert r["base_indices_diedros"] == ""
            continue
        parts = r["diedros_partida"].split(";")
        assert len(parts) == int(r["n"]) - 1 and r["base_indices_diedros"] == "1"
        assert all(p.split(":")[1][0] in "+-" or p.split(":")[1] == "0.00" for p in parts)   # 0 sem sinal
        quadrants = {"anti" if abs(float(p.split(":")[1])) > 90 else "syn" for p in parts}
        assert quadrants == {r["padrao_conformacional"]}
        assert r["diedros_finais"] == r["diedros_partida"]   # a saída sintética não mexeu na geometria


def test_padrao_sem_nenhuma_geometria_trava_o_pacote(lab, monkeypatch):
    db, settings, _ = lab
    real = GEOM.build_3d

    def no_syn(*args, **kwargs):
        if kwargs.get("dihedral") == "syn":
            raise GEOM.GeometryError("geometria sintética recusada")
        return real(*args, **kwargs)

    monkeypatch.setattr(GEOM, "build_3d", no_syn)
    pipe = _start(lab, [1, 2, 3], name="TioSemSyn")
    with db.session() as s:
        stored = P.get_pipeline(s, pipe["uid"])
        assert stored.status == "failed"
        text = " ".join(stored.errors or [])
    assert "O padrão syn ficou sem nenhuma geometria de partida" in text and "Nada foi gravado" in text
    assert "TioSemSyn_N2_syn: geometria sintética recusada" in text
    assert text.rstrip().endswith("Troque a semente aleatória da pré-otimização ou escolha só o outro padrão.")
    assert not (settings.home / "pipelines" / pipe["uid"]).exists()


def test_um_padrao_com_falha_em_um_n_so_segue_com_aviso(lab, monkeypatch):
    db, _, _ = lab
    real = GEOM.build_3d

    def no_syn_n3(*args, **kwargs):
        if kwargs.get("dihedral") == "syn" and kwargs.get("n_units") == 3:
            raise GEOM.GeometryError("geometria sintética recusada")
        return real(*args, **kwargs)

    monkeypatch.setattr(GEOM, "build_3d", no_syn_n3)
    pipe = _start(lab, [2, 3], name="TioUmN")
    with db.session() as s:
        stored = P.get_pipeline(s, pipe["uid"])
        assert stored.status == "ready", stored.errors
        assert any(w.startswith("TioUmN_N3_syn: pré-otimização falhou") for w in stored.warnings)


def test_pacote_de_um_padrao_continua_com_os_nomes_de_antes(lab):
    db, _, project_uid = lab
    _, settings, _ = lab
    pipe = P.start_pipeline(db, settings, InlineRunner(db), {
        "project_uid": project_uid, "name": "TioSyn", "smiles": THIOPHENE, "mode": "package",
        "config": _config([1, 2], dihedral="syn")})
    with db.session() as s:
        stored = P.get_pipeline(s, pipe["uid"])
        assert sorted(stored.molecule_dirs) == ["TioSyn_N1", "TioSyn_N2"]
        runs = list(s.scalars(select(CalculationRun).where(CalculationRun.module == "ff")))
        assert not any("padrão" in (r.protocol_signature or "") for r in runs)
        assert not any("conformer_pattern" in (r.parameters or {}) for r in runs)


# --------------------------------------------------------------------------- otimização, alerta da série e andamento


def _write_xtb(pkg: Path, dirs, change=None) -> None:
    """Saídas de xTB escritas aqui; ``change(pasta, xyz)`` devolve a geometria "otimizada" (sem ele, a de partida)."""
    for d in dirs:
        xtb = pkg / d / "01_xtb"
        start = (pkg / d / "00_ff" / "geom.xyz").read_text(encoding="utf-8")
        (xtb / "xtbopt.xyz").write_text(change(d, start) if change else start, encoding="utf-8")
        (xtb / "xtb.out").write_text(_xtb_out(-10.0, 4.0), encoding="utf-8")
        (xtb / ".polycalc_status").write_text("completed\n", encoding="utf-8")


def test_diedros_finais_medem_a_torcao_que_a_otimizacao_girou(lab):
    """Censor r1, item 2: a geometria otimizada gira a torção; o manifesto mede a nova, com sinal, nas mesmas posições."""
    db, settings, _ = lab
    pipe = _start(lab, [1, 2], name="TioGiro")
    with db.session() as s:
        stored = P.get_pipeline(s, pipe["uid"])
        dirs = dict(stored.molecule_dirs)
    pkg = Path(stored.package_dir)

    def rotate(d: str, start: str) -> str:
        if d != "TioGiro_N2_anti":
            return start
        geo = T.read_xyz(start.encode())
        (atoms,) = [tuple(t["atomos"]) for t in T.inter_ring_torsions(geo) if t["parte"] == "esqueleto"]
        coords, _ = T.rotate_dihedrals(geo, [T.Request(atoms, -100.0)])
        return T.write_xyz(geo.symbols, coords, "girada")

    _write_xtb(pkg, dirs, rotate)
    P.import_results(db, settings, pipe["uid"], pkg, announce=False)
    with open(pkg / "manifesto_calculos.csv", encoding="utf-8") as fh:
        rows = {(r["etapa"], r["n"], r["padrao_conformacional"]): r for r in csv.DictReader(fh)}
    turned = rows[("xtb", "2", "anti")]
    (start,) = turned["diedros_partida"].split(";")
    assert abs(float(start.split(":")[1])) > 90                                  # partida anti
    assert turned["diedros_finais"] == f"{start.split(':')[0]}:-100.00"         # mesmos átomos, ângulo novo com sinal
    assert rows[("ff", "2", "anti")]["diedros_finais"] == turned["diedros_partida"]
    kept = rows[("xtb", "2", "syn")]
    assert kept["diedros_finais"] == kept["diedros_partida"]


def test_alerta_de_ligacao_da_serie_fica_no_padrao_que_desviou(lab, monkeypatch):
    """Censor r1, item 3: só a série syn tem ligação intra-anel discrepante; N = 1 entra nas duas comparações."""
    from polycalc.chem import geometry_check as GC
    from polycalc.services import set_labels

    db, settings, _ = lab
    pipe = _start(lab, [1, 2, 3], name="TioLig")
    with db.session() as s:
        stored = P.get_pipeline(s, pipe["uid"])
        dirs = dict(stored.molecule_dirs)
    pkg = Path(stored.package_dir)
    smiles = {o["dir"]: o["smiles"] for o in json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))["oligomers"]}

    def stretch(d: str, start: str) -> str:
        if d != "TioLig_N3_syn":
            return start
        geo = T.read_xyz(start.encode())
        bond = next(b for b in GC.check_optimized_geometry(start, smiles[d])["ring_bonds"] if b["elements"] == ["C", "C"])
        u, v = bond["atoms"]
        coords = geo.coords.copy()
        step = coords[v] - coords[u]
        coords[v] += 0.09 * step / float((step ** 2).sum() ** 0.5)
        return T.write_xyz(geo.symbols, coords, "esticada")

    series: list[list[str]] = []
    real = GC.compare_series_ring_bonds

    def spy(items, **kwargs):
        series.append(sorted(it["label"] for it in items))
        return real(items, **kwargs)

    monkeypatch.setattr(GC, "compare_series_ring_bonds", spy)
    _write_xtb(pkg, dirs, stretch)
    imported = P.import_results(db, settings, pipe["uid"], pkg, announce=False)
    assert sorted(series) == [["TioLig_N1", "TioLig_N2_anti", "TioLig_N3_anti"],
                              ["TioLig_N1", "TioLig_N2_syn", "TioLig_N3_syn"]]
    alerts = imported["neighbor_bond_deltas"]
    assert alerts and all(a["conformer_pattern"] == "syn" and a["suspect_label"] == "TioLig_N3_syn" for a in alerts)
    with db.session() as s:
        pipe_row = P.get_pipeline(s, pipe["uid"])
        assert any(w.startswith("xtb (syn): ") for w in pipe_row.warnings)
        assert not any(w.startswith("xtb (anti): ") for w in pipe_row.warnings)
        runs = list(s.scalars(select(CalculationRun).where(CalculationRun.module == "xtb")))
        marked = [r for r in runs if set_labels.KEY in (r.run_metadata or {})]
        assert [r.parameters.get("conformer_pattern") for r in marked] == ["syn"]
        assert marked[0].oligomer.n_units == 3
        assert [e["rotulo"] for e in marked[0].run_metadata[set_labels.KEY]] == [
            f"{P.SERIES_BOND_LABEL}, etapa xtb (syn)"]


def test_andamento_diz_n_e_padrao_de_cada_pasta(lab):
    """Censor r1, item 1: a etapa rodando sai com o N e o padrão da pasta, em ordem de N e depois de padrão."""
    from polycalc.db import Project

    db, _, project_uid = lab
    pipe = _start(lab, [1, 2, 3], name="TioAnda")
    with db.session() as s:
        stored = P.get_pipeline(s, pipe["uid"])
        stored.status = "running"
        stored.stage_status = {"TioAnda_N1": {"xtb": "completed"}, "TioAnda_N3_syn": {"xtb": "running"},
                               "TioAnda_N2_syn": {"xtb": "running"}, "TioAnda_N2_anti": {"xtb": "running"},
                               "TioAnda_N3_anti": {"xtb": "pending"}}
    with db.session() as s:
        project = s.scalars(select(Project).where(Project.uid == project_uid)).one()
        status = A.project_status(s, project)["TioAnda"]
    assert status["state"] == "running"
    assert status["running"] == [{"stage": "xtb", "n_units": 2, "pattern": "anti"},
                                 {"stage": "xtb", "n_units": 2, "pattern": "syn"},
                                 {"stage": "xtb", "n_units": 3, "pattern": "syn"}]
    assert A._n_of("TioAnda_N1") == (1, None) and A._n_of("sem_numero") == (None, None)
