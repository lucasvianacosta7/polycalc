"""Rótulo da geometria (mínimo, não é mínimo, não caracterizada) e origem da partida (pedido 0320, itens 4 a 6).

Pacotes sintéticos: registros do portão de frequências escritos à mão, sem cálculo real.
"""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path

import pytest

from polycalc.pipeline import characterization as CH
from polycalc.pipeline import inputs, service
from polycalc.pipeline.schema import default_config

MOL = "A_N1"


def _cfg(**params) -> dict:
    cfg = default_config()
    for sid, prm in params.items():
        cfg["stages"][sid]["enabled"] = True
        cfg["stages"][sid]["params"].update(prm)
    return cfg


def _gate(root: Path, sid: str, count: int | None, verdict: str = "pass", tol: float = 50.0) -> None:
    folder = root / MOL / inputs.STAGE_DIRS[sid]
    folder.mkdir(parents=True, exist_ok=True)
    values = " ".join("-80.0" for _ in range(count or 0))
    (folder / ".polycalc_freq_gate").write_text(
        f"source=hess/g98.out\ntol_cm={tol}\nmax_count={count or 0}\ncount={'' if count is None else count}\n"
        f"imaginary_cm={values}\nverdict={verdict}\n")


def test_otimizacao_sem_frequencias_e_ponto_estacionario_nao_caracterizado(tmp_path):
    cfg = _cfg()
    dft = CH.characterize(tmp_path, MOL, "dft", cfg)
    assert dft is not None and dft["state"] == "uncharacterized" and dft["stage"] == "dft"
    assert dft["label"] == "ponto estacionário não caracterizado: otimizada por DFT, sem frequências"
    tddft = CH.characterize(tmp_path, MOL, "tddft", cfg)   # TD-DFT na geometria do DFT: o mesmo rótulo
    assert tddft is not None and (tddft["stage"], tddft["label"]) == ("dft", dft["label"])


def test_frequencias_sem_imaginaria_dao_minimo_e_seguem_pela_cadeia(tmp_path):
    _gate(tmp_path, "xtb", 0)
    cfg = _cfg(dft={"task": "SP"})   # o DFT de ponto único não muda a geometria do xTB
    for sid in ("xtb", "dft", "stda", "tddft"):
        info = CH.characterize(tmp_path, MOL, sid, cfg)
        assert info is not None and info["state"] == "minimum" and info["stage"] == "xtb", sid
        assert info["label"] == "mínimo: otimizada por xTB, nenhum modo imaginário além de 50 cm⁻¹"
        assert CH.downstream_warning(info, sid) is None


def test_imaginaria_aceita_nao_e_minimo_e_avisa_quem_usa_a_geometria(tmp_path):
    _gate(tmp_path, "xtb", 2, tol=12.5)
    cfg = _cfg()
    xtb = CH.characterize(tmp_path, MOL, "xtb", cfg)
    stda = CH.characterize(tmp_path, MOL, "stda", cfg)
    assert xtb is not None and stda is not None
    assert xtb["state"] == stda["state"] == "not_minimum" and xtb["count"] == 2
    assert xtb["label"] == "não é mínimo: otimizada por xTB, 2 modos imaginários além de 12,5 cm⁻¹"
    assert CH.downstream_warning(xtb, "xtb") is None, "a própria etapa já tem o portão nos avisos"
    assert CH.downstream_warning(stda, "stda") == (
        "Geometria que não é mínimo (otimizada por xTB, 2 modos imaginários além de 12,5 cm⁻¹). Os valores deste "
        "cálculo valem para essa geometria, não para um mínimo; confira antes de comparar com cálculos feitos num "
        "mínimo.")
    _gate(tmp_path, "xtb", 1, verdict="released")
    one = CH.characterize(tmp_path, MOL, "xtb", cfg)
    assert one is not None and one["label"].endswith("1 modo imaginário além de 50 cm⁻¹")


def test_frequencias_pedidas_e_nao_lidas_nao_caracterizam(tmp_path):
    _gate(tmp_path, "xtb", None, verdict="missing")
    info = CH.characterize(tmp_path, MOL, "xtb", _cfg())
    assert info is not None and info["state"] == "uncharacterized"
    assert info["label"] == "não caracterizada: as frequências de xTB foram pedidas, mas não foram lidas"


def test_geometria_do_campo_de_forca_nao_e_caracterizada(tmp_path):
    cfg = _cfg(dftb={"geometry": "ff", "task": "sp"})
    info = CH.characterize(tmp_path, MOL, "dftb", cfg)
    assert info is not None and info["stage"] == "ff" and info["state"] == "uncharacterized"
    assert info["label"] == "não caracterizada: geometria do campo de força, sem otimização quântica nem frequências"
    # o DFT otimizado de uma geometria do xTB caracterizado não herda o portão do xTB: a geometria é outra
    _gate(tmp_path, "xtb", 0)
    assert CH.characterize(tmp_path, MOL, "dft", cfg)["state"] == "uncharacterized"   # type: ignore[index]


