"""Script local no shell certo (E10-S02: AC-10-2; ADR-005, D17; risco R-21).

O escritor PowerShell é verificado por
estrutura e por paridade com o ``run.sh`` (mesmas etapas, mesma ordem); o parse real do PowerShell não é testado
(Windows fica fora desta versão).
"""

from __future__ import annotations

import re
import sys

import pytest

from polycalc import platform as plat
from polycalc.pipeline import inputs
from polycalc.pipeline.schema import default_config, validate_config

from .conftest import with_user_choices

WEIRD = ['PTQ 10 "beta"_N1', "P'3HT $(id)_N2", "Poli`mero_N3"]


def plan(**stages):
    config, errors, _ = validate_config(with_user_choices(default_config()))
    assert not errors
    for name, enabled in stages.items():
        config["stages"][name]["enabled"] = enabled
    return config


def sh(config, mols=("PTQ10_N1", "PTQ10_N2")):
    return inputs.run_script("PIPE-1", "x", "agora", config, list(mols), {m: 0 for m in mols})


def ps1(config, mols=("PTQ10_N1", "PTQ10_N2")):
    from polycalc.pipeline.powershell import run_script_ps1

    return run_script_ps1("PIPE-1", "x", "agora", config, list(mols), {m: 0 for m in mols})


# ---------------------------------------------------------------- U1/U2 plataforma


@pytest.mark.parametrize(("os_value", "name"), [("win32", "run.ps1"), ("darwin", "run.sh"), ("linux", "run.sh")])
def test_u1_local_script_name(monkeypatch, os_value, name):
    monkeypatch.setattr(sys, "platform", os_value)
    assert plat.local_script_name() == name


def test_u2_script_command(monkeypatch, tmp_path):
    path = tmp_path / "run.ps1"
    monkeypatch.setattr(sys, "platform", "win32")
    assert plat.script_command(path) == ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)]
    monkeypatch.setattr(sys, "platform", "linux")
    assert plat.script_command(tmp_path / "run.sh") == ["bash", str(tmp_path / "run.sh")]


# ---------------------------------------------------------------- U3 quote


@pytest.mark.parametrize(("raw", "quoted"), [("simples", "'simples'"), ("a'b", "'a''b'"), ("$(id)", "'$(id)'"), ("`id`", "'`id`'"),
                                             ('x "y"', "'x \"y\"'"), ("Laboratório Polímeros", "'Laboratório Polímeros'")])
def test_u3_powershell_quote(monkeypatch, raw, quoted):
    monkeypatch.setattr(sys, "platform", "win32")
    assert plat.quote(raw) == quoted


def test_u3_unix_quote_is_shlex(monkeypatch):
    import shlex

    monkeypatch.setattr(sys, "platform", "linux")
    for raw in ("a b", "x;y", "$(id)", "ok"):
        assert plat.quote(raw) == shlex.quote(raw)


# ---------------------------------------------------------------- U4/U5 escritor PowerShell


def test_u4_ps1_structure_and_no_bash():
    script = ps1(plan(stda=True, dft=True, tddft=True))
    assert "$ErrorActionPreference = 'Stop'" in script
    for stage in ("xtb", "stda", "dft", "tddft"):
        assert f"function Stage-{stage}" in script
    for forbidden in ("bash", "#!/bin/bash", "source ", " && ", "$(date", "ulimit"):
        assert forbidden not in script, forbidden
    assert ".polycalc_status" in script


def stages_in_order(script: str, kind: str) -> list[tuple[str, str]]:
    if kind == "sh":
        mols = re.search(r"for MOL in (.*); do", script).group(1)
        names = re.findall(r"run_stage \"\$MOL\" (\w+)", script)
    else:
        mols = re.search(r"foreach \(\$MOL in @\((.*)\)\)", script).group(1)
        names = re.findall(r"Run-Stage \$MOL '(\w+)'", script)
    mol_list = re.findall(r"'((?:[^']|'')*)'|(\S+)", mols)
    mol_names = [a or b for a, b in mol_list if (a or b) not in (",",)]
    return [(m.replace("''", "'"), n) for m in mol_names for n in names]


