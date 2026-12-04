"""Testes sintéticos para junção validada por InChIKey e tabela de estruturas versionada (Pedido 7, itens 1–2).

Apenas moléculas sintéticas genéricas (tiofeno, benzeno, etileno, furano, nitrobenzeno, metil-radical) e tabelas
inventadas, sem nenhum dado científico real.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from polycalc.chem.identity import compute_identity
from polycalc.cli import main as cli_main
from polycalc.services import tables as T
from polycalc.services.errors import ServiceError
from polycalc.services.tables import StructureRegressionError, TableJoinError

pytest.importorskip("rdkit")


def _ik(smiles: str) -> str:
    res = compute_identity(smiles)
    assert res.status == "OK" and res.inchikey is not None
    return res.inchikey


# =========================================================================== #
# Item 1 — Junção por InChIKey que falha alto
# =========================================================================== #


def test_join_by_inchikey_succeeds_with_divergent_name_and_reports_name_loss():
    ik_th = _ik("c1ccsc1")
    ik_bz = _ik("c1ccccc1")
    ik_et = _ik("C=C")

    structures = pd.DataFrame([
        {"polymer": "Tiofeno_A", "inchikey": ik_th, "smiles": "c1ccsc1"},
        {"polymer": "Benzeno", "inchikey": ik_bz, "smiles": "c1ccccc1"},
        {"polymer": "Etileno", "inchikey": ik_et, "smiles": "C=C"},
    ])
    # 1 nome divergente ("Tiofeno-A" em vez de "Tiofeno_A"), mas mesmo InChIKey.
    targets = pd.DataFrame([
        {"polymer": "Tiofeno-A", "inchikey": ik_th, "target_y": 2.5},
        {"polymer": "Benzeno", "inchikey": ik_bz, "target_y": 4.0},
        {"polymer": "Etileno", "inchikey": ik_et, "target_y": 6.0},
    ])

    res = T.join_by_inchikey(
        structures,
        targets,
        expected_systems=3,
        expected_rows=3,
        required_systems=["Tiofeno_A", ik_bz],
    )
    assert len(res["data"]) == 3
    rep = res["report"]
    assert rep["n_systems"] == 3
    assert rep["n_rows"] == 3
    cmp_name = rep["name_join_comparison"]
    assert cmp_name["lost_by_name_count"] == 1
    assert cmp_name["lost_by_name"][0]["inchikey"] == ik_th
    assert cmp_name["lost_by_name"][0]["structure_name"] == "Tiofeno_A"
    assert cmp_name["lost_by_name"][0]["target_names"] == ["Tiofeno-A"]
    assert any("perdido 1 sistema" in w for w in rep["warnings"])
    # Garante JSON estrito sem NaN no relatório.
    json.dumps(rep, allow_nan=False)


def test_join_by_inchikey_fails_loudly_on_missing_extra_counts_required_and_invalid_keys():
    ik_th = _ik("c1ccsc1")
    ik_bz = _ik("c1ccccc1")
    ik_et = _ik("C=C")
    ik_fu = _ik("c1ccoc1")

    structures = pd.DataFrame([
        {"polymer": "Tiofeno", "inchikey": ik_th},
        {"polymer": "Benzeno", "inchikey": ik_bz},
        {"polymer": "Etileno", "inchikey": ik_et},
    ])
    # Falta Etileno em alvos e sobra Furano sem estrutura.
    targets_mismatch = pd.DataFrame([
        {"polymer": "Tiofeno", "inchikey": ik_th, "y": 1.0},
        {"polymer": "Benzeno", "inchikey": ik_bz, "y": 2.0},
        {"polymer": "Furano", "inchikey": ik_fu, "y": 3.0},
    ])
    with pytest.raises(TableJoinError) as exc_info:
        T.join_by_inchikey(structures, targets_mismatch)
    det = exc_info.value.report
    assert det["missing_in_targets"] == [{"inchikey": ik_et, "name": "Etileno"}]
    assert det["missing_in_structures"] == [{"inchikey": ik_fu, "name": "Furano"}]

    # Permitindo extras mas exigindo pertença de Etileno e contagem esperada 3 → falha alto!
    with pytest.raises(TableJoinError) as exc_req:
        T.join_by_inchikey(
            structures,
            targets_mismatch,
            allow_extra_structures=True,
            allow_extra_targets=True,
            expected_systems=3,
            expected_rows=3,
            required_systems=["Tiofeno", "Etileno"],
        )
    det_req = exc_req.value.report
    assert det_req["missing_required"] == ["Etileno"]
    assert det_req["count_mismatch"]["systems"] == {"expected": 3, "actual": 2}
    assert det_req["count_mismatch"]["rows"] == {"expected": 3, "actual": 2}

    # InChIKey inválido ou duplicado falha alto (nunca faz fallback por nome).
    bad_targets = pd.DataFrame([
        {"polymer": "Tiofeno", "inchikey": "NAO-E-INCHIKEY", "y": 1.0},
    ])
    with pytest.raises(TableJoinError) as exc_bad:
        T.join_by_inchikey(structures.iloc[:1], bad_targets)
    assert len(exc_bad.value.report["invalid_target_keys"]) == 1


# =========================================================================== #
# Item 2 — Tabela de estruturas versionada com carga formal, radicais e regressão
# =========================================================================== #


def test_build_structure_table_checks_formal_charges_radicals_and_repeat_units():
    # Nitrobenzeno tem átomos com carga formal (soma 0) + unidade repetitiva de tiofeno com wildcards.
    df_ok = pd.DataFrame([
        {"mol_name": "Nitrobenzeno", "smiles": "[O-][N+](=O)c1ccccc1"},
        {"mol_name": "TiofenoUnit", "smiles": "[*:1]c1ccc([*:2])s1"},
    ])
    built = T.build_structure_table(df_ok)
    data = built["data"]
    assert len(data) == 2
    row_nb = data.loc[data["polymer"] == "Nitrobenzeno"].iloc[0]
    assert bool(row_nb["has_formal_charges"]) is True
    assert int(row_nb["formal_charge"]) == 0
    assert built["report"]["n_formal_charge_warnings"] == 1
    assert any("carga formal" in w for w in built["report"]["warnings"])

    row_th = data.loc[data["polymer"] == "TiofenoUnit"].iloc[0]
    assert row_th["structure_kind"] == "repeat_unit"
    assert row_th["inchikey"] == _ik("c1ccsc1")

    # Radical recusado por padrão e permitido com aviso quando strict_radicals=False.
    df_rad = pd.DataFrame([{"mol_name": "MetilRadical", "smiles": "[CH3]"}])
    with pytest.raises(ServiceError, match="radical"):
        T.build_structure_table(df_rad, strict_radicals=True)
    built_rad = T.build_structure_table(df_rad, strict_radicals=False)
    assert built_rad["report"]["n_radicals"] == 1
    assert any("radical" in w for w in built_rad["report"]["warnings"])


def test_versioned_structure_table_preserves_history_and_detects_regression(tmp_path: Path):
    root = tmp_path / "tabelas"

    # Versão 1
    v1_raw = pd.DataFrame([
        {"polymer": "Tiofeno", "smiles": "c1ccsc1"},
        {"polymer": "Benzeno", "smiles": "c1ccccc1"},
        {"polymer": "Etileno", "smiles": "C=C"},
    ])
    res1 = T.save_structure_table_version(root, "base_sintetica", v1_raw)
    assert res1["version"] == 1
    assert res1["previous_version"] is None
    assert Path(res1["csv"]).is_file() and Path(res1["manifest"]).is_file()
    v1_bytes = Path(res1["csv"]).read_bytes()

    # Versão 2: Tiofeno igual, Benzeno renomeado (mesmo InChIKey), Etileno alterado, Furano adicionado.
    v2_raw = pd.DataFrame([
        {"polymer": "Tiofeno", "smiles": "c1ccsc1"},
        {"polymer": "Benzeno_v2", "smiles": "c1ccccc1"},
        {"polymer": "Etileno", "smiles": "CC=C"},
        {"polymer": "Furano", "smiles": "c1ccoc1"},
    ])
    res2 = T.save_structure_table_version(
        root, "base_sintetica", v2_raw, must_be_identical=["Tiofeno"]
    )
    assert res2["version"] == 2
    assert res2["previous_version"] == 1
    assert res2["previous_sha256"] == res1["sha256"]
    # v1 nunca é sobrescrita!
    assert Path(res1["csv"]).read_bytes() == v1_bytes

    reg = res2["regression"]
    assert reg["regression_ok"] is True
    assert reg["unchanged"] == ["Tiofeno"]
    assert len(reg["renamed"]) == 1 and reg["renamed"][0]["before"] == "Benzeno" and reg["renamed"][0]["after"] == "Benzeno_v2"
    assert len(reg["changed"]) == 1 and reg["changed"][0]["polymer"] == "Etileno"
    assert len(reg["added"]) == 1 and reg["added"][0]["polymer"] == "Furano"
    assert reg["removed"] == []

    # Tentativa de v3 alterando um sistema marcado em must_be_identical → recusa e não cria v3!
    v3_bad = v2_raw.copy()
    v3_bad.loc[v3_bad["polymer"] == "Tiofeno", "smiles"] = "Cc1ccsc1"
    with pytest.raises(StructureRegressionError) as exc_reg:
        T.save_structure_table_version(
            root, "base_sintetica", v3_bad, must_be_identical=["Tiofeno"], fail_on_regression=True
        )
    assert not (root / "base_sintetica" / "v3").exists()
    assert exc_reg.value.report["regression_ok"] is False
    assert exc_reg.value.report["regression_violations"][0]["polymer"] == "Tiofeno"


# =========================================================================== #
# CLI e guardas de segurança
# =========================================================================== #


def test_cli_tabelas_versionar_comparar_juntar_and_security(tmp_path: Path, capsys):
    home = tmp_path / "home"
    out_tables = tmp_path / "tabelas"

    csv_v1 = tmp_path / "s1.csv"
    csv_v1.write_text("polymer,smiles\nTiofeno,c1ccsc1\nBenzeno,c1ccccc1\n", encoding="utf-8")
    rc1 = cli_main([
        "estudo", "--home", str(home), "tabelas", "versionar",
        "--csv", str(csv_v1), "--saida", str(out_tables), "--nome", "base_cli", "--json",
    ])
    assert rc1 == 0
    doc1 = json.loads(capsys.readouterr().out)
    assert doc1["ok"] is True and doc1["version"] == 1

    # v2 idêntica em Tiofeno, adiciona Furano
    csv_v2 = tmp_path / "s2.csv"
    csv_v2.write_text("polymer,smiles\nTiofeno,c1ccsc1\nBenzeno,c1ccccc1\nFurano,c1ccoc1\n", encoding="utf-8")
    rc2 = cli_main([
        "estudo", "--home", str(home), "tabelas", "versionar",
        "--csv", str(csv_v2), "--saida", str(out_tables), "--nome", "base_cli",
        "--deve-ser-identico", "Tiofeno", "--json",
    ])
    assert rc2 == 0
    doc2 = json.loads(capsys.readouterr().out)
    assert doc2["version"] == 2 and doc2["regression"]["regression_ok"] is True

    # Comparar v1 vs v2 pela CLI
    rc_cmp = cli_main([
        "estudo", "--home", str(home), "tabelas", "comparar",
        "--anterior", doc1["csv"], "--atual", doc2["csv"],
        "--deve-ser-identico", "Tiofeno", "--falhar-regressao", "--json",
    ])
    assert rc_cmp == 0
    doc_cmp = json.loads(capsys.readouterr().out)
    assert doc_cmp["regression_ok"] is True and len(doc_cmp["added"]) == 1

    # Junção pela CLI com 1 nome divergente passando por InChIKey
    targets_csv = tmp_path / "alvos.csv"
    targets_csv.write_text(
        f"polymer,inchikey,alvo\nTiofeno_alt,{_ik('c1ccsc1')},1.5\nBenzeno,{_ik('c1ccccc1')},2.5\nFurano,{_ik('c1ccoc1')},3.5\n",
        encoding="utf-8",
    )
    joined_csv = tmp_path / "unido.csv"
    rc_join = cli_main([
        "estudo", "--home", str(home), "tabelas", "juntar",
        "--estruturas", doc2["csv"], "--alvos", str(targets_csv), "--saida", str(joined_csv),
        "--esperado-sistemas", "3", "--esperado-linhas", "3", "--obrigatorio", "Tiofeno", "--json",
    ])
    assert rc_join == 0
    doc_join = json.loads(capsys.readouterr().out)
    assert doc_join["n_systems"] == 3 and doc_join["name_join_comparison"]["lost_by_name_count"] == 1
    assert joined_csv.is_file()

    # Segurança: recusa link simbólico na entrada e nome de tabela com traversal.
    link_csv = tmp_path / "link.csv"
    link_csv.symlink_to(csv_v1)
    rc_link = cli_main([
        "estudo", "--home", str(home), "tabelas", "versionar",
        "--csv", str(link_csv), "--saida", str(out_tables), "--nome", "base_cli", "--json",
    ])
    assert rc_link == 1
    assert "link" in json.loads(capsys.readouterr().err)["erro"].lower()

    rc_trav = cli_main([
        "estudo", "--home", str(home), "tabelas", "versionar",
        "--csv", str(csv_v1), "--saida", str(out_tables), "--nome", "../escape", "--json",
    ])
    assert rc_trav == 1
    assert "inválido" in json.loads(capsys.readouterr().err)["erro"].lower()


def test_regression_detects_wildcard_attachment_and_kind_changes(tmp_path: Path):
    root = tmp_path / "tabelas_wild"
    # v1: unidade de tiofeno 2,5 + molécula de benzeno
    v1_raw = pd.DataFrame([
        {"polymer": "TiofenoUnit", "smiles": "[*:1]c1ccc([*:2])s1"},
        {"polymer": "BenzenoMol", "smiles": "c1ccccc1"},
    ])
    T.save_structure_table_version(root, "unidades", v1_raw)

    # Reescrita equivalente do mesmo tiofeno 2,5 continua unchanged.
    v2_equiv = pd.DataFrame([
        {"polymer": "TiofenoUnit", "smiles": "[*:1]c1sc([*:2])cc1"},
        {"polymer": "BenzenoMol", "smiles": "c1ccccc1"},
    ])
    res2 = T.save_structure_table_version(
        root, "unidades", v2_equiv, must_be_identical=["TiofenoUnit", "BenzenoMol"]
    )
    assert res2["regression"]["regression_ok"] is True
    assert sorted(res2["regression"]["unchanged"]) == ["BenzenoMol", "TiofenoUnit"]

    # Troca de pontos de ligação 2,5 → 2,4 (mesmo InChIKey do monômero N=1!) precisa falhar em must_be_identical.
    v3_24 = pd.DataFrame([
        {"polymer": "TiofenoUnit", "smiles": "[*:1]c1cc([*:2])cs1"},
        {"polymer": "BenzenoMol", "smiles": "c1ccccc1"},
    ])
    with pytest.raises(StructureRegressionError) as exc_24:
        T.save_structure_table_version(root, "unidades", v3_24, must_be_identical=["TiofenoUnit"])
    assert "template_smiles" in exc_24.value.report["changed"][0]["diffs"]
    assert not (root / "unidades" / "v3").exists()

    # Troca molecule ↔ repeat_unit (c1ccccc1 → [*:1]c1ccc([*:2])cc1) também precisa ser detectada.
    v3_kind = pd.DataFrame([
        {"polymer": "TiofenoUnit", "smiles": "[*:1]c1ccc([*:2])s1"},
        {"polymer": "BenzenoMol", "smiles": "[*:1]c1ccc([*:2])cc1"},
    ])
    with pytest.raises(StructureRegressionError) as exc_kind:
        T.save_structure_table_version(root, "unidades", v3_kind, must_be_identical=["BenzenoMol"])
    diffs = exc_kind.value.report["changed"][0]["diffs"]
    assert "structure_kind" in diffs and "template_smiles" in diffs


def test_compare_structure_versions_rejects_duplicates_and_malformed_ints(tmp_path: Path, capsys):
    ik_th = _ik("c1ccsc1")
    ik_bz = _ik("c1ccccc1")
    good = pd.DataFrame([
        {"polymer": "Tiofeno", "canonical_smiles": "c1ccsc1", "inchikey": ik_th, "formal_charge": 0, "radical_electrons": 0},
    ])

    # Nomes duplicados na tabela não podem ser descartados em silêncio.
    dup_name = pd.DataFrame([
        {"polymer": "Tiofeno", "canonical_smiles": "c1ccsc1", "inchikey": ik_th},
        {"polymer": "Tiofeno", "canonical_smiles": "c1ccccc1", "inchikey": ik_bz},
    ])
    with pytest.raises(ServiceError, match="duplicado"):
        T.compare_structure_versions(good, dup_name)

    # Nome vazio recusado.
    empty_name = pd.DataFrame([{"polymer": "", "canonical_smiles": "c1ccsc1", "inchikey": ik_th}])
    with pytest.raises(ServiceError, match="ausente"):
        T.compare_structure_versions(good, empty_name)

    # InChIKey duplicado recusado.
    dup_ik = pd.DataFrame([
        {"polymer": "A", "canonical_smiles": "c1ccsc1", "inchikey": ik_th},
        {"polymer": "B", "canonical_smiles": "c1ccsc1", "inchikey": ik_th},
    ])
    with pytest.raises(ServiceError, match="InChIKey duplicado"):
        T.compare_structure_versions(good, dup_ik)

    # formal_charge / radical_electrons malformados levantam ServiceError (e CLI retorna código 1 sem traceback).
    bad_int = pd.DataFrame([
        {"polymer": "Tiofeno", "canonical_smiles": "c1ccsc1", "inchikey": ik_th, "formal_charge": "bad", "radical_electrons": 0},
    ])
    with pytest.raises(ServiceError, match="formal_charge"):
        T.compare_structure_versions(good, bad_int)

    bad_inf = pd.DataFrame([
        {"polymer": "Tiofeno", "canonical_smiles": "c1ccsc1", "inchikey": ik_th, "formal_charge": 0, "radical_electrons": float("inf")},
    ])
    with pytest.raises(ServiceError, match="radical_electrons"):
        T.compare_structure_versions(good, bad_inf)

    p_good = tmp_path / "good.csv"
    p_bad = tmp_path / "bad.csv"
    good.to_csv(p_good, index=False)
    bad_int.to_csv(p_bad, index=False)
    rc = cli_main([
        "estudo", "--home", str(tmp_path / "home"), "tabelas", "comparar",
        "--anterior", str(p_good), "--atual", str(p_bad), "--json",
    ])
    assert rc == 1
    assert "formal_charge" in json.loads(capsys.readouterr().err)["erro"]

