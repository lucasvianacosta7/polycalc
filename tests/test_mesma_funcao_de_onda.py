"""Pedido 1616 (adendo 3): partida do SCF (do zero ou orbitais lidos) e conferência "mesma função de onda".

Tudo aqui é inventado: saídas mínimas no formato do ORCA, com energias e orbitais arbitrários e palavras-chave
fictícias (``OpcaoX``), sem método, base ou sistema real."""

from __future__ import annotations

import csv
import math
from types import SimpleNamespace

import pytest

from polycalc import cli
from polycalc.parsers import orca
from polycalc.pipeline import gates
from polycalc.pipeline import wavefunction_match as WM
from polycalc.services import provenance as PROV

ORBS = [(2.0, -0.612345), (2.0, -0.401234), (0.0, 0.051234), (0.0, 0.212345)]


def _table(orbs, shift_eV=0.0):
    rows = ["  NO   OCC          E(Eh)            E(eV) "]
    for i, (occ, e) in enumerate(orbs):
        ev = e * 27.211386245988 + shift_eV
        rows.append(f"  {i:>2}   {occ:.4f}     {ev / 27.211386245988:12.6f}    {ev:12.4f} ")
    return rows


def out(*, guess="MODEL POTENTIAL", read_line=False, autostart=False, keywords="! OpcaoX", energy=-100.1234567,
        orbs=ORBS, shift_eV=0.0, unrestricted=False, beta_shift_eV=0.0, stability=False, terminated=True,
        scf_failed=False, scf_done=True):
    """Saída sintética do ORCA. ``guess=None``: sem o bloco INITIAL GUESS (só o eco da entrada diz algo)."""
    lines = ["                                 * O   R   C   A *", "", "INPUT FILE", "=" * 40,
             f"|  1> {keywords}"]
    n = 2
    if stability:
        lines.append(f"|  {n}> %scf STABPerform true end")
        n += 1
    lines += [f"|  {n}> * xyz 0 1", f"|  {n + 1}> X 0.0 0.0 0.0", f"|  {n + 2}> *", "****END OF INPUT****", ""]
    if autostart:
        lines += ["Checking for AutoStart:", "The File: anterior.gbw exists", "     => Guess is set to MORead",
                  "     ... now leaving AutoStart", ""]
    if guess is not None:
        lines += ["-" * 30, f"INITIAL GUESS: {guess}", "-" * 30]
        if read_line:
            lines.append("Guess MOs are being read from file: anterior.gbw")
        lines.append("")
    lines += ["--------------", "SCF ITERATIONS", "--------------", "ITER       Energy", ""]
    if scf_failed:
        lines += ["", "SCF NOT CONVERGED AFTER 125 CYCLES", ""]
    if scf_done:
        lines += ["----------------", "TOTAL SCF ENERGY", "----------------", "",
                  f"Total Energy       :   {energy:.8f} Eh     {energy * 27.211386245988:.5f} eV", "",
                  "----------------", "ORBITAL ENERGIES", "----------------"]
        if unrestricted:
            lines += ["                 SPIN UP ORBITALS", *_table(orbs, shift_eV), "",
                      "                 SPIN DOWN ORBITALS", *_table(orbs, shift_eV + beta_shift_eV), ""]
        else:
            lines += ["", *_table(orbs, shift_eV), ""]
    if stability:
        lines += ["WAVEFUNCTION STABILITY ANALYSIS", "  E(  0) =   0.0123 Eh", "Wavefunction is stable", ""]
    if terminated:
        lines.append("                             ****ORCA TERMINATED NORMALLY****")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- item 1: partida do SCF


def test_scf_from_scratch_keeps_the_guess_literal():
    rec = orca.scf_start(out(guess="MODEL POTENTIAL"))
    assert rec == {"origin": orca.SCF_FROM_SCRATCH, "guess": "MODEL POTENTIAL", "autostart": False}
    assert orca.scf_start_label(rec) == "do zero (MODEL POTENTIAL)"


def test_moread_header_or_read_line_means_read_orbitals():
    rec = orca.scf_start(out(guess="MOREAD", read_line=True, keywords="! OpcaoX MORead"))
    assert rec is not None and rec["origin"] == orca.SCF_READ_ORBITALS and not rec["autostart"]
    assert orca.scf_start_label(rec) == "orbitais lidos (MOREAD)"