def test_origem_da_partida_com_sha(tmp_path):
    folder = tmp_path / MOL / inputs.STAGE_DIRS["tddft"]
    folder.mkdir(parents=True)
    (folder / "geom.xyz").write_text("1\nsintetico\nH 0 0 0\n")
    info = CH.characterize(tmp_path, MOL, "tddft", _cfg())
    assert info is not None
    assert info["origin"] == {"stage": "dft", "file": "geom.xyz",
                              "sha256": hashlib.sha256(b"1\nsintetico\nH 0 0 0\n").hexdigest(),
                              "matches_source": None, "max_deviation_A": None}   # sem o dft.xyz no pacote, não dá para comparar
    xtb = CH.characterize(tmp_path, MOL, "xtb", _cfg())
    assert xtb is not None and xtb["origin"] == {"stage": "ff", "file": "input.xyz", "sha256": None,
                                                 "matches_source": None, "max_deviation_A": None}
    # Censor (#96 r2): o geom.gen do DFTB+ é convertido e nunca bate com o xtbopt.xyz; não vira "não é a saída"
    for sid, name in (("xtb", "xtbopt.xyz"), ("dftb", "geom.gen")):
        (tmp_path / MOL / inputs.STAGE_DIRS[sid]).mkdir(parents=True, exist_ok=True)
        (tmp_path / MOL / inputs.STAGE_DIRS[sid] / name).write_text(f"sintetico {sid}\n")
    dftb = CH.characterize(tmp_path, MOL, "dftb", _cfg(dftb={"task": "sp"}))
    assert dftb is not None and dftb["origin"]["sha256"] is not None and dftb["origin"]["matches_source"] is None


def test_recomeco_da_ultima_geometria_nao_e_a_saida_da_etapa_de_origem(tmp_path):
    """DFT com restart_from_last: o geom.xyz é o dft.xyz da tentativa anterior, não o xtbopt.xyz."""
    xtb = tmp_path / MOL / inputs.STAGE_DIRS["xtb"]
    dft = tmp_path / MOL / inputs.STAGE_DIRS["dft"]
    for folder in (xtb, dft):
        folder.mkdir(parents=True)
    (xtb / "xtbopt.xyz").write_text("1\nsintetico\nH 0 0 0\n")
    (dft / "geom.xyz").write_text("1\nsintetico\nH 0 0 0.1\n")
    cfg = _cfg(dft={"restart_from_last": True})
    info = CH.characterize(tmp_path, MOL, "dft", cfg)
    assert info is not None and info["origin"]["stage"] == "xtb" and info["origin"]["matches_source"] is False
    (dft / "geom.xyz").write_text("1\nsintetico\nH 0 0 0\n")   # sem recomeço: é a cópia da saída do xTB
    info = CH.characterize(tmp_path, MOL, "dft", cfg)
    assert info is not None and info["origin"]["matches_source"] is True


def test_mesma_geometria_com_outros_bytes_casa_pelo_conteudo(tmp_path):
    """Censor (#108 r1, C1): outras casas e outro comentário, a mesma geometria → é a saída da etapa de origem."""
    atoms = [("O", 0.1234567, -0.2345678, 0.3456789), ("H", 1.0123456, 0.4567891, -0.5678912)]

    def xyz(decimals: int, comment: str, dx: float = 0.0) -> str:
        rows = [f"{s} {x + (dx if i == 1 else 0.0):.{decimals}f} {y:.{decimals}f} {z:.{decimals}f}"
                for i, (s, x, y, z) in enumerate(atoms)]
        return "\n".join(["2", comment, *rows]) + "\n"

    xtb = tmp_path / MOL / inputs.STAGE_DIRS["xtb"]
    dft = tmp_path / MOL / inputs.STAGE_DIRS["dft"]
    for folder in (xtb, dft):
        folder.mkdir(parents=True)
    (xtb / "xtbopt.xyz").write_text(xyz(6, "energia inventada"))
    (dft / "geom.xyz").write_text(xyz(8, "outro comentario"))
    assert (xtb / "xtbopt.xyz").read_bytes() != (dft / "geom.xyz").read_bytes()
    info = CH.characterize(tmp_path, MOL, "dft", _cfg())
    assert info is not None and info["origin"]["stage"] == "xtb"
    assert info["origin"]["matches_source"] is True
    assert 0.0 < info["origin"]["max_deviation_A"] <= 5e-7 + 1e-12
    (dft / "geom.xyz").write_text(xyz(8, "outro comentario", dx=1e-3))   # acima da tolerância padrão
    info = CH.characterize(tmp_path, MOL, "dft", _cfg())
    assert info is not None and info["origin"]["matches_source"] is False
    assert info["origin"]["max_deviation_A"] == pytest.approx(1e-3, abs=1e-6)


