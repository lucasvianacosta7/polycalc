"""Sprint leigo R1, item 6: o Novo cálculo guarda o resultado num estudo com o nome da molécula (dados sintéticos)."""

from __future__ import annotations

import pytest

from polycalc.config import load_settings
from polycalc.db import Database, Project, User
from polycalc.db.migrate import ensure_schema
from polycalc.pipeline import service as P
from polycalc.runners import InlineRunner
from polycalc.services import structures as S

pytestmark = pytest.mark.rdkit

THIOPHENE = "[*:1]c1ccc([*:2])s1"
CFG = {"stages": {
    "oligomer": {"enabled": True, "params": {"n_units": [1]}},
    "ff": {"enabled": True, "params": {"builder": "units", "method": "UFF", "dihedral": "anti", "seed": 1}},
    "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0}},
    **{sid: {"enabled": False} for sid in ("stda", "dft", "tddft", "dftb", "md", "scan", "desc")},
}}


def test_new_calculation_goes_to_a_study_named_after_the_molecule(tmp_path):
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        user = User(name="Pesquisador Teste", name_key="pesquisador teste", password_hash="x")
        s.add(user)
        s.flush()
        owner = user.uid
    runner = InlineRunner(db)
    payload = {"name": "Tiofeno", "smiles": THIOPHENE, "mode": "package", "config": CFG, "project_name": "Tiofeno"}
    first = P.start_pipeline(db, settings, runner, dict(payload), owner_uid=owner)
    second = P.start_pipeline(db, settings, runner, {**payload, "name": "Tiofeno-2"}, owner_uid=owner)
    without = P.start_pipeline(db, settings, runner, {**payload, "name": "Outro", "project_name": None}, owner_uid=owner)
    with db.session() as s:
        studies = {p.name: p for p in s.query(Project).all()}
        assert set(studies) == {"Tiofeno", "Pipeline"}                    # o segundo reaproveita o estudo "Tiofeno"
        assert studies["Tiofeno"].owner.uid == owner and studies["Pipeline"].owner.uid == owner
        assert first["project_uid"] == second["project_uid"] == studies["Tiofeno"].uid
        assert without["project_uid"] == studies["Pipeline"].uid         # API sem nome: como antes


def test_private_study_of_someone_else_is_not_reused(tmp_path):
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        other = User(name="Outra Pessoa", name_key="outra pessoa", password_hash="x")
        s.add(other)
        s.flush()
        S.create_project(s, {"name": "Tiofeno", "visibility": "private"}, owner_uid=other.uid)
    res = P.start_pipeline(db, settings, InlineRunner(db), {"name": "Tiofeno", "smiles": THIOPHENE, "mode": "package",
                                                            "config": CFG, "project_name": "Tiofeno"}, owner_uid=None)
    with db.session() as s:
        mine = s.query(Project).filter_by(uid=res["project_uid"]).one()
        assert mine.visibility == "lab" and mine.owner is None and s.query(Project).filter_by(name="Tiofeno").count() == 2


def test_study_of_another_person_with_the_same_name_is_not_used(tmp_path):
    """Nem o estudo do laboratório de outra pessoa recebe o cálculo: vira "Tiofeno (Pesquisador)", reaproveitado depois."""
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        other = User(name="Outra Pessoa", name_key="outra pessoa", password_hash="x")
        me = User(name="Pesquisador", name_key="pesquisador", password_hash="x")
        s.add_all([other, me])
        s.flush()
        S.create_project(s, {"name": "Tiofeno", "visibility": "lab"}, owner_uid=other.uid)
        mine = me.uid
    payload = {"name": "Tiofeno", "smiles": THIOPHENE, "mode": "package", "config": CFG, "project_name": "Tiofeno"}
    first = P.start_pipeline(db, settings, InlineRunner(db), dict(payload), owner_uid=mine)
    second = P.start_pipeline(db, settings, InlineRunner(db), {**payload, "name": "Tiofeno-2"}, owner_uid=mine)
    with db.session() as s:
        study = s.query(Project).filter_by(uid=first["project_uid"]).one()
        assert study.name == "Tiofeno (Pesquisador)" and study.owner.uid == mine
        assert second["project_uid"] == first["project_uid"]


def test_package_brought_back_with_stages_still_to_run_stays_ready(tmp_path):
    """Importar a pasta do pacote sem as etapas rodadas não marca o cálculo como concluído (antes: "Concluído")."""
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    res = P.start_pipeline(db, settings, InlineRunner(db), {"name": "Tiofeno", "smiles": THIOPHENE, "mode": "package",
                                                            "config": CFG, "project_name": "Tiofeno"})
    out = P.import_results(db, settings, res["uid"], announce=False)
    assert out["status"] == "ready" and out["imported"] == [] and any(m.endswith("xtb") for m in out["missing"])
