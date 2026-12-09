"""Troca de geometria depois da reotimização deslocada, com três guardas (pedido 2026-12-08 2015, item 1).

Quando o --ohess acha modo imaginário, o run.sh reotimiza a partir da geometria distorcida. A geometria nova só
substitui a anterior se (1) as ligações forem as mesmas, (2) nenhuma torção entre anéis mudar de quadrante (syn ↔ anti)
e (3) a energia final não passar a anterior por mais que a tolerância (parâmetro da etapa, padrão neutro 0). Se uma
falhar, fica a geometria anterior, a etapa para e o diagnóstico diz qual falhou e oferece a liberação à mão com motivo.
O que roda na geometria anterior sai marcado como provisório no cálculo, no manifesto e na exportação.

Moléculas, energias e motivos são fictícios; nenhum programa de química roda.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from polycalc.pipeline import diagnose as D
from polycalc.pipeline import gates, inputs, service
from polycalc.pipeline.schema import default_config
from polycalc.pipeline.swap_guard import ENERGY_TOL_MAX_KCAL, SWAP_GUARD_PY, swap_energy_tol

from .conftest import requires_bash
from .test_liberar_geometria import REASON, _release_file, _rerun
from .test_portao_freq import _package, _param, biphenyl_like, toluene_like

Geometry = tuple[list[str], list[tuple[float, float, float]]]


def _xyz(geom: Geometry) -> str:
    syms, xyz = geom
    return f"{len(syms)}\nficticia\n" + "\n".join(f"{s} {x:.6f} {y:.6f} {z:.6f}" for s, (x, y, z) in zip(syms, xyz)) + "\n"


def _energy(value: float | None) -> str:
    return "" if value is None else f"          | TOTAL ENERGY  {value:.10f} Eh   |\n"


def twisted_biphenyl(deg: float) -> Geometry:
    """O segundo anel (átomos 6–11 e os H dele, 17–21) girado ``deg`` graus em torno do eixo da ligação 0–9 (o eixo x)."""
    syms, xyz = biphenyl_like()
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    out = [(x, y * c - z * s, y * s + z * c) if i in range(6, 12) or i >= 17 else (x, y, z)
           for i, (x, y, z) in enumerate(xyz)]
    return syms, out


def methyl_pulled_off() -> Geometry:
    """Tolueno com a metila (átomo 6 e os H dela) afastada 1,5 Å: a ligação 1–7 rompe; o resto fica igual."""
    syms, xyz = toluene_like()
    return syms, [(x + 1.5, y, z) if i in (6, 7, 8, 9) else (x, y, z) for i, (x, y, z) in enumerate(xyz)]


def _guard(tmp_path: Path, old: Geometry, new: Geometry, e_old: float | None = -10.0, e_new: float | None = -10.0,
           tol: float = 0.0, new_text: str | None = None) -> tuple[int, dict]:
    (tmp_path / "old.xyz").write_text(_xyz(old))
    (tmp_path / "new.xyz").write_text(new_text if new_text is not None else _xyz(new))
    (tmp_path / "old.out").write_text("ficticio\n" + _energy(e_old))
    (tmp_path / "new.out").write_text("ficticio\n" + _energy(e_new))
    args = [str(tmp_path / f) for f in ("old.xyz", "old.out", "new.xyz", "new.out")]
    out = subprocess.run([sys.executable, "-", *args, f"{tol:g}"], input=SWAP_GUARD_PY, capture_output=True,
                         text=True, timeout=60)
    assert not out.stderr, out.stderr
    return out.returncode, dict(line.split("=", 1) for line in out.stdout.splitlines())


# --------------------------------------------------------------------------- as três guardas, uma de cada vez


def test_same_geometry_and_energy_is_accepted(tmp_path):
    code, rec = _guard(tmp_path, biphenyl_like(), biphenyl_like())
    assert code == 0 and rec["verdict"] == "accept" and "failed" not in rec
    assert (rec["connectivity"], rec["dihedrals"], rec["energy"]) == ("ok", "ok", "ok")
    assert rec["dihedrals_checked"] == "1", "a única ligação entre anéis do bifenila"
    assert float(rec["delta_kcal"]) == 0.0


def test_broken_bond_alone_rejects(tmp_path):
    code, rec = _guard(tmp_path, toluene_like(), methyl_pulled_off(), e_new=-10.5)
    assert code == 1 and rec["verdict"] == "reject"
    assert (rec["connectivity"], rec["dihedrals"], rec["energy"]) == ("fail", "ok", "ok")
    assert rec["connectivity_detail"] == "rompida 1-7", "índices a partir de 1, como nos programas"
    assert rec["failed"] == "conectividade (ligação rompida 1-7)"


def test_formed_bond_is_named(tmp_path):
    syms, xyz = toluene_like()
    syms = syms + ["H", "H"]  # dois H soltos, longe da molécula: só se aproximam, nada se rompe
    apart, close = xyz + [(20.0, 0.0, 0.0), (25.0, 0.0, 0.0)], xyz + [(20.0, 0.0, 0.0), (20.7, 0.0, 0.0)]
    code, rec = _guard(tmp_path, (syms, apart), (syms, close))
    assert code == 1 and (rec["connectivity"], rec["dihedrals"], rec["energy"]) == ("fail", "ok", "ok")
    assert rec["connectivity_detail"] == "formada 16-17", "só a ligação nova; nenhuma rompida"
    assert rec["failed"] == "conectividade (ligação formada 16-17)"


@pytest.mark.parametrize("deg", [180.0, 120.0, -100.0])
def test_ring_torsion_changing_quadrant_alone_rejects(tmp_path, deg):
    code, rec = _guard(tmp_path, biphenyl_like(), twisted_biphenyl(deg))
    assert code == 1 and (rec["connectivity"], rec["dihedrals"], rec["energy"]) == ("ok", "fail", "ok")
    assert rec["dihedrals_detail"].startswith("1-10: syn -> anti"), "a ligação entre os anéis, com os dois lados"
    assert rec["failed"].startswith("diedro entre anéis trocou de lado")


@pytest.mark.parametrize("before, after", [(0.0, 40.0), (40.0, -40.0), (170.0, -170.0), (95.0, 179.0)])
def test_ring_torsion_in_the_same_quadrant_passes(tmp_path, before, after):
    """Torcer sem atravessar 90° não é troca de quadrante; passar de 170° a −170° também não (os dois são anti)."""
    code, rec = _guard(tmp_path, twisted_biphenyl(before), twisted_biphenyl(after))
    assert code == 0 and rec["dihedrals"] == "ok", rec


def test_higher_energy_alone_rejects_and_the_tolerance_decides(tmp_path):
    code, rec = _guard(tmp_path, toluene_like(), toluene_like(), e_old=-10.0, e_new=-9.99)
    assert code == 1 and (rec["connectivity"], rec["dihedrals"], rec["energy"]) == ("ok", "ok", "fail")
    assert float(rec["delta_kcal"]) == pytest.approx(0.01 * 627.509474, abs=1e-4)
    assert rec["failed"] == "energia: a nova é 6.2751 kcal/mol mais alta, com tolerância 0 kcal/mol"
    assert _guard(tmp_path, toluene_like(), toluene_like(), e_old=-10.0, e_new=-9.99, tol=6.3)[0] == 0
    assert _guard(tmp_path, toluene_like(), toluene_like(), e_old=-10.0, e_new=-9.99, tol=6.2)[0] == 1, \
        "logo acima da tolerância já reprova"
    assert _guard(tmp_path, toluene_like(), toluene_like(), e_old=-10.0, e_new=-10.0000001)[0] == 0, "mais baixa passa"
    assert _guard(tmp_path, toluene_like(), toluene_like(), e_old=-10.0, e_new=-9.9999999)[0] == 1, \
        "com tolerância 0, qualquer subida reprova"


def test_the_last_total_energy_counts(tmp_path):
    (tmp_path / "x").mkdir()
    code, rec = _guard(tmp_path / "x", toluene_like(), toluene_like(), e_old=-10.0, e_new=-11.0)
    assert code == 0
    (tmp_path / "x" / "new.out").write_text(_energy(-11.0) + _energy(-9.0))
    args = [str(tmp_path / "x" / f) for f in ("old.xyz", "old.out", "new.xyz", "new.out")]
    out = subprocess.run([sys.executable, "-", *args, "0"], input=SWAP_GUARD_PY, capture_output=True, text=True)
    assert out.returncode == 1 and "new_energy_Eh=-9.0" in out.stdout


@pytest.mark.parametrize("case", ["no_energy", "other_order", "unknown_element", "truncated"])
def test_what_cannot_be_checked_rejects(tmp_path, case):
    syms, xyz = toluene_like()
    new, new_text, e_new = (syms, xyz), None, -10.0
    if case == "no_energy":
        e_new = None
    elif case == "other_order":
        new = (syms[1:] + syms[:1], xyz[1:] + xyz[:1])
    elif case == "unknown_element":
        new = (["Xx"] + syms[1:], xyz)
    else:
        new_text = _xyz((syms, xyz)).splitlines()[0] + "\nficticia\nC 0 0 0\n"
    code, rec = _guard(tmp_path, (syms, xyz), new, e_new=e_new, new_text=new_text)
    assert code == 1 and rec["verdict"] == "reject"
    assert rec["energy" if case == "no_energy" else "connectivity"] == "unavailable", rec
    assert ("não achei a TOTAL ENERGY" if case == "no_energy" else "não deu para conferir") in rec["failed"]


def test_energy_tolerance_reaches_run_sh_clamped():
    prm = {**default_config()["stages"]["xtb"]["params"], "hessian_max_n": 4}
    assert swap_energy_tol(prm) == 0.0, "padrão neutro: a nova não pode subir nada"
    for value, expected in ((0.5, 0.5), (-3, 0.0), ("abc", 0.0), (float("nan"), 0.0), (1e9, ENERGY_TOL_MAX_KCAL)):
        assert swap_energy_tol({"swap_energy_tol_kcal": value}) == expected
    body = inputs.xtb_stage_script({**prm, "swap_energy_tol_kcal": 0.25})
    assert "geometria_anterior/xtb.out xtbopt.xyz xtb.out 0.25 0 > .polycalc_swap" in body
    fine = inputs.xtb_stage_script({**prm, "swap_energy_tol_kcal": 0.0003})
    assert "xtb.out 0.0003 0 > .polycalc_swap" in fine, "quarta casa decimal chega inteira ao run.sh"
    assert "POLYCALC_SWAP" not in inputs.xtb_stage_script({**prm, "hessian_max_n": 0}), "sem --ohess, sem troca"


def test_tolerance_is_an_advanced_parameter_with_a_neutral_default():
    param = _param("xtb", "swap_energy_tol_kcal")
    assert param["default"] == 0.0 and param["advanced"] and param["min"] == 0
    assert param["step"] == 0.0001, "a tela aceita tolerâncias na escala da precisão do otimizador"


# --------------------------------------------------------------------------- run.sh de verdade, xtb de mentira

CASES = {
    "conectividade": (toluene_like, methyl_pulled_off, "-10.5"),
    "diedros": (biphenyl_like, lambda: twisted_biphenyl(180.0), "-10.0"),
    "energia": (toluene_like, None, "-9.99"),
}
FAILED_KEY = {"conectividade": "connectivity", "diedros": "dihedrals", "energia": "energy"}
SAYS = {"conectividade": "conectividade (ligação rompida 1-7)", "diedros": "diedro entre anéis trocou de lado",
        "energia": "energia: a nova é 6.2751 kcal/mol mais alta"}


def _swap_package(tmp_path: Path, case: str, tol=None):
    molecule, reopt, e_new = CASES[case]
    env = {"FAKE_E_NEW": e_new}
    if reopt is not None:
        (tmp_path / "reopt.xyz").write_text(_xyz(reopt()))
        env["FAKE_REOPT"] = str(tmp_path / "reopt.xyz")
    return _package(tmp_path, [-45.0], [-3.0], tol=tol, maxn=None, molecule=molecule, env=env)


@requires_bash
@pytest.mark.parametrize("tol", [None, 50], ids=["portao-reprova", "portao-passa"])
@pytest.mark.parametrize("case", list(CASES))
def test_each_guard_alone_keeps_the_old_geometry_and_asks_for_a_decision(tmp_path, case, tol):
    root, stdout = _swap_package(tmp_path, case, tol=tol)
    stage = root / "A_N1" / "01_xtb"
    old = (stage / "geometria_anterior" / "xtbopt.xyz").read_text()
    assert (stage / "xtbopt.xyz").read_text() == old, "a troca não aconteceu"
    if case != "energia":
        assert (stage / "troca_recusada" / "xtbopt.xyz").read_text() != old, "a nova fica para conferir"
    assert (stage / "troca_recusada" / "xtb.err").exists(), "o stderr da reotimização recusada fica com ela"
    assert (stage / ".polycalc_hessian").read_text().strip() == "imaginary"
    assert (stage / ".polycalc_status").read_text().strip() == "failed", stdout
    assert (root / "A_N1" / "02_next" / ".polycalc_status").read_text().strip() == "skipped"
    swap = gates.read_geometry_swap(stage)
    assert swap is not None and swap["verdict"] == "reject"
    assert {k: swap[k] for k in FAILED_KEY.values()} == {k: "fail" if k == FAILED_KEY[case] else "ok"
                                                           for k in FAILED_KEY.values()}, "só a guarda do caso reprova"
    log = (stage / "polycalc_swap.log").read_text()
    assert log.startswith("POLYCALC_SWAP_REJECT: troca de geometria recusada: ") and SAYS[case] in log
    gate = gates.read_freq_gate(stage)
    assert gate["source"] == "hess/g98.out" and gate["verdict"] == ("reject" if tol is None else "pass")
    found = D.diagnose(root, default_config())
    assert [(d.rule, d.stage, d.auto) for d in found] == [("swap_reject", "xtb", False)], "a troca, não o portão"
    assert SAYS[case] in found[0].evidence, "o diagnóstico diz qual conferência falhou"
    assert found[0].fix.startswith("A linha acima diz qual conferência falhou"), "a evidência fica acima do texto"
    assert service._rejected_gate(stage) is not None, "a liberação à mão vale para a troca recusada"
    checked = gates.gate_xtb(stage, {}, {})
    assert any(f.startswith("troca de geometria recusada (") and SAYS[case] in f for f in checked["failures"])
    assert checked["checks"]["geometry_swap"]["verdict"] == "reject"


@requires_bash
def test_accepted_swap_replaces_the_geometry_and_leaves_no_copy(tmp_path):
    root, stdout = _package(tmp_path, [-45.0], [-3.0], tol=None, maxn=None, env={"FAKE_E_NEW": "-10.1"})
    stage = root / "A_N1" / "01_xtb"
    assert (stage / ".polycalc_hessian").read_text().strip() == "reoptimized"
    assert gates.read_geometry_swap(stage)["verdict"] == "accept"
    assert not (stage / "geometria_anterior").exists() and not (stage / "troca_recusada").exists()
    assert (stage / ".polycalc_status").read_text().strip() == "completed", stdout
    assert service.provisional_geometry(root, "A_N1", "xtb", default_config()) is None
    gate = gates.gate_xtb(stage, {}, {})
    assert gate["passed"] and not any("troca" in w.lower() for w in gate["warnings"]), gate


@requires_bash
def test_python_missing_on_the_cluster_rejects_the_swap(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    py = bin_dir / "python3"
    py.write_text("#!/bin/sh\nexit 127\n")
    py.chmod(py.stat().st_mode | stat.S_IEXEC)
    root, _ = _package(tmp_path, [-45.0], [-3.0], tol=50, maxn=None,
                       env={"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
    stage = root / "A_N1" / "01_xtb"
    assert gates.rejected_swap(stage) == "não deu para conferir (python3 não rodou)"
    assert (stage / ".polycalc_status").read_text().strip() == "failed"


@requires_bash
@pytest.mark.parametrize("tol, values", [(None, "-45.0000"), (50, "")], ids=["portao-reprova", "portao-passa"])
def test_release_keeps_the_old_geometry_and_marks_it_provisional(tmp_path, tol, values):
    root, _ = _swap_package(tmp_path, "energia", tol=tol)
    stage = root / "A_N1" / "01_xtb"
    old = (stage / "xtbopt.xyz").read_text()
    _release_file(stage, values)
    out = _rerun(root, tmp_path)
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out.stdout
    assert not (tmp_path / "fake" / "calls").exists(), "reaproveita a geometria anterior: o xtb não roda"
    assert (root / "A_N1" / "02_next" / "semeada.xyz").read_text() == old, "segue a geometria anterior"
    gate = gates.gate_xtb(stage, {}, {})
    assert gate["passed"], gate["failures"]
    assert gate["checks"]["freq_release"]["reason"] == REASON, "o motivo segue para a exportação"
    assert any("Os resultados na geometria anterior são provisórios" in w for w in gate["warnings"])
    assert sum(REASON in w for w in gate["warnings"]) == 1, "o motivo aparece uma vez"
    cfg = default_config()
    mark = service.provisional_geometry(root, "A_N1", "xtb", cfg)
    assert mark and mark.startswith("geometria anterior a uma troca recusada na etapa “Otimização xTB” (energia: a nova é")


# --------------------------------------------------------------------------- a marca de provisório


def _swap_file(folder: Path, verdict: str = "reject") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".polycalc_swap").write_text(
        f"connectivity=ok\ndihedrals=ok\nenergy=fail\nverdict={verdict}\nfailed=energia: fictícia\n")


def test_stages_downstream_of_the_old_geometry_are_provisional(tmp_path):
    cfg = default_config()
    deps = inputs.stage_dependencies(cfg)
    on_xtb = sorted(sid for sid, src in deps.items() if src == inputs.STAGE_DIRS["xtb"])
    assert on_xtb, "o padrão tem etapas que partem da geometria do xTB"
    _swap_file(tmp_path / "A_N1" / "01_xtb")
    for sid in on_xtb:
        assert "troca recusada na etapa “Otimização xTB” (energia: fictícia)" in service.provisional_geometry(tmp_path, "A_N1", sid, cfg)
    assert service.provisional_geometry(tmp_path, "A_N1", "scan", cfg) is None, "o scan parte do campo de força"
    assert service.provisional_geometry(tmp_path, "A_N1", "ff", cfg) is None
    _swap_file(tmp_path / "A_N1" / "01_xtb", verdict="accept")
    assert all(service.provisional_geometry(tmp_path, "A_N1", sid, cfg) is None for sid in on_xtb)


def test_old_config_without_geometry_sources_checks_only_the_stage(tmp_path):
    _swap_file(tmp_path / "A_N1" / "01_xtb")
    assert service.provisional_geometry(tmp_path, "A_N1", "xtb", {"stages": {}})
    assert service.provisional_geometry(tmp_path, "A_N1", "dft", {"stages": {}}) is None


def test_manifest_marks_the_xtb_and_what_used_its_geometry(tmp_path):
    cfg = default_config()
    cfg["stages"]["dft"]["enabled"] = True
    stage = tmp_path / "A_N1" / "01_xtb"
    _swap_file(stage)
    _release_file(stage, "")
    (stage / "gate_C.json").write_text(json.dumps(gates.gate_xtb(stage, {}, {})))
    (tmp_path / "A_N1" / inputs.STAGE_DIRS["dft"]).mkdir()
    (tmp_path / "A_N1" / "00_ff").mkdir()
    rows = list(csv.DictReader(service.write_calc_manifest(tmp_path, cfg, {"A_N1": "x"}).open(encoding="utf-8")))
    mark = {r["etapa"]: r["geometria_provisoria"] for r in rows}
    assert mark["xtb"].startswith("geometria anterior a uma troca recusada na etapa “Otimização xTB”")
    assert mark["dft"] == mark["xtb"] and mark["ff"] == ""
    assert next(r for r in rows if r["etapa"] == "xtb")["liberacao_manual_motivo"] == REASON


def test_import_and_export_carry_the_provisional_mark(tmp_path):
    """Pipeline sintético no modo pacote: o xTB ficou na geometria anterior, liberada à mão; a exportação leva a marca."""
    pytest.importorskip("rdkit")
    from sqlalchemy import select

    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.runners import InlineRunner
    from polycalc.services import datasets
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        project_uid = S.create_project(s, {"name": "TrocaFicticia", "code": "TF1"}).uid
    off = {"enabled": False}
    cfg = {"stages": {"oligomer": {"enabled": True, "params": {"n_units": [1]}},
                      "ff": {"enabled": True, "params": {"builder": "units", "method": "UFF", "dihedral": "syn",
                                                         "seed": 7}},
                      "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0, "hessian_max_n": 4}},
                      "stda": {"enabled": True, "params": {"geometry": "xtb"}}, "dft": off, "tddft": off, "dftb": off, "md": off, "scan": off, "desc": off}}
    pipe = service.start_pipeline(db, settings, InlineRunner(db), {
        "project_uid": project_uid, "name": "Troca", "smiles": "[*:1]c1ccc([*:2])s1", "mode": "package", "config": cfg})
    pkg = Path(pipe["package_dir"])
    mol_dir = next(iter(pipe["molecule_dirs"]))
    stage = pkg / mol_dir / "01_xtb"
    stage.mkdir(parents=True, exist_ok=True)
    geom = (pkg / mol_dir / "00_ff" / "geom.xyz").read_text(encoding="utf-8")
    for name in ("input.xyz", "xtbopt.xyz"):
        (stage / name).write_text(geom, encoding="utf-8")
    (stage / "xtb.out").write_text(
        "      * xtb version 6.6.1\n   GEOMETRY OPTIMIZATION CONVERGED AFTER 5 ITERATIONS\n" + _energy(-10.0)
        + "         | HOMO-LUMO GAP               3.000000 eV   |\n   delta SCC IP (eV):      7.0000\n"
        "   delta SCC EA (eV):      3.0000\n total:\n * wall-time:     0 d,  0 h,  0 min,  1.234 sec\n",
        encoding="utf-8")
    (stage / ".polycalc_hessian").write_text("imaginary\n")
    (stage / ".polycalc_attempts").write_text("1\n")  # pacote da rodada de produção: o portão C roda na importação
    (stage / ".polycalc_freq_gate").write_text("source=hess/g98.out\ntol_cm=50\nmax_count=0\ncount=0\nimaginary_cm=\n"
                                               "verdict=pass\n")
    _swap_file(stage)
    _release_file(stage, "")
    (stage / ".polycalc_status").write_text("completed\n")
    stda = pkg / mol_dir / inputs.STAGE_DIRS["stda"]  # rodou na geometria anterior (sem espectro: só a marca importa)
    stda.mkdir(parents=True, exist_ok=True)
    (stda / ".polycalc_status").write_text("completed\n")
    imported = service.import_results(db, settings, pipe["uid"], pkg, announce=False)
    assert len(imported["imported"]) == 2
    with db.session() as s:
        runs = {r.module: r for r in s.scalars(select(CalculationRun).where(CalculationRun.uid.in_(imported["imported"])))}
        downstream = runs["stda"]
        assert downstream.run_metadata["geometry_provisional"].startswith("geometria anterior a uma troca recusada")
        assert any(w.startswith("Resultado provisório: geometria anterior a uma troca recusada na etapa “Otimização xTB”")
                   and w.endswith("Não use como definitivo sem refazer numa geometria nova.")
                   for w in downstream.warnings or [])
        run = runs["xtb"]
        assert not any(w.startswith("Resultado provisório") for w in run.warnings or []), "na própria etapa, o portão avisa"
        assert run.run_metadata["geometry_provisional"].startswith("geometria anterior a uma troca recusada na etapa “Otimização xTB”")
        assert any("Os resultados na geometria anterior são provisórios" in w for w in run.warnings or [])
        built = datasets.build_dataset(s, project_uid, {"mode": "oligomer", "modules": [{"module": "xtb"}]})
    prov = built["provenance"]
    assert prov["geometry_provisional"].iloc[0].startswith("geometria anterior a uma troca recusada na etapa “Otimização xTB”")
    assert prov["geometry_release_reason"].iloc[0] == REASON
    (stage / "polycalc_swap.log").write_text("POLYCALC_SWAP_REJECT: troca de geometria recusada: energia: fictícia.\n")
    (stage / ".polycalc_status").write_text("failed\n")
    item = next(d for d in service.diagnosis(db, settings, pipe["uid"])["diagnoses"] if d["rule"] == "swap_reject")
    assert item["releasable"] and item["fix"].endswith(service.SWAP_RELEASE_HINT), "aponta o formulário da troca"


def test_remote_fetch_brings_the_swap_record_and_its_log():
    from polycalc.pipeline import environment as env

    assert ".polycalc_*" in env.FETCH_PATTERNS["summary"] and "xtbopt.xyz" in env.FETCH_PATTERNS["summary"]
    assert "*.log" in env.DIAGNOSIS_PATTERNS, "o polycalc_swap.log chega ao diagnóstico remoto"


def test_guard_script_keeps_to_old_python_grammar():
    """O script roda no python3 do computador de cálculo, que pode ser antigo. O ``ast`` só confere a gramática de 3.7
    para cima; as buscas pegam o que mais costuma quebrar no 3.6 (f-string e ``math.dist``)."""
    import ast

    ast.parse(SWAP_GUARD_PY, feature_version=(3, 7))
    assert "math.dist(" not in SWAP_GUARD_PY and not re.search(r"\bf[\"']", SWAP_GUARD_PY), "sem f-string"


def test_guard_writes_utf8_whatever_the_locale(tmp_path):
    """Python 3.6 com LANG=C escreve ASCII no stdout: o motivo com acento não pode se perder."""
    _guard(tmp_path, toluene_like(), methyl_pulled_off())  # grava os quatro arquivos
    args = [str(tmp_path / f) for f in ("old.xyz", "old.out", "new.xyz", "new.out")]
    out = subprocess.run([sys.executable, "-", *args, "0"], input=SWAP_GUARD_PY.encode("utf-8"), capture_output=True,
                         timeout=60, env={**os.environ, "PYTHONIOENCODING": "ascii", "LC_ALL": "C", "LANG": "C"})
    assert not out.stderr, out.stderr
    assert "failed=conectividade (ligação rompida 1-7)" in out.stdout.decode("utf-8").splitlines()


def test_cluster_python_runs_isolated():
    """``python3 -I``: um re.py ou math.py na pasta da etapa não entra no lugar da biblioteca padrão."""
    prm = {**default_config()["stages"]["xtb"]["params"], "method": "gfn2", "hessian_max_n": 4, "quad_centered": True}
    script = inputs.xtb_stage_script(prm)
    assert script.count("python3 -I - ") == 2 and "python3 - " not in script


def test_wall_time_does_not_count_the_copy_of_the_old_geometry(tmp_path):
    wall = " total:\n * wall-time:     0 d,  0 h,  0 min, 10.000 sec\n"
    stage = tmp_path / "01_xtb"
    (stage / "geometria_anterior").mkdir(parents=True)
    (stage / "troca_recusada").mkdir()
    (stage / "xtb.out").write_text(wall)
    (stage / "geometria_anterior" / "xtb.out").write_text(wall)
    (stage / "troca_recusada" / "xtb.out").write_text(wall)
    assert gates.gate_xtb(stage, {}, {})["checks"]["walltime_s"] == 20.0, "a reotimização recusada conta; a cópia não"


@requires_bash
def test_resubmission_without_the_hessian_forgets_the_old_rejected_swap(tmp_path):
    """Recusa e, depois, reenvio sem hessiana (N acima do limite): o registro antigo não reprova a geometria nova."""
    root, _ = _swap_package(tmp_path, "energia")
    stage = root / "A_N1" / "01_xtb"
    assert gates.rejected_swap(stage)
    prm = {**default_config()["stages"]["xtb"]["params"], "hessian_max_n": 1, "vipea": False, "quad_centered": False,
           "max_restarts": 1}
    run_sh = (root / "run.sh").read_text()
    start, end = run_sh.index("stage_xtb() {\n"), run_sh.index("\n}\nstage_next() {") + 3
    (root / "run.sh").write_text(run_sh[:start] + "stage_xtb() {\n" + inputs._indent_stage(inputs.xtb_stage_script(prm))
                                 + "\n}\n" + run_sh[end:])
    for item in ("01_xtb", "02_next"):
        (root / "A_N1" / item / ".polycalc_status").unlink()
    out = subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=True,
                         env={**os.environ, "XTB": str(tmp_path / "fake" / "xtb"), "FAKE_DIR": str(tmp_path / "fake")})
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out.stdout
    assert not any((stage / name).exists() for name in (".polycalc_swap", "geometria_anterior", "troca_recusada"))
    assert gates.rejected_swap(stage) is None and service.provisional_geometry(root, "A_N1", "xtb", default_config()) is None
    assert not any("troca" in f for f in gates.gate_xtb(stage, {}, {})["failures"])


def test_gxtb_also_forgets_an_old_swap_record():
    prm = {**default_config()["stages"]["xtb"]["params"], "method": "gxtb"}
    assert "rm -rf geometria_anterior troca_recusada; rm -f .polycalc_swap" in inputs.xtb_stage_script(prm)