def test_dft_so_de_frequencias_nao_diz_sem_frequencias(tmp_path):
    _gate(tmp_path, "dft", 2, tol=0.0)
    info = CH.characterize(tmp_path, MOL, "dft", _cfg(dft={"task": "Freq"}))
    assert info is not None and info["stage"] == "xtb" and info["state"] == "uncharacterized"
    assert info["label"] == (
        "ponto estacionário não caracterizado: otimizada por xTB, sem frequências de xTB; frequências de DFT nesta "
        "geometria, sem otimizar neste nível (2 modos imaginários além de 0 cm⁻¹): não caracterizam um ponto "
        "estacionário")
    _gate(tmp_path, "dft", None, verdict="missing")
    info = CH.characterize(tmp_path, MOL, "dft", _cfg(dft={"task": "Freq"}))
    assert info is not None and "(não lidas)" in info["label"]
    # o TD-DFT na geometria desse DFT sobe até o xTB e não leva as frequências do DFT
    tddft = CH.characterize(tmp_path, MOL, "tddft", _cfg(dft={"task": "Freq"}))
    assert tddft is not None and tddft["label"] == "ponto estacionário não caracterizado: otimizada por xTB, sem frequências"


def test_entrada_acima_do_teto_fica_sem_sha(tmp_path, monkeypatch):
    folder = tmp_path / MOL / inputs.STAGE_DIRS["dft"]
    folder.mkdir(parents=True)
    (folder / "geom.xyz").write_text("1\nsintetico\nH 0 0 0\n")
    monkeypatch.setattr(CH, "MAX_INPUT_BYTES", 8)
    info = CH.characterize(tmp_path, MOL, "dft", _cfg())
    assert info is not None and info["origin"]["sha256"] is None


def test_pasta_da_etapa_que_e_atalho_para_fora_nao_e_lida(tmp_path):
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "geom.xyz").write_text("1\nfora\nH 0 0 0\n")
    pkg = tmp_path / "pkg" / MOL
    pkg.mkdir(parents=True)
    (pkg / inputs.STAGE_DIRS["dft"]).symlink_to(outside, target_is_directory=True)
    info = CH.characterize(tmp_path / "pkg", MOL, "dft", _cfg())
    assert info is not None and info["origin"]["sha256"] is None


def test_atalho_no_lugar_da_entrada_nao_e_lido(tmp_path):
    outside = tmp_path / "fora.xyz"
    outside.write_text("1\nfora\nH 0 0 0\n")
    folder = tmp_path / "pkg" / MOL / inputs.STAGE_DIRS["dft"]
    folder.mkdir(parents=True)
    (folder / "geom.xyz").symlink_to(outside)
    info = CH.characterize(tmp_path / "pkg", MOL, "dft", _cfg())
    assert info is not None and info["origin"]["sha256"] is None


def test_etapas_de_muitas_geometrias_e_configuracao_antiga_ficam_sem_rotulo(tmp_path):
    cfg = _cfg()
    assert CH.characterize(tmp_path, MOL, "md", cfg) is None
    assert CH.characterize(tmp_path, MOL, "scan", cfg) is None
    assert CH.characterize(tmp_path, MOL, "dft", {"stages": {}}) is None


def test_manifesto_leva_o_rotulo_de_cada_etapa(tmp_path):
    cfg = _cfg()
    _gate(tmp_path, "xtb", 1)
    for sid in ("ff", "dft", "stda", "tddft"):
        (tmp_path / MOL / inputs.STAGE_DIRS[sid]).mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(service.write_calc_manifest(tmp_path, cfg, {MOL: "x"}).open(encoding="utf-8")))
    label = {r["etapa"]: r["caracterizacao_geometria"] for r in rows}
    assert label["ff"] == ""
    assert label["xtb"].startswith("não é mínimo: otimizada por xTB, 1 modo") and label["stda"] == label["xtb"]
    assert label["dft"].startswith("ponto estacionário não caracterizado") and label["tddft"] == label["dft"]