def test_autostart_is_read_orbitals_and_flagged():
    rec = orca.scf_start(out(guess="MOREAD", autostart=True))
    assert rec == {"origin": orca.SCF_READ_ORBITALS, "guess": "MOREAD", "autostart": True}
    assert orca.scf_start_label(rec) == "orbitais lidos (MOREAD, AutoStart)"


def test_only_the_first_scf_counts():
    """Numa otimização, o 2º ciclo lê os orbitais do 1º: a partida é a do primeiro SCF."""
    text = out(guess="MODEL POTENTIAL") + out(guess="MOREAD", read_line=True)
    assert orca.scf_start(text)["origin"] == orca.SCF_FROM_SCRATCH   # type: ignore[index]


def test_input_echo_is_the_fallback_and_comments_do_not_count():
    with_moread = out(guess=None, keywords="! OpcaoX MORead")
    assert orca.scf_start(with_moread, orca.extract_input_echo(with_moread)) == {
        "origin": orca.SCF_READ_ORBITALS, "guess": "MORead (pedido na entrada)", "autostart": False}
    moinp = out(guess=None, keywords='%moinp "anterior.gbw"')
    assert orca.scf_start(moinp, orca.extract_input_echo(moinp))["origin"] == orca.SCF_READ_ORBITALS  # type: ignore[index]
    comment = out(guess=None, keywords="! OpcaoX # MORead na próxima")
    assert orca.scf_start(comment, orca.extract_input_echo(comment)) is None
    assert orca.scf_start(out(guess=None)) is None
    assert orca.scf_start_label(None) is None and orca.scf_start_label({"origin": "<b>x</b>"}) is None


def test_start_goes_to_gate_metadata_and_provenance(tmp_path):
    path = tmp_path / "dft.out"
    path.write_text(out(guess="MOREAD", read_line=True))
    _, checks = gates.gate_scf(path.read_text())
    assert checks["scf_start"] == "orbitais lidos (MOREAD)"
    result = orca.parse_orca_dft(path)
    assert result.metadata["scf_start"]["origin"] == orca.SCF_READ_ORBITALS
    _, checks = gates.gate_scf(out(guess=None))
    assert "scf_start" not in checks                     # sem dado, o check não aparece (como ``wavefunction``)
    assert PROV.start_of_scf(result.metadata) == "orbitais lidos (MOREAD)"
    tddft = orca.parse_orca_tddft(path)                  # o cálculo de estados excitados, alvo do adendo
    assert tddft.metadata["scf_start"]["origin"] == orca.SCF_READ_ORBITALS
    prov = PROV.run_provenance(SimpleNamespace(polycalc_version="9.9.9", software={"name": "orca", "version": "x"},
                                               parameters={}, run_metadata=result.metadata))
    assert prov["scf_start"] == "orbitais lidos (MOREAD)"
    assert "scf_start" in PROV.FIELDS
    assert PROV.start_of_scf({"scf_start": "texto"}) is None and PROV.start_of_scf(None) is None


# ---------------------------------------------------------------- itens 2 e 3: comparação


def run(**kw):
    return WM.parse_run(out(**kw), kw.pop("file", "x.out"))


def test_same_wavefunction_within_both_tolerances():
    cmp = WM.compare(run(), run(energy=-100.1234567 + 2e-6, shift_eV=3e-4), tol_E_Eh=1e-5, tol_orb_eV=1e-3)
    assert cmp["same"] is True and cmp["reason"] is None
    assert cmp["dE_Eh"] == pytest.approx(2e-6, abs=1e-9)
    assert cmp["max_dOrb_eV"] == pytest.approx(3e-4, abs=1e-4)


def test_energy_tolerance_accommodates_a_restart_but_not_more():
    ref, restarted = run(), run(energy=-100.1234567 + 4e-5)
    assert WM.compare(ref, restarted, tol_E_Eh=1e-4, tol_orb_eV=1e-3)["same"] is True
    cmp = WM.compare(ref, restarted, tol_E_Eh=1e-5, tol_orb_eV=1e-3)
    assert cmp["same"] is False and "energia SCF" in cmp["reason"]
    assert WM.compare(ref, run(energy=-100.1234567 + 9e-6), tol_E_Eh=1e-5, tol_orb_eV=1e-3)["same"] is True


