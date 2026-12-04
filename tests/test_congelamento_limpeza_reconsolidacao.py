"""Testes sintéticos para limpeza auditada 2D, congelamento único, reconsolidação parcial,
tolerância nitro O···O e ocupação do LUMO sem valor impresso (Pedido 7, itens 3–5).

Apenas moléculas sintéticas genéricas e números inventados, sem nenhum dado científico real.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from polycalc.chem.connectivity import prune_nitro_oo_artifacts, smiles_skeleton, xyz_skeleton
from polycalc.chem.geometry_check import check_optimized_geometry
from polycalc.chem.identity import compute_identity
from polycalc.cli import main as cli_main
from polycalc.descriptors.cleaning import clean_descriptors_2d
from polycalc.parsers.geometry import read_xyz_block
from polycalc.parsers.xtb import extract_orbital_features
from polycalc.services.errors import ServiceError
from polycalc.services.freeze import FreezeNumericDiffError, freeze_dataset, reconcile_partial_batch

pytest.importorskip("rdkit")
from rdkit import Chem  # noqa: E402
from rdkit.Chem import AllChem  # noqa: E402


def _ik(smiles: str) -> str:
    res = compute_identity(smiles)
    assert res.status == "OK" and res.inchikey is not None
    return res.inchikey


def _write_xyz(symbols: list[str], coords: np.ndarray, title: str = "synthetic") -> str:
    body = "\n".join(f"{s:<2} {x:15.8f} {y:15.8f} {z:15.8f}" for s, (x, y, z) in zip(symbols, coords))
    return f"{len(symbols)}\n{title}\n{body}\n"


# =========================================================================== #
# Item 3 — Descritores 2D com limpeza auditada
# =========================================================================== #


def test_clean_descriptors_2d_drops_dedups_ranks_correlates_and_logs():
    df = pd.DataFrame({
        "inchikey": [_ik("c1ccsc1"), _ik("c1ccccc1"), _ik("C=C"), _ik("c1ccoc1")],
        "rdk_vazia": [np.nan, np.nan, np.nan, np.nan],
        "rdk_incompleta": [1.0, np.nan, 3.0, 4.0],
        "mordred_const": [5.0, 5.0, 5.0, 5.0],
        "mordred_MW": [84.0, 78.0, 28.0, 68.0],
        "rdk_MolWt": [84.0, 78.0, 28.0, 68.0],  # idêntica a mordred_MW: rdk_* vence pela regra fixa!
        "mordred_corr": [169.0, 157.0, 57.0, 137.0],  # 2 * rdk_MolWt + 1 (|r| = 1.0)
        "rdk_indep": [1.0, 4.0, 2.0, 5.0],
        "rdk_Ipc": [1.0e8, 2.0e7, 5.0e6, 8.0e7],  # escala extrema >= 1e6
    })

    res = clean_descriptors_2d(df, log_columns=["rdk_Ipc"])
    aud = res["audit"]
    assert aud["n_dropped_quality"] == 3
    assert aud["dropped_by_status"] == {"ALL_MISSING": 1, "HAS_MISSING": 1, "CONSTANT": 1}

    # Deduplicação determinística: rdk_MolWt fica, mordred_MW sai.
    assert aud["n_duplicates_dropped"] == 1
    assert aud["duplicates_dropped"][0]["kept"] == "rdk_MolWt"
    assert aud["duplicates_dropped"][0]["dropped"] == "mordred_MW"
    assert "rdk_MolWt" in res["retained_columns"] and "mordred_MW" not in res["retained_columns"]

    # Transformação logarítmica declarada aplicada e auditada.
    assert len(aud["extreme_scale_candidates"]) == 1
    assert len(aud["log_transforms"]) == 1
    assert aud["log_transforms"][0]["column"] == "rdk_Ipc"
    assert res["data"]["rdk_Ipc"].iloc[0] == pytest.approx(np.log1p(1.0e8), rel=1e-9)

    # Grupos correlacionados e posto da matriz (4 colunas retidas, mas mordred_corr = 2*rdk_MolWt+1 → posto <= 3).
    assert aud["matrix_rank"] == 3
    assert any(set(g["columns"]) >= {"rdk_MolWt", "mordred_corr"} for g in aud["correlated_groups"])
    json.dumps(aud, allow_nan=False)

    # Coluna inexistente em log_columns falha alto.
    with pytest.raises(ServiceError, match="log"):
        clean_descriptors_2d(df, log_columns=["rdk_nao_existe"])


# =========================================================================== #
# Item 4 — Congelamento único com SHA-256 e diff numérico
# =========================================================================== #


def test_freeze_dataset_lowest_energy_versions_sha256_and_numeric_diff_guard(tmp_path: Path):
    ik_th, ik_bz, ik_fu = _ik("c1ccsc1"), _ik("c1ccccc1"), _ik("c1ccoc1")
    desc_v1 = pd.DataFrame([
        {"inchikey": ik_th, "polymer": "Tiofeno", "rdk_MolWt": 84.0},
        {"inchikey": ik_bz, "polymer": "Benzeno", "rdk_MolWt": 78.0},
        {"inchikey": ik_fu, "polymer": "Furano", "rdk_MolWt": 68.0},
    ])
    # Tiofeno tem 2 candidatos quânticos: o de menor energia (-10.50 Eh) deve vencer.
    quantum = pd.DataFrame([
        {"inchikey": ik_th, "xtb_total_energy_Eh": -10.10, "xtb_hl_gap_eV": 4.90, "origin": "corte", "warnings": "w1"},
        {"inchikey": ik_th, "xtb_total_energy_Eh": -10.50, "xtb_hl_gap_eV": 5.10, "origin": "gerada", "warnings": ""},
        {"inchikey": ik_bz, "xtb_total_energy_Eh": -12.00, "xtb_hl_gap_eV": 6.50, "origin": "gerada", "warnings": ""},
        {"inchikey": ik_fu, "xtb_total_energy_Eh": -9.80, "xtb_hl_gap_eV": 5.40, "origin": "extensao", "warnings": "aviso_f"},
    ])

    root = tmp_path / "congelados"
    v1 = freeze_dataset(desc_v1, quantum, root, "ml_sintetico", energy_col="xtb_total_energy_Eh")
    assert v1["version"] == 1
    assert v1["n_rows"] == 3
    f1 = pd.read_csv(v1["csv"])
    th_row = f1.loc[f1["inchikey"] == ik_th].iloc[0]
    assert th_row["xtb_total_energy_Eh"] == pytest.approx(-10.50)
    assert th_row["xtb_hl_gap_eV"] == pytest.approx(5.10)
    assert th_row["energy_selection_rule"] == "menor_energia (xtb_total_energy_Eh)"
    assert int(th_row["n_energy_candidates"]) == 2
    prov1 = json.loads(Path(v1["column_provenance"]).read_text(encoding="utf-8"))
    assert prov1["rdk_MolWt"]["source"] == "2D"
    assert prov1["xtb_hl_gap_eV"]["source"] == "quantum"
    v1_bytes = Path(v1["csv"]).read_bytes()

    # v2 acrescenta uma coluna nova sem alterar nenhum número anterior: SHA-256 muda e diff numérico é vazio!
    desc_v2 = desc_v1.assign(rdk_Extra=[1.0, 2.0, 3.0])
    v2 = freeze_dataset(desc_v2, quantum, root, "ml_sintetico", energy_col="xtb_total_energy_Eh")
    assert v2["version"] == 2
    assert v2["sha256"] != v1["sha256"]
    assert v2["previous_sha256"] == v1["sha256"]
    assert v2["numeric_diff"]["n_changed_cells"] == 0
    assert v2["numeric_diff"]["changed_cells"] == []
    assert v2["numeric_diff"]["added_columns"] == ["rdk_Extra"]
    assert Path(v1["csv"]).read_bytes() == v1_bytes  # v1 preservada intacta

    # v3 alterando 1 número sem flag → falha alto e não cria v3!
    quantum_changed = quantum.copy()
    quantum_changed.loc[quantum_changed["inchikey"] == ik_bz, "xtb_hl_gap_eV"] = 6.80
    with pytest.raises(FreezeNumericDiffError) as exc_diff:
        freeze_dataset(desc_v2, quantum_changed, root, "ml_sintetico", energy_col="xtb_total_energy_Eh")
    assert not (root / "ml_sintetico" / "v3").exists()
    assert exc_diff.value.report["n_changed_cells"] == 1

    # Com allow_numeric_changes=True grava v3 registrando exatamente a célula alterada.
    v3 = freeze_dataset(
        desc_v2, quantum_changed, root, "ml_sintetico",
        energy_col="xtb_total_energy_Eh", allow_numeric_changes=True,
    )
    assert v3["version"] == 3
    assert v3["numeric_diff"]["n_changed_cells"] == 1


# =========================================================================== #
# Item 5 — Reconsolidação parcial, tolerância nitro O···O e ocupação LUMO
# =========================================================================== #


def test_reconcile_partial_batch_preserves_old_records_in_dedicated_folder(tmp_path: Path):
    ik_th, ik_bz, ik_fu = _ik("c1ccsc1"), _ik("c1ccccc1"), _ik("c1ccoc1")
    current = pd.DataFrame([
        {"inchikey": ik_th, "polymer": "Tiofeno", "xtb_hl_gap_eV": 4.80},
        {"inchikey": ik_bz, "polymer": "Benzeno", "xtb_hl_gap_eV": 6.50},
        {"inchikey": ik_fu, "polymer": "Furano", "xtb_hl_gap_eV": 5.40},
    ])
    refeitos = pd.DataFrame([
        {"inchikey": ik_th, "polymer": "Tiofeno", "xtb_hl_gap_eV": 5.15},
    ])

    res = reconcile_partial_batch(current, refeitos, tmp_path / "lotes", "lote_sintetico")
    assert res["version"] == 1
    assert res["replaced_keys"] == [ik_th]
    assert sorted(res["preserved_keys"]) == sorted([ik_bz, ik_fu])

    # Registros substituídos preservados em pasta própria.
    old_df = pd.read_csv(res["previous_replaced_csv"])
    assert len(old_df) == 1
    assert old_df.iloc[0]["inchikey"] == ik_th
    assert old_df.iloc[0]["xtb_hl_gap_eV"] == pytest.approx(4.80)

    # Lote reconsolidado atualiza só Tiofeno e mantém Benzeno e Furano intactos.
    cons_df = pd.read_csv(res["csv"])
    assert len(cons_df) == 3
    assert cons_df.loc[cons_df["inchikey"] == ik_th, "xtb_hl_gap_eV"].iloc[0] == pytest.approx(5.15)
    assert cons_df.loc[cons_df["inchikey"] == ik_bz, "xtb_hl_gap_eV"].iloc[0] == pytest.approx(6.50)
    assert cons_df.loc[cons_df["inchikey"] == ik_fu, "xtb_hl_gap_eV"].iloc[0] == pytest.approx(5.40)
    assert res["numeric_diff"]["n_changed_cells"] == 1
    assert res["numeric_diff"]["changed_cells"][0]["key"] == ik_th

    # Sistema desconhecido falha sem allow_new_systems.
    unknown_rep = pd.DataFrame([{"inchikey": _ik("C=C"), "polymer": "Etileno", "xtb_hl_gap_eV": 7.0}])
    with pytest.raises(ServiceError, match="não existem no lote atual"):
        reconcile_partial_batch(current, unknown_rep, tmp_path / "lotes", "lote_sintetico")


def test_graph_validation_tolerates_nitro_oo_artifact_without_hiding_real_breaks():
    smi_nitro = "[O-][N+](=O)c1ccccc1"
    mol = Chem.AddHs(Chem.MolFromSmiles(smi_nitro))
    params = AllChem.ETKDGv3()
    params.randomSeed = 42
    assert AllChem.EmbedMolecule(mol, params) == 0
    AllChem.UFFOptimizeMolecule(mol, maxIters=1000)

    xyz = Chem.MolToXYZBlock(mol)
    syms, raw_coords = read_xyz_block(xyz)
    coords = np.asarray(raw_coords, dtype=float)
    o_indices = [i for i, s in enumerate(syms) if s == "O"]
    assert len(o_indices) == 2
    o1, o2 = o_indices
    # Aproxima O1 e O2 para 1,55 Å para disparar ligação espúria O–O no DetermineConnectivity (artefato nitro).
    mid = 0.5 * (coords[o1] + coords[o2])
    vec = coords[o2] - coords[o1]
    u = vec / np.linalg.norm(vec)
    coords_oo = coords.copy()
    coords_oo[o1] = mid - 0.775 * u
    coords_oo[o2] = mid + 0.775 * u
    xyz_nitro_oo = _write_xyz(syms, coords_oo)

    # Sem tolerância o grafo diverge (prova que o artefato O–O foi formado); com tolerância passa limpo!
    want = smiles_skeleton(smi_nitro)
    assert xyz_skeleton(xyz_nitro_oo, tolerate_nitro_oo=False) != want
    assert xyz_skeleton(xyz_nitro_oo, tolerate_nitro_oo=True) == want
    rep = check_optimized_geometry(xyz_nitro_oo, smi_nitro)
    assert rep["graph_preserved"] is True
    assert rep["nitro_oo_tolerated"] is True

    # Quebra real (afastando N e os dois O do anel em 2,5 Å) continua falhando!
    coords_broken = coords.copy()
    n_idx = syms.index("N")
    for idx in (n_idx, o1, o2):
        coords_broken[idx] += np.array([0.0, 0.0, 2.5])
    rep_broken = check_optimized_geometry(_write_xyz(syms, coords_broken), smi_nitro)
    assert rep_broken["graph_preserved"] is False

    # Peróxido real (dimetilperóxido COOC) NÃO tem a ligação O–O removida.
    perox = Chem.AddHs(Chem.MolFromSmiles("COOC"))
    _, n_pruned = prune_nitro_oo_artifacts(perox)
    assert n_pruned == 0


def test_xtb_orbital_parser_reads_omitted_lumo_occupation_as_zero():
    text = """    * Orbital Energies and Occupations
   #    Occupation            Energy/Eh            Energy/eV
