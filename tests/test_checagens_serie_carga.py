"""Checagens de série (unidade fixa), carga formal/elétrons, pós-xTB e rótulo de confôrmero único.

Só moléculas sintéticas genéricas (tiofeno, bitiofeno, nitro-areno e sal de amônio quaternário) e saídas xTB
inventadas com números redondos.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pandas as pd
import pytest

from polycalc.cli import main
from polycalc.parsers.xtb import parse_xtb_run

pytest.importorskip("rdkit")

from polycalc.chem.oligomer import build_oligomer  # noqa: E402
from polycalc.chem.structure import parse_smiles, summarize  # noqa: E402
from polycalc.chem.validation import check_unit  # noqa: E402
from polycalc.pipeline import geometry as GEO  # noqa: E402
from polycalc.pipeline import geometry_store as G  # noqa: E402
from polycalc.pipeline import service as PS  # noqa: E402

BITHIOPHENE = "[*:1]c1ccc(-c2ccc([*:2])s2)s1"
THIOPHENE = "[*:1]c1ccc([*:2])s1"
NITRO_ARENE = "[*:1]c1ccc([N+](=O)[O-])c([*:2])c1"  # cargas formais +1/-1 com soma 0
CATION_ARENE = "[*:1]c1ccc([N+](C)(C)C)c([*:2])c1"  # carga formal +1 por unidade

FF_UNITS = {
    "builder": "units", "method": "MMFF94", "fallback_uff": False, "dihedral": "none", "dihedral_table": "",
    "same_unit_conformer": True, "n_conformers": 6, "max_iters": 1000, "seed": 42,
}


def _only_xtb_cfg(*, ff_params: dict | None = None, xtb_params: dict | None = None, **top) -> dict:
    off = {"enabled": False}
    xtb_stage: dict = {"enabled": True}
    if xtb_params is not None:
        xtb_stage["params"] = xtb_params
    stages: dict = {"xtb": xtb_stage, "stda": off, "dft": off, "tddft": off, "desc": off}
    if ff_params is not None:
        stages["ff"] = {"enabled": True, "params": ff_params}
    return {"stages": stages, **top}


def _cli(capsys, *argv: str) -> tuple[int, dict | str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    text = out if out.strip() else err
    if "--json" in argv and text.strip():
        return code, json.loads(text), err
    return code, text, err


def _xtb_out(*, homo_occ: str = "2.0000", lumo_occ: str = "0.0000", homo_ev: float = -9.5, lumo_ev: float = -7.0,
             with_dipole_quad: bool = False) -> str:
    gap = lumo_ev - homo_ev
    extra = ""
    if with_dipole_quad:
        extra = """\
molecular dipole:
                 x           y           z       tot (Debye)
 q only:       0.000       0.000       0.000
   full:       1.500       0.000       0.000         1.500
molecular quadrupole (traceless):
                xx          xy          yy          xz          yz          zz
 q only:       0.000       0.000       0.000       0.000       0.000       0.000
   full:       2.000       0.000      -1.000       0.000       0.000      -1.000
"""
    return f"""\
          program call               : xtb input.xyz --gfn 2 --opt
    * Orbital Energies and Occupations

         #    Occupation            Energy/Eh            Energy/eV
      -------------------------------------------------------------
        10        2.0000           -0.4000000             -10.0000
        11        {homo_occ}           -0.3500000             {homo_ev:8.4f} (HOMO)
        12        {lumo_occ}           -0.2500000             {lumo_ev:8.4f} (LUMO)
        13                         -0.2000000              -5.5000
      -------------------------------------------------------------
                  HL-Gap            {gap / 27.2114:0.7f} Eh            {gap:0.4f} eV

{extra}           -------------------------------------------------
          | TOTAL ENERGY              -10.000000000000 Eh   |
          | HOMO-LUMO GAP              {gap:15.12f} eV   |
           -------------------------------------------------
 * finished run on 2026/01/01 at 00:00:00.000