def test_orbital_energies_separate_solutions_with_close_total_energy():
    other = run(orbs=[(2.0, -0.612345), (2.0, -0.391234), (0.0, 0.041234), (0.0, 0.212345)])
    cmp = WM.compare(run(), other, tol_E_Eh=1e-5, tol_orb_eV=1e-3)
    assert cmp["same"] is False and "energia orbital" in cmp["reason"] and cmp["dE_Eh"] == 0.0


@pytest.mark.parametrize("other, reason", [
    (dict(unrestricted=True, orbs=[(1.0, -0.6), (1.0, -0.4), (0.0, 0.05), (0.0, 0.2)]), "restrita e a outra irrestrita"),
    (dict(orbs=ORBS[:3]), "número de orbitais"),
    (dict(orbs=[(2.0, -0.612345), (0.0, -0.401234), (2.0, 0.051234), (0.0, 0.212345)]), "ocupação"),
])
def test_structural_differences_are_different(other, reason):
    cmp = WM.compare(run(), run(**other), tol_E_Eh=1.0, tol_orb_eV=10.0)
    assert cmp["same"] is False and reason in cmp["reason"]


def test_unusable_runs_give_no_decision():
    for bad, why in ((dict(scf_failed=True), "não convergiu"), (dict(scf_done=False), "sem energia")):
        cmp = WM.compare(run(), run(**bad), tol_E_Eh=1e-5, tol_orb_eV=1e-3)
        assert cmp["same"] is None and why in cmp["reason"]


@pytest.mark.parametrize("tol_e, tol_o", [(None, 1e-3), (1e-5, None), (-1e-6, 1e-3), (math.nan, 1e-3),
                                          (1e-5, math.inf), (2.0, 1e-3), (1e-5, 11.0), (True, 1e-3)])
def test_tolerances_are_required_and_bounded(tol_e, tol_o):
    with pytest.raises(WM.WavefunctionMatchError):
        WM.check_tolerances(tol_e, tol_o)


# ---------------------------------------------------------------- busca na cadeia


@pytest.fixture
def chain(tmp_path):
    root = tmp_path / "cadeia"
    for sub in ("a_estabilidade", "b_zero_interrompida", "c_excitados"):
        (root / sub).mkdir(parents=True)
    # teste de estabilidade que leu orbitais (pode ter herdado outra solução): mesma energia, orbitais deslocados
    (root / "a_estabilidade" / "estab.out").write_text(out(guess="MOREAD", read_line=True, stability=True,
                                                           shift_eV=0.05))
    # partiu do zero e foi interrompida depois do SCF (sem terminação normal): é a referência preferida
    (root / "b_zero_interrompida" / "parcial.out").write_text(out(terminated=False, energy=-100.1234567 + 3e-6))
    (root / "b_zero_interrompida" / "sem_scf.out").write_text(out(scf_failed=True))
    # outra molécula na mesma pasta, do zero e com estabilidade, vem antes pelo caminho: não pode virar referência
    (root / "0_outra.out").write_text(out(orbs=ORBS[:3], stability=True))
    target = root / "c_excitados" / "excitados.out"
    target.write_text(out(guess="MOREAD", read_line=True))
    return target, root


