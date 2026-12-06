"""Valor final, não intermediário, e folga até o limite nas checagens de aceite.

- TD-DFT (ORCA): com várias tabelas de absorção no arquivo, vale a última (a do resultado final), e não a de um passo
  intermediário nem uma tabela de outro tipo com título parecido.
- Checagens que comparam um valor com um limite devolvem também a folga até o limite (positiva = sobra; negativa =
  quanto passou), e não só passa ou falha.

Só dados sintéticos: saída fictícia com números redondos e geometrias montadas no próprio teste.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from polycalc.chem import geometry_check as GC
from polycalc.parsers.orca import parse_absorption_table, parse_orca_tddft
from polycalc.services import series_consistency as SC

RULE = "-" * 78
TITLE = "         ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS"
VELOCITY = "         ABSORPTION SPECTRUM VIA TRANSITION VELOCITY DIPOLE MOMENTS"
SOC_TITLE = "         SPIN ORBIT CORRECTED ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS"


def _table(title: str, energies_eV: list[float], f_osc: list[float]) -> str:
    rows = [f"  0-1A  ->  {i}-1A    {e:.6f}   {e * 8065.544:9.1f}   {1239.841984 / e:7.1f}   {f:.9f}   0.1   0.1   0.0   0.0"
            for i, (e, f) in enumerate(zip(energies_eV, f_osc), start=1)]
    return "\n".join([RULE, title, RULE, "     Transition      Energy     Energy  Wavelength fosc(D2)", RULE, *rows, ""])


def _davidson_iterations() -> str:
    # Cabeçalho e linhas de iteração do solver iterativo (sem tabela de absorção): nunca podem virar estados.
    lines = ["         *** DAVIDSON ITERATIONS ***"]
    for it in (1, 2, 3):
        lines.append(f"   iter:  {it}   E(1) = {0.10 + 0.01 * it:.6f} au   max residual = {10.0 ** -it:.1e}")
        lines.append("    5a ->   6a  :     0.980000 (c= -0.98995)")
    lines.append("   *** CONVERGENCE OF RESIDUAL NORM REACHED ***")
    return "\n".join(lines) + "\n"


def _orca_output(*blocks: str) -> str:
    head = "                                 * O   R   C   A *\n                 Program Version 6.1.0 -  RELEASE  -\n"
    return head + "\n".join(blocks) + "\n                             ****ORCA TERMINATED NORMALLY****\n"


def test_tddft_reads_the_final_absorption_table(tmp_path: Path):
    text = _orca_output(
        _davidson_iterations(),
        _table(TITLE, [3.00, 3.40], [0.50, 0.10]),  # passo intermediário (ex.: ciclo 1 de otimização)
        VELOCITY,
        _davidson_iterations(),
        _table(TITLE, [2.50, 2.90], [0.80, 0.20]),  # resultado final
        VELOCITY,
        _table(SOC_TITLE, [2.45, 2.85], [0.70, 0.30]),  # outro tipo de tabela, mesmo texto no meio do título
    )
    out = tmp_path / "td.out"
    out.write_text(text, encoding="utf-8")
    result = parse_orca_tddft(out)
    assert result.errors == []
    assert [s["energy_eV"] for s in result.states] == [2.50, 2.90]
    assert [s["oscillator_strength"] for s in result.states] == [0.80, 0.20]
    assert [s["state"] for s in result.states] == [1, 2]


def test_tddft_next_table_without_velocity_block_does_not_leak():
    # Tabela final seguida direto da de spin-órbita, sem o bloco de velocidade no meio: só os 2 estados da final.
    text = _orca_output(
        _davidson_iterations(),
        _table(TITLE, [2.50, 2.90], [0.80, 0.20]),
        _table(SOC_TITLE, [2.45, 2.85], [0.70, 0.30]),
    )
    states = parse_absorption_table(text)
    assert [s["energy_eV"] for s in states] == [2.50, 2.90]
    assert [s["oscillator_strength"] for s in states] == [0.80, 0.20]
    # Qualquer outro título de espectro também fecha a seção (ex.: dicroísmo circular).
    cd = _orca_output(_table(TITLE, [2.50], [0.80]), _table("         CD SPECTRUM", [2.40], [0.10]))
    assert [s["energy_eV"] for s in parse_absorption_table(cd)] == [2.50]


def test_tddft_single_table_is_unchanged():
    text = _orca_output(_davidson_iterations(), _table(TITLE, [2.20, 2.60, 3.10], [0.40, 0.00, 0.90]), VELOCITY)
    states = parse_absorption_table(text)
    assert [s["energy_eV"] for s in states] == [2.20, 2.60, 3.10]
    assert parse_absorption_table(_orca_output(_davidson_iterations())) == []


def test_series_checks_report_margin_to_the_limit():
    # Salto de energia por unidade: limite 5 kcal/mol; a folga é limite − salto (zero ou negativa quando alerta).
    series = [{"n": 1, "value": -10.0000}, {"n": 2, "value": -19.5000},
              {"n": 3, "value": -28.9800}, {"n": 4, "value": -38.5000}]
    res = SC.check_energy_increments(series, max_jump_kcal_mol=5.0, unit="Eh")
    assert res["alerts"]
    for a in res["alerts"]:
        assert a["margin_kcal_mol"] == pytest.approx(a["threshold_kcal_mol"] - a["jump_kcal_mol"], abs=0.011)
        assert a["margin_kcal_mol"] <= 0

    # Tendência em 1/n: reta 2 + 3/N com +0,35 em N=3; limite 0,15 → folga 0,15 − 0,35 = −0,20.
    broken = [{"n": 1, "value": 5.00}, {"n": 2, "value": 3.50}, {"n": 3, "value": 3.35}, {"n": 4, "value": 2.75}]
    out = SC.check_inverse_n_trend(broken, max_residual=0.15)
    assert out["outliers"][0]["margin"] == pytest.approx(-0.20, abs=1e-4)
    # Três pontos (caminho OLS): a folga também vem no ponto sinalizado.
    three = SC.check_inverse_n_trend(broken[:3], max_residual=0.01)
    for o in three["outliers"]:
        assert o["margin"] == pytest.approx(0.01 - abs(o["residual"]), abs=1e-6)


def test_geometry_checks_report_margin_to_the_limit():
    # Contato curto H···H: dois H a 1,50 Å e distância topológica 5; mínimo 1,8 Å → folga 1,50 − 1,80 = −0,30.
    symbols = ["H", "H"]
    coords = np.array([[0.0, 0.0, 0.0], [1.50, 0.0, 0.0]])
    topo = np.array([[0.0, 5.0], [5.0, 0.0]])
    contacts = GC.check_short_contacts(symbols, coords, topo)
    assert len(contacts) == 1
    assert contacts[0]["margin_A"] == pytest.approx(-0.30, abs=1e-3)

    # Ligação intra-anel entre vizinhos: 1,40 × 1,48 Å, limite 0,05 → folga 0,05 − 0,08 = −0,03.
    def bonds(length: float) -> list[dict]:
        return [{"bond_class": "C-C", "ring": "anel 1", "elements": ["C", "C"], "atoms": [0, 1], "length_A": length}]

    alerts = GC.compare_series_ring_bonds([{"n_units": 1, "ring_bonds": bonds(1.40)},
                                           {"n_units": 2, "ring_bonds": bonds(1.48)}], max_delta_A=0.05)
    assert len(alerts) == 1
    assert alerts[0]["margin_A"] == pytest.approx(-0.03, abs=1e-4)


def test_ring_planarity_reports_margin_for_passing_and_failing_rings():
    pytest.importorskip("rdkit")
    from rdkit import Chem
    from rdkit.Chem import AllChem

    smi = "c1ccsc1"  # tiofeno genérico
    mol = Chem.AddHs(Chem.MolFromSmiles(smi))
    assert AllChem.EmbedMolecule(mol, randomSeed=7) == 0
    AllChem.MMFFOptimizeMolecule(mol)
    flat = GC.check_optimized_geometry(Chem.MolToXYZBlock(mol), smi)
    ring = flat["ring_planarity"][0]
    assert ring["ok"] is True and ring["margin_A"] > 0
    assert ring["margin_A"] == pytest.approx(ring["threshold_A"] - ring["max_out_of_plane_A"], abs=2e-4)

    # Tira o enxofre do plano: o anel falha e a folga fica negativa.
    conf = mol.GetConformer()
    pos = np.array(conf.GetPositions())
    ring_idx = [a.GetIdx() for a in mol.GetAtoms() if a.GetIsAromatic()]
    _, _, vh = np.linalg.svd(pos[ring_idx] - pos[ring_idx].mean(axis=0))
    s_idx = next(a.GetIdx() for a in mol.GetAtoms() if a.GetSymbol() == "S")
    pos[s_idx] += 0.40 * vh[-1]
    for i, p in enumerate(pos):
        conf.SetAtomPosition(i, p.tolist())
    bent = GC.check_optimized_geometry(Chem.MolToXYZBlock(mol), smi)
    bad = bent["nonplanar_rings"][0]
    assert bad["ok"] is False and bad["margin_A"] < 0
    assert bad["margin_A"] == pytest.approx(bad["threshold_A"] - bad["max_out_of_plane_A"], abs=2e-4)