"""


@pytest.fixture()
def home(tmp_path, monkeypatch, neutral_presets) -> str:
    monkeypatch.delenv("POLYCALC_DB_URL", raising=False)
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    return str(tmp_path / "dados")


def _make_study(capsys, home: str, tmp_path: Path, code_name: str, rows: list[tuple[str, str]]) -> str:
    code, _, _ = _cli(capsys, "estudo", "--home", home, "criar", f"Estudo {code_name}", "--codigo", code_name, "--json")
    assert code == 0
    csv_path = tmp_path / f"{code_name}.csv"
    body = "mol_name,smiles_F*\n" + "\n".join(f"{n},{s}" for n, s in rows) + "\n"
    csv_path.write_text(body, encoding="utf-8")
    code, out, _ = _cli(capsys, "estudo", "--home", home, "importar-polimeros", code_name, str(csv_path), "--json")
    assert code == 0, out
    return code_name


# ---------------------------------------------------------------- Item 1: unidade fixa na série


def test_item1_troca_de_conformero_para_por_padrao_e_permite_com_opcao():
    # unit_conformer=999 simula um confôrmero da série que não serviu neste N (troca inevitável).
    with pytest.raises(GEO.UnitConformerSwitchError, match="allow_unit_conformer_switch"):
        GEO.build_3d_units(BITHIOPHENE, 1, "MMFF94", 6, 1000, 42, unit_conformer=999)

    allowed = GEO.build_3d_units(
        BITHIOPHENE, 1, "MMFF94", 6, 1000, 42, unit_conformer=999, allow_conformer_switch=True
    )
    assert allowed.unit_conformer_switched is True
    assert allowed.unit_conformer_requested == 999
    assert allowed.unit_conformer_id != 999
    assert any("não serviu neste N" in w for w in allowed.warnings)

    prov = G.provenance(allowed, G.recipe(BITHIOPHENE, FF_UNITS), 1)
    assert prov["unit_conformer_switched"] is True
    assert prov["unit_conformer_requested"] == 999
    assert prov["unit_conformer_id"] == allowed.unit_conformer_id


def test_item1_serie_no_pacote_para_na_troca_e_registra_na_proveniencia_quando_permitida(
    home, tmp_path, capsys, monkeypatch
):
    study = _make_study(capsys, home, tmp_path, "SER1", [("BT", BITHIOPHENE)])
    real_build_units = GEO.build_3d_units

    def force_switch_on_n1(template, n_units, *args, **kwargs):
        # Simula que o confôrmero escolhido no maior N (N=2) não serviu em N=1.
        if n_units == 1 and kwargs.get("unit_conformer") is not None:
            kwargs = {**kwargs, "unit_conformer": 999}
        return real_build_units(template, n_units, *args, **kwargs)

    monkeypatch.setattr(GEO, "build_3d_units", force_switch_on_n1)

    cfg_path = tmp_path / "cfg_units.json"
    cfg_path.write_text(json.dumps(_only_xtb_cfg(ff_params=FF_UNITS)), encoding="utf-8")

    # Padrão: para e não gera pacote.
    code, err, _ = _cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(cfg_path), "--n", "1", "2",
                        "--json")
    assert code == 1 and err["pacotes"] == []
    assert "allow_unit_conformer_switch" in json.dumps(err, ensure_ascii=False)

    # Com opção explícita (--permitir-troca-conformero / allow_unit_conformer_switch=true): gera e registra proveniência.
    code, out, _ = _cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(cfg_path), "--n", "1", "2",
                        "--permitir-troca-conformero", "--json")
    assert code == 0, out
    pkg = out["pacotes"][0]
    assert any("troca autorizada" in w for w in pkg["avisos"])
    n1_dir = next(d for d in pkg["geometrias"] if d.endswith("_N1"))
    assert pkg["geometrias"][n1_dir]["unit_conformer_switched"] is True
    assert pkg["geometrias"][n1_dir]["unit_conformer_requested"] == 999
    prov = json.loads((Path(pkg["pasta"]) / n1_dir / "00_ff" / "geom_provenance.json").read_text(encoding="utf-8"))
    assert prov["unit_conformer_switched"] is True and prov["unit_conformer_requested"] == 999


# ---------------------------------------------------------------- Item 2: carga formal e elétrons ímpares


def test_item2_construcao_avisa_carga_formal_soma_zero_e_diferente_de_zero():
    s_nitro = summarize(parse_smiles(NITRO_ARENE))
    assert s_nitro.has_formal_charges is True and s_nitro.formal_charge == 0
    assert any("carga formal" in w and "soma total 0" in w for w in s_nitro.warnings)

    o_nitro = build_oligomer(NITRO_ARENE, 1)
    assert o_nitro.status == "ok_with_warnings"
    assert any("carga formal" in w for w in o_nitro.warnings)

    chk = check_unit("NIT", NITRO_ARENE)
    assert chk.ok and any("carga formal" in r for r in chk.review)

    s_cat = summarize(parse_smiles(CATION_ARENE))
    assert s_cat.has_formal_charges is True and s_cat.formal_charge == 1
    assert any("carga formal" in w and "+1" in w for w in s_cat.warnings)

    s_clean = summarize(parse_smiles(THIOPHENE))
    assert s_clean.has_formal_charges is False and not any("carga formal" in w for w in s_clean.warnings)


def test_item2_preflight_exige_carga_declarada_e_recusa_eletrons_impares_com_mult_1(settings, neutral_presets):
    # Padrões neutros: a série (n_units) não pode vir de um pacote de padrões do ambiente.
    # Nitro-areno (soma 0) sem carga/uhf declarados: aviso + erro.
    res = PS.preflight(settings, {"name": "NIT", "smiles": NITRO_ARENE, "config": _only_xtb_cfg()})
    assert any("carga formal" in w for w in res["warnings"])
    assert any("marque a confirmação" in e for e in res["errors"])

    # Nitro-areno (soma 0) com carga e uhf preenchidos mas sem confirmação: as chaves sozinhas não declaram.
    res_keys = PS.preflight(settings, {
        "name": "NIT", "smiles": NITRO_ARENE,
        "config": _only_xtb_cfg(xtb_params={"charge": 0, "uhf": 0}),
    })
    assert any("marque a confirmação" in e for e in res_keys["errors"])
    assert res_keys["formal_charge"] is True

    # Nitro-areno (soma 0) com carga e uhf declarados e confirmados: passa com aviso.
    res_ok = PS.preflight(settings, {
        "name": "NIT", "smiles": NITRO_ARENE,
        "config": _only_xtb_cfg(xtb_params={"charge": 0, "uhf": 0}, charge_declared=True),
    })
    assert res_ok["errors"] == []
    assert any("carga formal" in w for w in res_ok["warnings"])

    # Cátion (soma +1) sem carga declarada: erro exigindo carga + erro de elétrons ímpares com mult 1.
    res_cat = PS.preflight(settings, {"name": "CAT", "smiles": CATION_ARENE, "config": _only_xtb_cfg()})
    assert any("marque a confirmação" in e for e in res_cat["errors"])
    assert any("número ímpar de elétrons" in e for e in res_cat["errors"])

    # Cátion (soma +1) declarando charge=0 e uhf=0 (mult 1) → elétrons ímpares com multiplicidade 1 = ERRO.
    res_odd = PS.preflight(settings, {
        "name": "CAT", "smiles": CATION_ARENE,
        "config": _only_xtb_cfg(xtb_params={"charge": 0, "uhf": 0}, charge_declared=True),
    })
    assert any("número ímpar de elétrons" in e and "multiplicidade 1" in e for e in res_odd["errors"])

    # Cátion (soma +1) declarando charge=1 e uhf=0 (elétrons pares, camada fechada) → passa!
    res_cat_ok = PS.preflight(settings, {
        "name": "CAT", "smiles": CATION_ARENE,
        "config": _only_xtb_cfg(xtb_params={"charge": 1, "uhf": 0}, charge_declared=True),
    })
    assert res_cat_ok["errors"] == []

    # Neutro com elétrons pares mas uhf=1 (multiplicidade 2): paridade incompatível = ERRO.
    res_par = PS.preflight(settings, {
        "name": "TH", "smiles": THIOPHENE,
        "config": _only_xtb_cfg(xtb_params={"charge": 0, "uhf": 1}),
    })
    assert any("paridade incompatível" in e for e in res_par["errors"])


def test_item2_cli_pacote_recusa_nitro_sem_carga_e_gera_quando_declarada(home, tmp_path, capsys):
    study = _make_study(capsys, home, tmp_path, "CHG", [("NIT", NITRO_ARENE)])
    cfg_missing = tmp_path / "sem_carga.json"
    cfg_missing.write_text(json.dumps(_only_xtb_cfg()), encoding="utf-8")
    code, err, _ = _cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(cfg_missing), "--n", "1",
                        "--json")
    assert code == 1 and err["pacotes"] == []
    assert "marque a confirmação" in json.dumps(err, ensure_ascii=False)
    assert "--carga-declarada" in err["dica"]

    cfg_ok = tmp_path / "com_carga.json"
    cfg_ok.write_text(json.dumps(_only_xtb_cfg(xtb_params={"charge": 0, "uhf": 0})), encoding="utf-8")
    code, err, _ = _cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(cfg_ok), "--n", "1",
                        "--json")
    assert code == 1 and "marque a confirmação" in json.dumps(err, ensure_ascii=False)  # sem confirmar
    code, out, _ = _cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(cfg_ok), "--n", "1",
                        "--carga-declarada", "--json")
    assert code == 0, out
    assert len(out["pacotes"]) == 1
    assert any("carga formal" in w for w in out["pacotes"][0]["avisos"])


def test_item2_config_completa_da_tela_exige_confirmacao(settings, neutral_presets):
    # A tela manda a config completa (default_config) com carga/multiplicidade pré-preenchidas.
    from polycalc.pipeline.schema import default_config

    cfg = default_config()
    cfg["stages"]["oligomer"]["params"]["n_units"] = [1]
    cfg["stages"]["xtb"]["enabled"] = True
    res = PS.preflight(settings, {"name": "NIT", "smiles": NITRO_ARENE, "config": cfg})
    assert res["formal_charge"] is True
    assert any("marque a confirmação" in e for e in res["errors"])

    res_ok = PS.preflight(settings, {"name": "NIT", "smiles": NITRO_ARENE, "config": {**cfg, "charge_declared": True}})
    assert not any("marque a confirmação" in e for e in res_ok["errors"])
    assert not any("ímpar" in e or "paridade" in e for e in res_ok["errors"])

    res_clean = PS.preflight(settings, {"name": "TH", "smiles": THIOPHENE, "config": cfg})
    assert res_clean["formal_charge"] is False
    assert not any("marque a confirmação" in e for e in res_clean["errors"])


@pytest.mark.parametrize("bad", [
    {"stages": {"oligomer": {"params": {"n_units": 3}}}},
    {"stages": {"xtb": {"enabled": True, "params": {"charge": "a"}}}},
    {"stages": {"xtb": {"enabled": True, "params": {"charge": 1.5}}}},
])
def test_item2_preflight_com_entrada_malformada_devolve_erro_sem_excecao(settings, neutral_presets, bad):
    res = PS.preflight(settings, {"name": "TH", "smiles": THIOPHENE, "config": bad})
    assert res["errors"], res


# ---------------------------------------------------------------- Item 3: pós-xTB suspeito sem descartar


def test_item3_xtb_ocupacao_fracionaria_e_gap_configuravel_marcam_sem_descartar(tmp_path):
    # Ocupação fracionária leve com gap amplo (2,5 eV): marcada como suspeita, sem erro.
    frac_file = tmp_path / "frac.out"
    frac_file.write_text(_xtb_out(homo_occ="1.9500", lumo_occ="0.0500", homo_ev=-9.5, lumo_ev=-7.0), encoding="utf-8")
    parsed = parse_xtb_run(frac_file)
    assert not parsed.errors
    assert parsed.metadata["fractional_occupation"] is True
    assert parsed.metadata["xtb_suspect"] is True
    assert any("Ocupação fracionária" in w for w in parsed.warnings)

    # Gap de 0,40 eV com ocupação inteira: normal no limite padrão (0,3 eV), suspeito com limite 0,5 eV.
    gap_file = tmp_path / "gap.out"
    gap_file.write_text(_xtb_out(homo_occ="2.0000", lumo_occ="0.0000", homo_ev=-9.0, lumo_ev=-8.6), encoding="utf-8")
    default_res = parse_xtb_run(gap_file)
    assert not default_res.errors
    assert default_res.metadata["near_zero_gap"] is False
    assert default_res.metadata["xtb_suspect"] is False

    custom_res = parse_xtb_run(gap_file, gap_suspect_eV=0.5)
    assert not custom_res.errors
    assert custom_res.metadata["near_zero_gap"] is True
    assert custom_res.metadata["xtb_suspect"] is True
    assert custom_res.metadata["gap_suspect_threshold_eV"] == pytest.approx(0.5)
    # O limite configurável não muda o diagnóstico de birradical (valência livre), que segue no limite fixo.
    assert custom_res.metadata["biradical_suspect"] is False
    assert not any("birradical" in w for w in custom_res.warnings)
    assert any("Resultado xTB suspeito" in w for w in custom_res.warnings)


# ---------------------------------------------------------------- Itens 3 + 4: fluxo CLI e exportação


def test_item3_e_item4_importar_suspeito_e_exportar_rotulo_conformero_unico(home, tmp_path, capsys):
    study = _make_study(capsys, home, tmp_path, "EXP", [("TH", THIOPHENE)])
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(_only_xtb_cfg(xtb_gap_suspect_eV=0.5)), encoding="utf-8")
    code, pkg_out, _ = _cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(cfg_path), "--n", "1", "2",
                            "--json")
    assert code == 0, pkg_out
    pkg_dir = Path(pkg_out["pacotes"][0]["pasta"])
    manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))

    for olig in manifest["oligomers"]:
        stage = pkg_dir / olig["dir"] / "01_xtb"
        stage.mkdir(parents=True, exist_ok=True)
        # N=1 com ocupação fracionária + dipolo/quadrupolo; N=2 com gap 0,4 eV (< 0,5 eV configurado).
        if olig["n_units"] == 1:
            text = _xtb_out(homo_occ="1.9500", lumo_occ="0.0500", homo_ev=-9.5, lumo_ev=-7.0, with_dipole_quad=True)
        else:
            text = _xtb_out(homo_occ="2.0000", lumo_occ="0.0000", homo_ev=-9.0, lumo_ev=-8.6, with_dipole_quad=True)
        (stage / "xtb.out").write_text(text, encoding="utf-8")
        (stage / ".polycalc_status").write_text("completed\n", encoding="utf-8")

    # Importação: ambos marcados como suspeitos, nenhum descartado (com_falha == 0).
    code, imp_out, _ = _cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(pkg_dir), "--json")
    assert code == 0, imp_out
    assert imp_out["importados"] == 2 and imp_out["com_falha"] == 0 and imp_out["suspeitos"] == 2

    # Exportação CSV + XLSX: rótulo "confôrmero único" para dipolo e quadrupolo e suspeitos preservados.
    dest = tmp_path / "tabelas"
    code, exp_out, _ = _cli(capsys, "estudo", "--home", home, "exportar", study, "--saida", str(dest),
                            "--formato", "ambos", "--modulo", "xtb", "--json")
    assert code == 0, exp_out

    with Path(exp_out["arquivos"]["csv"]).open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2
    assert "xtb_conformer_scope" in rows[0]
    assert {r["xtb_conformer_scope"] for r in rows} == {"confôrmero único"}
    assert [float(r["xtb_dipole_Debye"]) for r in rows] == pytest.approx([1.5, 1.5])
    assert [float(r["xtb_quad_anisotropy"]) for r in rows] == pytest.approx([3.0, 3.0])

    xlsx_path = Path(exp_out["arquivos"]["xlsx"])
    cols_df = pd.read_excel(xlsx_path, sheet_name="colunas")
    prov_df = pd.read_excel(xlsx_path, sheet_name="proveniencia")
    sobre_df = pd.read_excel(xlsx_path, sheet_name="sobre")

    scope_by_col = dict(zip(cols_df["column"], cols_df["conformer_scope"]))
    assert scope_by_col["xtb_dipole_Debye"] == "confôrmero único"
    assert scope_by_col["xtb_quad_anisotropy"] == "confôrmero único"
    assert scope_by_col["xtb_Qxx_raw"] == "confôrmero único"
    assert pd.isna(scope_by_col["xtb_HOMO_eV"])

    assert bool(prov_df["suspect"].all())
    assert any("ocupação fracionária" in str(v) for v in prov_df["suspect_reasons"])
    assert any("gap HOMO–LUMO" in str(v) for v in prov_df["suspect_reasons"])

    sobre_map = dict(zip(sobre_df["campo"], sobre_df["valor"]))
    assert "confôrmero único" in sobre_map["dependencia_conformacional"]
    assert "xtb_dipole_Debye" in sobre_map["dependencia_conformacional"]


def test_item3_cli_gap_suspeito_e_item4_sem_dipolo_sem_coluna_extra(home, tmp_path, capsys):
    study = _make_study(capsys, home, tmp_path, "GAPCLI", [("TH", THIOPHENE)])
    cfg_path = tmp_path / "cfg_default_gap.json"
    cfg_path.write_text(json.dumps(_only_xtb_cfg()), encoding="utf-8")
    code, pkg_out, _ = _cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(cfg_path), "--n", "1",
                            "--json")
    assert code == 0, pkg_out
    pkg_dir = Path(pkg_out["pacotes"][0]["pasta"])
    manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    stage = pkg_dir / manifest["oligomers"][0]["dir"] / "01_xtb"
    stage.mkdir(parents=True, exist_ok=True)
    # Gap de 0,40 eV e sem dipolo/quadrupolo.
    (stage / "xtb.out").write_text(_xtb_out(homo_ev=-9.0, lumo_ev=-8.6, with_dipole_quad=False), encoding="utf-8")
    (stage / ".polycalc_status").write_text("completed\n", encoding="utf-8")

    # --gap-suspeito não finito é recusado na própria CLI (código 1), antes de importar.
    for bad in ("nan", "inf"):
        code, err, _ = _cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(pkg_dir),
                            "--gap-suspeito", bad, "--json")
        assert code == 1 and "gap-suspeito" in json.dumps(err, ensure_ascii=False)

    # --gap-suspeito 0.5 marca como suspeito sem descartar.
    code, imp_out, _ = _cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(pkg_dir),
                            "--gap-suspeito", "0.5", "--json")
    assert code == 0, imp_out
    assert imp_out["importados"] == 1 and imp_out["com_falha"] == 0 and imp_out["suspeitos"] == 1

    # Exportação sem dipolo/quadrupolo não acrescenta xtb_conformer_scope.
    dest = tmp_path / "tabelas_sem_dip"
    code, exp_out, _ = _cli(capsys, "estudo", "--home", home, "exportar", study, "--saida", str(dest),
                            "--formato", "csv", "--modulo", "xtb", "--json")
    assert code == 0, exp_out
    with Path(exp_out["arquivos"]["csv"]).open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1 and "xtb_conformer_scope" not in rows[0]