def test_importacao_leva_o_rotulo_ao_calculo_a_tela_e_ao_dataset(tmp_path):
    """Pacote sintético: xTB com uma imaginária aceita pelo limite da etapa; o sTDA na mesma geometria herda o rótulo."""
    pytest.importorskip("rdkit")
    from sqlalchemy import select

    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.runners import InlineRunner
    from polycalc.services import datasets
    from polycalc.services import structures as S
    from polycalc.services.calculations import run_dict

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        project_uid = S.create_project(s, {"name": "Rotulo", "code": "RG1"}).uid
    off = {"enabled": False}
    cfg = {"stages": {"oligomer": {"enabled": True, "params": {"n_units": [1]}},
                      "ff": {"enabled": True, "params": {"builder": "units", "method": "UFF", "dihedral": "syn",
                                                         "seed": 7}},
                      "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0, "hessian_max_n": 4}},
                      "stda": {"enabled": True, "params": {"geometry": "xtb"}}, "dft": off, "tddft": off, "dftb": off,
                      "md": off, "scan": off, "desc": off}}
    pipe = service.start_pipeline(db, settings, InlineRunner(db), {
        "project_uid": project_uid, "name": "Rotulo", "smiles": "[*:1]c1ccc([*:2])s1", "mode": "package", "config": cfg})
    pkg = Path(pipe["package_dir"])
    mol_dir = next(iter(pipe["molecule_dirs"]))
    stage = pkg / mol_dir / "01_xtb"
    stage.mkdir(parents=True, exist_ok=True)
    geom = (pkg / mol_dir / "00_ff" / "geom.xyz").read_text(encoding="utf-8")
    for name in ("input.xyz", "xtbopt.xyz"):
        (stage / name).write_text(geom, encoding="utf-8")
    (stage / "xtb.out").write_text(
        "      * xtb version 6.6.1\n   GEOMETRY OPTIMIZATION CONVERGED AFTER 5 ITERATIONS\n"
        "          | TOTAL ENERGY  -10.0000000000 Eh   |\n"
        "         | HOMO-LUMO GAP               3.000000 eV   |\n   delta SCC IP (eV):      7.0000\n"
        "   delta SCC EA (eV):      3.0000\n total:\n * wall-time:     0 d,  0 h,  0 min,  1.234 sec\n",
        encoding="utf-8")
    (stage / ".polycalc_freq_gate").write_text("source=hess/g98.out\ntol_cm=50\nmax_count=1\ncount=1\n"
                                               "imaginary_cm=-80.0\nverdict=pass\n")
    (stage / ".polycalc_status").write_text("completed\n")
    stda = pkg / mol_dir / inputs.STAGE_DIRS["stda"]
    stda.mkdir(parents=True, exist_ok=True)
    (stda / "geom.xyz").write_text(geom, encoding="utf-8")
    (stda / ".polycalc_status").write_text("completed\n")
    imported = service.import_results(db, settings, pipe["uid"], pkg, announce=False)
    with db.session() as s:
        runs = {r.module: r for r in s.scalars(select(CalculationRun).where(CalculationRun.uid.in_(imported["imported"])))}
        want = "não é mínimo: otimizada por xTB, 1 modo imaginário além de 50 cm⁻¹"
        for module in ("xtb", "stda"):
            info = runs[module].run_metadata["geometry_characterization"]
            assert (info["state"], info["label"], info["stage"]) == ("not_minimum", want, "xtb"), module
        assert runs["stda"].run_metadata["geometry_characterization"]["origin"] == {
            "stage": "xtb", "file": "geom.xyz", "sha256": hashlib.sha256(geom.encode("utf-8")).hexdigest(),
            "matches_source": True, "max_deviation_A": 0.0}
        assert any(w.startswith("Geometria que não é mínimo (otimizada por xTB") for w in runs["stda"].warnings or [])
        assert not any(w.startswith("Geometria que não é mínimo") for w in runs["xtb"].warnings or [])
        shown = run_dict(runs["stda"])["geometry_characterization"]
        assert shown == {"state": "not_minimum", "label": want, "origin_stage": "xtb",
                         "origin_sha256": hashlib.sha256(geom.encode("utf-8")).hexdigest(), "origin_matches": True}
        built = datasets.build_dataset(s, project_uid, {"mode": "oligomer", "modules": [{"module": "xtb"}]})
    assert list(built["provenance"]["geometry_characterization"]) == [want]


def test_execucao_antiga_ou_estranha_fica_sem_rotulo():
    from polycalc.services.calculations import _characterization

    assert _characterization(None) is None
    assert _characterization({"state": "outro", "label": "x"}) is None
    assert _characterization({"state": "minimum", "label": "mínimo: x", "origin": "texto"}) == {
        "state": "minimum", "label": "mínimo: x", "origin_stage": None, "origin_sha256": None, "origin_matches": None}
    odd = {"stage": 3, "sha256": "<b>nao</b>", "matches_source": "sim"}
    assert _characterization({"state": "minimum", "label": "x", "origin": odd}) == {
        "state": "minimum", "label": "x", "origin_stage": None, "origin_sha256": None, "origin_matches": None}
