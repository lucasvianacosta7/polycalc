"""Comparação que junta função de onda de simetria quebrada com outro tipo avisa (pedido 0820, A3).

Registros e cálculos sintéticos: nomes genéricos, valores redondos inventados.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from polycalc.parsers.orca import BROKEN_SYMMETRY, CLOSED_SHELL, UNRESTRICTED
from polycalc.services import analysis
from polycalc.services import wavefunction as W

from .test_analysis import rec


def wf(record: dict, kind: str | None) -> dict:
    return {**record, "wavefunction": kind}


def test_kind_of_reads_the_parser_field_then_the_stability_record():
    assert W.kind_of({"wavefunction": CLOSED_SHELL}) == CLOSED_SHELL
    assert W.kind_of({"scf_stability": {"final_wavefunction": BROKEN_SYMMETRY}}) == BROKEN_SYMMETRY
    assert W.kind_of({}) is None and W.kind_of(None) is None and W.kind_of({"wavefunction": 3}) is None


@pytest.mark.parametrize(("kinds", "mixed"), [
    ([BROKEN_SYMMETRY, CLOSED_SHELL], True),
    ([BROKEN_SYMMETRY, None], True),  # tipo não registrado pode ser camada fechada
    ([BROKEN_SYMMETRY, UNRESTRICTED], True),
    ([BROKEN_SYMMETRY, BROKEN_SYMMETRY], False),
    ([CLOSED_SHELL, UNRESTRICTED, None], False),  # sem simetria quebrada, nada a avisar
    ([], False),
])
def test_mixes_broken_symmetry(kinds, mixed):
    assert W.mixes_broken_symmetry(kinds) is mixed


def test_note_names_the_broken_runs_and_the_other_kinds():
    note = W.mixed_note([("P1", BROKEN_SYMMETRY), ("P2", CLOSED_SHELL), ("P3", None)])
    assert note.startswith("Mistura tipos de função de onda: P1 vem de função irrestrita com simetria quebrada "
                           "(singleto cujos elétrons α e β ocupam orbitais diferentes); os outros resultados são de "
                           f"{CLOSED_SHELL} ou sem tipo registrado.")
    one = W.mixed_note([("P1", BROKEN_SYMMETRY), ("P2", BROKEN_SYMMETRY), ("Q", "irrestrita")])
    assert "P1 e P2 vêm de função" in one and "o outro resultado é de função irrestrita." in one
    many = W.mixed_note([(f"P{k}", BROKEN_SYMMETRY) for k in range(7)] + [("Q", CLOSED_SHELL)])
    assert "P0, P1, P2, P3, P4 e mais 2" in many
    assert W.mixed_note([("P1", CLOSED_SHELL), ("P2", CLOSED_SHELL)]) is None


RECORDS = [
    wf(rec("P1", 2, "B", homo=-5.0, lumo=-2.0, gap=3.0), BROKEN_SYMMETRY),
    wf(rec("P2", 2, "B", homo=-5.2, lumo=-2.1, gap=3.1), CLOSED_SHELL),
    wf(rec("P3", 2, "B", homo=-5.4, lumo=-2.2, gap=3.2), CLOSED_SHELL),
    wf(rec("P1", 2, "A", homo=-4.0, lumo=-1.0, gap=3.0), CLOSED_SHELL),
    wf(rec("P2", 2, "A", homo=-4.1, lumo=-1.1, gap=3.0), CLOSED_SHELL),
    wf(rec("P3", 2, "A", homo=-4.2, lumo=-1.2, gap=3.0), CLOSED_SHELL),
    wf(rec("P1", 3, "B", gap=2.8), BROKEN_SYMMETRY),
    wf(rec("P1", 4, "B", gap=2.7), CLOSED_SHELL),
]


def test_levels_parity_versus_and_convergence_warn_when_mixed():
    levels = analysis.levels(RECORDS, {}, n_units=2)
    assert "P1 (B)" in levels["wavefunction_note"]
    parity = analysis.parity(RECORDS, "gap", "A", "B", n_units=2)
    assert "P1 (B)" in parity["wavefunction_note"]
    exp = {p: {"Eg_eV": {"mean": 3.0, "std": 0.0, "n": 1}} for p in ("P1", "P2", "P3")}
    assert "P1 (B)" in analysis.versus_experimental(RECORDS, exp, "gap", "Eg_eV", n_units=2)["wavefunction_note"]
    conv = analysis.convergence(RECORDS, "gap", "B")
    assert "P1 N=2 (B) e P1 N=3 (B)" in conv["wavefunction_note"]


def test_no_note_when_the_compared_runs_share_one_kind():
    only_a = analysis.convergence(RECORDS, "gap", "A")
    assert only_a["wavefunction_note"] is None
    # A paridade só usa os pontos que existem nos dois protocolos: sem P1 em B, não há mistura.
    without_p1 = [r for r in RECORDS if not (r["polymer"] == "P1" and r["label"] == "B")]
    assert analysis.parity(without_p1, "gap", "A", "B", n_units=2)["wavefunction_note"] is None
    assert analysis.levels(RECORDS, {}, n_units=2, variant="outra")["wavefunction_note"] is None


def test_runs_left_out_of_the_comparison_do_not_trigger_the_note():
    """Execução sem o valor pedido não entra na conta nem no aviso."""
    records = [wf(rec("P1", 2, "B", homo=-5.0), BROKEN_SYMMETRY), wf(rec("P2", 2, "B", gap=3.0), CLOSED_SHELL),
               wf(rec("P3", 2, "B", gap=3.1), CLOSED_SHELL)]
    assert analysis.convergence(records, "gap", "B")["wavefunction_note"] is None


def _dataset(tmp_path: Path, kinds: dict[int, str | None]) -> tuple[dict, list[dict]]:
    """Projeto sintético com um cálculo DFT por N e o tipo de função de onda dado; devolve o dataset e o collect."""
    pytest.importorskip("rdkit")
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.parsers.common import ParseResult
    from polycalc.services import calculations as C
    from polycalc.services import datasets as D
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        proj = S.create_project(s, {"name": "Misto", "code": "MX1"})
        mon = S.create_monomer(s, proj, name="Unidade", smiles="[*:1]c1ccc([*:2])s1", variant="full")
        oligs = {o.n_units: o for o in S.generate_oligomers(s, mon.templates[0], sorted(kinds))}
        for n, kind in kinds.items():
            pr = ParseResult(module="dft")
            pr.add("HOMO_eV", -5.0 - n / 10, "eV")
            pr.metadata = {"wavefunction": kind} if kind else {}
            C.store_parse_result(s, settings, oligs[n], pr, file_roles={}, parameters={},
                                 software={"name": "orca", "version": "0"}, source_dir=None, copy_files=False,
                                 job_uid=None, mode="imported")
        built = D.build_dataset(s, proj.uid, {"mode": "oligomer", "modules": [{"module": "dft"}]})
        return built, analysis.collect(s, proj)


def test_dataset_and_collect_mark_mixed_wavefunctions(tmp_path: Path):
    built, records = _dataset(tmp_path, {1: CLOSED_SHELL, 2: BROKEN_SYMMETRY, 3: None})
    assert any("simetria quebrada" in w for w in built["report"]["warnings"])
    col = next(c for c in built["data"].columns if c.endswith("funcao_de_onda"))
    assert sorted(built["data"][col].fillna("—")) == sorted([CLOSED_SHELL, BROKEN_SYMMETRY, "—"])
    assert sorted(built["provenance"]["wavefunction"].fillna("—")) == sorted([CLOSED_SHELL, BROKEN_SYMMETRY, "—"])
    assert sorted(((r["n_units"], r["wavefunction"]) for r in records), key=str) == sorted(
        [(1, CLOSED_SHELL), (2, BROKEN_SYMMETRY), (3, None)], key=str)


def test_dataset_without_broken_symmetry_has_no_column_and_no_warning(tmp_path: Path):
    built, _ = _dataset(tmp_path, {1: CLOSED_SHELL, 2: CLOSED_SHELL})
    assert not any("simetria quebrada" in w for w in built["report"]["warnings"])
    assert not any(c.endswith("funcao_de_onda") for c in [*built["data"].columns, *built["columns"]["column"]])
    assert list(built["provenance"]["wavefunction"]) == [CLOSED_SHELL, CLOSED_SHELL]