def test_reference_is_the_run_from_scratch_even_if_interrupted(chain):
    target, root = chain
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    assert res["referencia"] == "b_zero_interrompida/parcial.out" and res["mesma"] is True and res["nota"] is None
    assert res["alvo_partida_scf"] == "orbitais lidos (MOREAD)"
    by = {r["arquivo"]: r for r in res["rows"]}
    assert res["rows"][0]["arquivo"] == "b_zero_interrompida/parcial.out" and by[res["referencia"]]["referencia"]
    assert by["b_zero_interrompida/parcial.out"]["terminou_normalmente"] is False
    assert by["a_estabilidade/estab.out"]["resultado"] == WM.DIFFERENT     # aparece, mas não decide
    assert by["a_estabilidade/estab.out"]["teste_estabilidade"] is True
    assert by["b_zero_interrompida/sem_scf.out"]["resultado"] == WM.UNDECIDED
    assert by["0_outra.out"]["resultado"] == WM.DIFFERENT and "número de orbitais" in by["0_outra.out"]["motivo"]
    assert "c_excitados/excitados.out" not in by
    assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_without_a_run_from_scratch_the_reference_is_flagged(chain):
    target, root = chain
    (root / "b_zero_interrompida" / "parcial.out").unlink()
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    assert res["referencia"] == "a_estabilidade/estab.out" and res["mesma"] is False
    assert "nenhuma execução da pasta compatível com o alvo partiu do zero" in res["nota"]
    for p in root.rglob("*.out"):
        if p != target and p.name != "0_outra.out":
            p.unlink()
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    assert res["referencia"] == "0_outra.out" and res["mesma"] is None        # sem comparação possível
    assert "mesmo número de orbitais" in res["nota"] and "sem decisão" in res["nota"]
    assert cli.main(["mesma-funcao-de-onda", str(target), str(root), "--tol-E-Eh", "1e-5", "--tol-orb-eV",
                     "1e-3"]) == 2


def test_from_scratch_with_stability_test_comes_first(tmp_path):
    root = tmp_path / "c"
    root.mkdir()
    (root / "a.out").write_text(out())
    (root / "b.out").write_text(out(stability=True))
    (root / "c.out").write_text(out(guess=None))                           # partida não registrada
    target = tmp_path / "alvo.out"
    target.write_text(out())
    assert WM.scan_chain(target, root, 1e-5, 1e-3)["referencia"] == "b.out"
    (root / "a.out").unlink()
    (root / "b.out").unlink()
    assert WM.scan_chain(target, root, 1e-5, 1e-3)["referencia"] == "c.out"


def test_unregistered_start_comes_before_read_orbitals(tmp_path):
    root = tmp_path / "c"
    root.mkdir()
    (root / "a_lidos.out").write_text(out(guess="MOREAD", read_line=True))
    (root / "b_sem_registro.out").write_text(out(guess=None))
    target = tmp_path / "alvo.out"
    target.write_text(out())
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    assert res["referencia"] == "b_sem_registro.out" and res["referencia_do_zero"] is False
    assert "nenhuma execução da pasta compatível com o alvo partiu do zero" in res["nota"]


def test_wavefunction_type_decides_alone():
    """Mesmas ocupações e contagem, tolerâncias no teto: camada fechada × simetria quebrada ainda é ``diferente``."""
    closed = run(unrestricted=True, orbs=[(1.0, -0.6), (1.0, -0.4), (0.0, 0.05), (0.0, 0.2)])
    broken = run(unrestricted=True, orbs=[(1.0, -0.6), (1.0, -0.4), (0.0, 0.05), (0.0, 0.2)], beta_shift_eV=0.1)
    assert closed.wavefunction == orca.CLOSED_SHELL and broken.wavefunction == orca.BROKEN_SYMMETRY
    cmp = WM.compare(closed, broken, tol_E_Eh=WM.MAX_TOL_E_EH, tol_orb_eV=WM.MAX_TOL_ORB_EV)
    assert cmp["same"] is False and "tipo da função de onda" in cmp["reason"]


def test_cut_search_without_reference_from_scratch_exits_2(tmp_path, monkeypatch):
    root = tmp_path / "c"
    root.mkdir()
    (root / "a_lidos.out").write_text(out(guess="MOREAD", read_line=True))
    (root / "b_zero.out").write_text(out())                # depois do corte
    target = tmp_path / "alvo.out"
    target.write_text(out(guess="MOREAD", read_line=True))
    base = ["mesma-funcao-de-onda", str(target), str(root), "--tol-E-Eh", "1e-5", "--tol-orb-eV", "1e-3"]
    assert cli.main(base) == 0
    monkeypatch.setattr(WM, "MAX_FILES", 1)
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    assert res["truncado"] and res["referencia"] == "a_lidos.out" and res["mesma"] is True
    assert cli.main(base) == 2                             # a referência do zero pode estar depois do corte
    (root / "a_lidos.out").write_text(out())               # agora a 1ª já partiu do zero: o corte não esconde nada melhor
    assert cli.main(base) == 0