-------------------------------------------------------------
    19        2.0000           -0.3600000              -9.7961
    20        2.0000           -0.3100000              -8.4355 (HOMO)
    21                         -0.1100000              -2.9933 (LUMO)
    22                         -0.0500000              -1.3606
-------------------------------------------------------------
               HL-Gap            0.2000000 Eh           5.4423 eV
"""
    found = extract_orbital_features(text)
    assert found["HOMO_eV"] == pytest.approx(-8.4355)
    assert found["LUMO_eV"] == pytest.approx(-2.9933)
    assert found["_homo_occupation"] == pytest.approx(2.0)
    assert found["_lumo_occupation"] == pytest.approx(0.0)

    # Quando o LUMO traz ocupação explícita (fracionária), preserva o valor impresso.
    frac = text.replace("21                         -0.1100000", "21        0.0450           -0.1100000")
    found_frac = extract_orbital_features(frac)
    assert found_frac["_lumo_occupation"] == pytest.approx(0.045)


# =========================================================================== #
# CLI dos novos subcomandos
# =========================================================================== #


def test_cli_limpar_congelar_and_reconsolidar(tmp_path: Path, capsys):
    home = tmp_path / "home"
    ik_th, ik_bz, ik_fu = _ik("c1ccsc1"), _ik("c1ccccc1"), _ik("c1ccoc1")

    raw_2d = tmp_path / "raw2d.csv"
    pd.DataFrame({
        "inchikey": [ik_th, ik_bz, ik_fu],
        "polymer": ["Tiofeno", "Benzeno", "Furano"],
        "rdk_const": [1.0, 1.0, 1.0],
        "rdk_MolWt": [84.0, 78.0, 68.0],
        "mordred_MW": [84.0, 78.0, 68.0],
        "rdk_Ipc": [1.0e7, 2.0e7, 5.0e6],
    }).to_csv(raw_2d, index=False)

    clean_csv = tmp_path / "clean2d.csv"
    audit_json = tmp_path / "audit2d.json"
    rc_cln = cli_main([
        "estudo", "--home", str(home), "tabelas", "limpar-2d",
        "--csv", str(raw_2d), "--saida", str(clean_csv), "--relatorio", str(audit_json),
        "--log", "rdk_Ipc", "--json",
    ])
    assert rc_cln == 0
    doc_cln = json.loads(capsys.readouterr().out)
    assert doc_cln["auditoria"]["n_duplicates_dropped"] == 1
    assert clean_csv.is_file() and audit_json.is_file()

    q_csv = tmp_path / "q.csv"
    pd.DataFrame([
        {"inchikey": ik_th, "xtb_total_energy_Eh": -10.50, "xtb_hl_gap_eV": 5.10},
        {"inchikey": ik_bz, "xtb_total_energy_Eh": -12.00, "xtb_hl_gap_eV": 6.50},
        {"inchikey": ik_fu, "xtb_total_energy_Eh": -9.80, "xtb_hl_gap_eV": 5.40},
    ]).to_csv(q_csv, index=False)

    frz_root = tmp_path / "congelados"
    rc_frz = cli_main([
        "estudo", "--home", str(home), "tabelas", "congelar",
        "--descritores", str(clean_csv), "--quanticos", str(q_csv),
        "--saida", str(frz_root), "--nome", "ml_cli", "--coluna-energia", "xtb_total_energy_Eh", "--json",
    ])
    assert rc_frz == 0
    doc_frz = json.loads(capsys.readouterr().out)
    assert doc_frz["version"] == 1

    # Alterar um número sem --permitir-mudanca-numerica retorna código 1.
    q_mod = tmp_path / "q_mod.csv"
    pd.DataFrame([
        {"inchikey": ik_th, "xtb_total_energy_Eh": -10.50, "xtb_hl_gap_eV": 5.99},
        {"inchikey": ik_bz, "xtb_total_energy_Eh": -12.00, "xtb_hl_gap_eV": 6.50},
        {"inchikey": ik_fu, "xtb_total_energy_Eh": -9.80, "xtb_hl_gap_eV": 5.40},
    ]).to_csv(q_mod, index=False)
    rc_blk = cli_main([
        "estudo", "--home", str(home), "tabelas", "congelar",
        "--descritores", str(clean_csv), "--quanticos", str(q_mod),
        "--saida", str(frz_root), "--nome", "ml_cli", "--coluna-energia", "xtb_total_energy_Eh", "--json",
    ])
    assert rc_blk == 1
    assert "célula(s) numérica(s)" in json.loads(capsys.readouterr().err)["erro"]

    # Reconsolidação parcial via CLI
    ref_csv = tmp_path / "refeitos.csv"
    pd.DataFrame([
        {"inchikey": ik_th, "polymer": "Tiofeno", "rdk_MolWt": 84.0, "rdk_Ipc": float(np.log1p(1.0e7)),
         "xtb_total_energy_Eh": -10.60, "xtb_hl_gap_eV": 5.25},
    ]).to_csv(ref_csv, index=False)
    rec_root = tmp_path / "lotes"
    rc_rec = cli_main([
        "estudo", "--home", str(home), "tabelas", "reconsolidar",
        "--atual", doc_frz["csv"], "--refeitos", str(ref_csv),
        "--saida", str(rec_root), "--nome", "lote_cli", "--json",
    ])
    assert rc_rec == 0
    doc_rec = json.loads(capsys.readouterr().out)
    assert doc_rec["replaced_keys"] == [ik_th]
    assert Path(doc_rec["previous_replaced_csv"]).is_file()


def test_freeze_dataset_handles_duplicate_index_labels_and_empty_quantum(tmp_path: Path):
    ik_th, ik_bz = _ik("c1ccsc1"), _ik("c1ccccc1")
    desc = pd.DataFrame([
        {"inchikey": ik_th, "polymer": "Tiofeno", "rdk_MolWt": 84.0},
        {"inchikey": ik_bz, "polymer": "Benzeno", "rdk_MolWt": 78.0},
    ])
    # pd.concat sem ignore_index=True produz índices [0, 0, 0] repetidos.
    q1 = pd.DataFrame([{"inchikey": ik_th, "xtb_total_energy_Eh": -10.10, "xtb_hl_gap_eV": 4.90}])
    q2 = pd.DataFrame([{"inchikey": ik_th, "xtb_total_energy_Eh": -10.50, "xtb_hl_gap_eV": 5.10}])
    q3 = pd.DataFrame([{"inchikey": ik_bz, "xtb_total_energy_Eh": -12.00, "xtb_hl_gap_eV": 6.50}])
    q_dup_idx = pd.concat([q1, q2, q3])
    assert list(q_dup_idx.index) == [0, 0, 0]

    res = freeze_dataset(desc, q_dup_idx, tmp_path / "congelados", "dup_idx", energy_col="xtb_total_energy_Eh")
    df = pd.read_csv(res["csv"])
    assert len(df) == 2
    assert df.loc[df["inchikey"] == ik_th, "xtb_total_energy_Eh"].iloc[0] == pytest.approx(-10.50)

    # Tabela quântica vazia falha com mensagem clara.
    with pytest.raises(ServiceError, match="vazia"):
        freeze_dataset(desc, pd.DataFrame(columns=["inchikey", "xtb_total_energy_Eh"]), tmp_path / "congelados", "empty_q")


def test_reconcile_partial_batch_preserves_omitted_columns_and_relative_manifest_paths(tmp_path: Path):
    ik_th, ik_bz, ik_et = _ik("c1ccsc1"), _ik("c1ccccc1"), _ik("C=C")
    current = pd.DataFrame([
        {"inchikey": ik_th, "polymer": "Tiofeno", "rdk_MolWt": 84.0, "xtb_hl_gap_eV": 4.80},
        {"inchikey": ik_bz, "polymer": "Benzeno", "rdk_MolWt": 78.0, "xtb_hl_gap_eV": 6.50},
    ])
    # Refeito traz apenas a chave e a coluna quântica atualizada (omitindo polymer e rdk_MolWt).
    partial_rep = pd.DataFrame([
        {"inchikey": ik_th, "xtb_hl_gap_eV": 5.15},
    ])
    res = reconcile_partial_batch(current, partial_rep, tmp_path / "lotes", "parcial_cols")
    cons = pd.read_csv(res["csv"])
    row_th = cons.loc[cons["inchikey"] == ik_th].iloc[0]
    assert row_th["polymer"] == "Tiofeno"
    assert row_th["rdk_MolWt"] == pytest.approx(84.0)
    assert row_th["xtb_hl_gap_eV"] == pytest.approx(5.15)

    # manifest.json grava caminhos relativos (portabilidade/privacidade).
    manifest = json.loads(Path(res["manifest"]).read_text(encoding="utf-8"))
    assert manifest["previous_records_dir"] == "substituted_previous"
    assert manifest["previous_replaced_csv"] == "substituted_previous/replaced_rows.csv"

    # Sistema novo omitindo colunas existentes no lote atual é recusado mesmo com allow_new_systems=True.
    incomplete_new = pd.DataFrame([{"inchikey": ik_et, "xtb_hl_gap_eV": 7.0}])
    with pytest.raises(ServiceError, match="omitem colunas"):
        reconcile_partial_batch(current, incomplete_new, tmp_path / "lotes", "parcial_cols", allow_new_systems=True)