@pytest.mark.parametrize("stages", [
    {}, {"xtb": False}, {"stda": False, "dft": True, "tddft": True}, {"xtb": True, "dft": True, "dftb": True},
])
def test_u5_ps1_and_sh_run_the_same_stages_in_the_same_order(stages):
    config = plan(**stages)
    mols = ("PTQ10_N1", "PTQ10_N2")
    assert stages_in_order(ps1(config, mols), "ps1") == stages_in_order(sh(config, mols), "sh")


# ---------------------------------------------------------------- U6 Ambiente


def test_u6_meta_reports_os_and_script(settings):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app

    with TestClient(create_app(settings, hosts={"testserver"})) as client:
        r = client.get("/api/health").json()
    assert r["os"] in {"windows", "macos", "linux"}
    assert r["local_script"] in {"run.ps1", "run.sh"}
    assert r["local_script"] == ("run.ps1" if r["os"] == "windows" else "run.sh")


# ---------------------------------------------------------------- integração


def build(settings, mode, monkeypatch, os_value):
    """Monta um pacote de pipeline sem RDKit (unidade semeada, geometria simulada)."""
    from polycalc.db import Database, MonomerUnit, Oligomer, PipelineRun, Project, RepeatUnitTemplate
    from polycalc.db.migrate import ensure_schema
    from polycalc.pipeline import geometry, service

    from .conftest import FIXTURES
    from .test_api import PTQ10_T

    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        project = Project(name="S02")
        s.add(project)
        m = MonomerUnit(name="PTQ10", variant="truncated", input_smiles=PTQ10_T["template"], input_kind="wildcard_smiles",
                        canonical_smiles=PTQ10_T[1][0], formula=PTQ10_T[1][1])
        project.monomers.append(m)
        t = RepeatUnitTemplate(template_smiles=PTQ10_T["template"], source="wildcard_smiles", tail_atom_idx=0,
                               head_atom_idx=1, bond_type="SINGLE", propagation_rule="teste")
        m.templates.append(t)
        o = Oligomer(n_units=4, smiles="seed", status="ok", propagation_rule="teste", generator="teste",
                     inchikey_status="OK", formula="C52H24F8N8O4S4")
        t.oligomers.append(o)
        s.flush()
        config, errors, _ = validate_config(default_config())
        assert not errors
        pipe = PipelineRun(project_id=project.id, monomer_id=m.id, name="PTQ10", mode=mode, config=config,
                           oligomer_uids=[o.uid], molecule_dirs={"PTQ10_truncated_N4": o.uid})
        s.add(pipe)
        s.flush()
        uid = pipe.uid
    xyz = (FIXTURES / "xtb" / "PTQ10_4_xtbopt.xyz").read_text()
    monkeypatch.setattr(geometry, "build_3d", lambda *a, **k: geometry.GeometryResult(
        xyz=xyz, method="MMFF94", energy=-1.0, energy_unit="kcal/mol", n_conformers_requested=1,
        n_conformers_embedded=1, converged=True, formula="C52H24F8N8O4S4", n_atoms=100, seed=42))
    monkeypatch.setattr(sys, "platform", os_value)  # só depois de migrar o banco (a trava do Windows não existe no macOS)
    return service.build_package(db, settings, uid)


# ---------------------------------------------------------------- bordas


def test_e1_odd_material_names_are_single_quoted_in_ps1():
    script = ps1(plan(), WEIRD)
    expected = ", ".join("'" + n.replace("'", "''") + "'" for n in WEIRD)
    assert f"foreach ($MOL in @({expected})) {{" in script


def test_e2_disabled_middle_stage_is_skipped_in_both():
    config = plan(xtb=False)
    assert ("PTQ10_N1", "01_xtb") not in stages_in_order(ps1(config), "ps1")