def test_scan_reads_only_safe_files_and_reports_cut(chain, tmp_path, monkeypatch):
    target, root = chain
    (root / "atalho.out").symlink_to(root / "b_zero_interrompida" / "parcial.out")
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "copia.out").write_text(out())
    (root / "sub_atalho").symlink_to(outside, target_is_directory=True)
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    by = {r["arquivo"]: r for r in res["rows"]}
    assert by["atalho.out"]["resultado"] == WM.UNREAD and "symlink" in by["atalho.out"]["motivo"]
    assert not any(a.startswith("sub_atalho") for a in by) and res["truncado"] is False
    (root / "grande.out").write_text(out() + "\n" * 4096)
    monkeypatch.setattr(WM, "MAX_OUT_BYTES", target.stat().st_size + 1024)
    by = {r["arquivo"]: r for r in WM.scan_chain(target, root, 1e-5, 1e-3)["rows"]}
    assert by["grande.out"]["resultado"] == WM.UNREAD and "maior que" in by["grande.out"]["motivo"]
    empty = tmp_path / "vazia"
    empty.mkdir()
    res = WM.scan_chain(target, empty, 1e-5, 1e-3)
    assert res["referencia"] is None and res["mesma"] is None and "nada para comparar" in res["nota"]
    monkeypatch.setattr(WM, "MAX_FILES", 1)
    assert WM.scan_chain(target, root, 1e-5, 1e-3)["truncado"] is True


def test_scan_refuses_bad_input(chain, tmp_path):
    target, root = chain
    bad = tmp_path / "ruim.out"
    bad.write_text(out(scf_failed=True))
    for args in ((target, tmp_path / "nao_existe"), (tmp_path / "nao_existe.out", root), (bad, root)):
        with pytest.raises(WM.WavefunctionMatchError):
            WM.scan_chain(*args, 1e-5, 1e-3)
    link = tmp_path / "pasta_atalho"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(WM.WavefunctionMatchError):
        WM.scan_chain(target, link, 1e-5, 1e-3)


def test_report_goes_outside_the_folder(chain, tmp_path):
    target, root = chain
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    with pytest.raises(WM.WavefunctionMatchError):
        WM.write_report(res, root / "rel.csv")
    real = tmp_path / "real.csv"
    real.write_text("intacto\n")
    (tmp_path / "link.csv").symlink_to(real)
    with pytest.raises(WM.WavefunctionMatchError):
        WM.write_report(res, tmp_path / "link.csv")
    assert real.read_text() == "intacto\n"
    rows = list(csv.reader(WM.write_report(res, tmp_path / "rel.csv").read_text(encoding="utf-8-sig").splitlines()))
    header = rows.index(list(WM.REPORT_COLUMNS))
    assert rows[header + 1][0] == "b_zero_interrompida/parcial.out" and rows[header + 1][5] == WM.SAME


# ---------------------------------------------------------------- linha de comando


def test_cli_exit_codes(chain, tmp_path, capsys):
    target, root = chain
    base = ["mesma-funcao-de-onda", str(target), str(root)]
    assert cli.main([*base, "--tol-E-Eh", "1e-5", "--tol-orb-eV", "1e-3"]) == 0
    printed = capsys.readouterr().out
    assert "REFERÊNCIA MESMA" in printed and "parcial.out" in printed and "Nada foi alterado" in printed
    assert cli.main([*base, "--tol-E-Eh", "1e-7", "--tol-orb-eV", "1e-3"]) == 1
    assert cli.main([*base, "--tol-E-Eh", "5", "--tol-orb-eV", "1e-3"]) == 2
    assert cli.main([*base, "--tol-E-Eh", "1e-5", "--tol-orb-eV", "1e-3", "--saida", str(root / "r.csv")]) == 2
    assert not (root / "r.csv").exists()
    with pytest.raises(SystemExit) as exc:                                     # sem tolerância: não há padrão
        cli.main([*base, "--tol-orb-eV", "1e-3"])
    assert exc.value.code == 2
    for p in root.rglob("*.out"):
        if p != target:
            p.unlink()
    assert cli.main([*base, "--tol-E-Eh", "1e-5", "--tol-orb-eV", "1e-3"]) == 2
    assert "nada para comparar" in capsys.readouterr().out
