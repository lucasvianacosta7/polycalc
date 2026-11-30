"""Fluxo da API: projetos, importação de saídas, proveniência e datasets.

Estes testes não dependem do RDKit: os oligômeros são inseridos diretamente no
banco com os SMILES/InChIKeys de referência. O fluxo com RDKit (criação de
unidade por seleção de átomos) está no final, marcado com ``rdkit``.
"""

from __future__ import annotations

import shutil

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.db import MonomerUnit, Oligomer, Project, RepeatUnitTemplate
from polycalc.runners import InlineRunner

from .conftest import FIXTURES, HAS_RDKIT, login

# PTQ10 truncado (metóxi): fórmulas do oligômero terminado em H (regra do notebook)
PTQ10_T = {
    "template": "[*:1]c1ccc(-c2c(F)c(F)c([*:2])c3nc(OC)cnc23)s1",
    1: ("COc1cnc2c(-c3cccs3)c(F)c(F)cc2n1", "C13H8F2N2OS"),
    4: (None, "C52H26F8N8O4S4"),
}


@pytest.fixture()
def client(settings):
    from polycalc.db import Database

    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)  # E11-S01: a API exige sessão
        yield c


def seed(client, project_uid: str, name: str, variant: str, n_formulas: dict[int, str]) -> dict[int, str]:
    """Insere unidade + template + oligômeros sem passar pelo RDKit."""
    db = client.app.state.db
    out = {}
    with db.session() as s:
        project = s.query(Project).filter_by(uid=project_uid).one()
        monomer = MonomerUnit(name=name, variant=variant, input_smiles=PTQ10_T["template"], input_kind="wildcard_smiles",
                              canonical_smiles=PTQ10_T[1][0], formula=PTQ10_T[1][1])
        project.monomers.append(monomer)
        template = RepeatUnitTemplate(template_smiles=PTQ10_T["template"], source="wildcard_smiles", tail_atom_idx=0,
                                      head_atom_idx=1, bond_type="SINGLE", propagation_rule="teste")
        monomer.templates.append(template)
        for n, formula in n_formulas.items():
            o = Oligomer(n_units=n, smiles=f"seed-{name}-{n}", status="ok", propagation_rule="teste", generator="teste",
                         inchikey=f"SEED{name[:6].upper():<6}{n:04d}-UHFFFAOYSA-N".replace(" ", "X"),
                         inchikey_status="OK", formula=formula)
            template.oligomers.append(o)
            s.flush()
            out[n] = o.uid
    return out


def make_results_tree(root):
    xtb_dir = root / "xtb" / "PTQ10_4" / "GFN-XTB2"
    xtb_dir.mkdir(parents=True)
    shutil.copy(FIXTURES / "xtb" / "PTQ10_4.out", xtb_dir / "PTQ10_4.out")
    shutil.copy(FIXTURES / "xtb" / "PTQ10_4_props.out", xtb_dir / "PTQ10_4_props.out")
    shutil.copy(FIXTURES / "xtb" / "PTQ10_4_xtbopt.xyz", xtb_dir / "xtbopt.xyz")
    stda_dir = root / "std2" / "xtbopt_PTQ10_1"
    stda_dir.mkdir(parents=True)
    shutil.copy(FIXTURES / "stda" / "xtbopt_PTQ10_1_spectrum.dat", stda_dir)
    td_dir = root / "td" / "dftopt_PTQ10_1"
    td_dir.mkdir(parents=True)
    shutil.copy(FIXTURES / "tddft" / "dftopt_PTQ10_1_tddft.out", td_dir)
    return root


def new_project(client, name="Teste"):
    r = client.post("/api/projects", json={"name": name, "purpose": "regressão"})
    assert r.status_code == 201
    return r.json()["uid"]


def test_health_and_module_catalog(client):
    health = client.get("/api/health").json()
    assert health["app"] == "PolyCalc"
    modules = {m["id"]: m for m in client.get("/api/modules").json()}
    assert modules["rdkit"]["mode"] == "compute"
    assert modules["xtb"]["mode"] == "import"
    assert modules["md"]["mode"] == "compute"  # dinâmica via xtb entrou na v1 (2026-11-11)


def test_project_crud(client):
    uid = new_project(client)
    assert client.get(f"/api/projects/{uid}").json()["name"] == "Teste"
    client.patch(f"/api/projects/{uid}", json={"name": "Renomeado"})
    assert client.get(f"/api/projects/{uid}").json()["name"] == "Renomeado"
    assert client.delete(f"/api/projects/{uid}").status_code == 204
    assert client.get(f"/api/projects/{uid}").status_code == 404


@pytest.mark.skipif(HAS_RDKIT, reason="só se aplica sem RDKit")
def test_chemistry_endpoints_report_missing_rdkit(client):
    r = client.post("/api/structures/preview", json={"smiles": "c1ccsc1"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "RDKIT_UNAVAILABLE"


@pytest.mark.rdkit
def test_full_flow_with_atom_selection(client):
    project = new_project(client)
    preview = client.post("/api/structures/preview", json={"smiles": "Cc1ccsc1"}).json()
    assert preview["valid"] and 0 in preview["selectable_atoms"]
    # tiofeno 3-metil: conecta nas posições 2 e 5 (índices 2 e 5 no SMILES informado)
    preview = client.post("/api/structures/preview", json={"smiles": "Cc1ccsc1", "tail_idx": 5, "head_idx": 3}).json()
    assert preview["repeat_unit"]["template_smiles"].count("*") == 2
    created = client.post(f"/api/projects/{project}/monomers", json={
        "name": "P3MT", "smiles": "Cc1ccsc1", "tail_idx": 5, "head_idx": 3, "n_units": [1, 2, 3]}).json()
    assert [o["n_units"] for o in created["oligomers"]] == [1, 2, 3]
    assert all(o["inchikey_status"] == "OK" for o in created["oligomers"])
    job = client.post(f"/api/projects/{project}/descriptors",
                      json={"oligomer_uids": [o["uid"] for o in created["oligomers"]], "modules": ["rdkit"]}).json()
    assert client.get(f"/api/jobs/{job['job_uid']}").json()["status"] == "completed"
    preview = client.post(f"/api/projects/{project}/datasets/preview",
                          json={"mode": "oligomer", "modules": [{"module": "rdkit"}]}).json()
    assert preview["n_rows"] == 3 and "rdk_MolWt" in preview["columns"]


# ---------------------------------------------------------------- E00-S04 (NFR-SEG-5, NFR-CONF-3)


