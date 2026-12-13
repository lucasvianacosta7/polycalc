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
ATOMS = [("X", 0.0, 0.0, 0.0), ("Y", 1.234567, 0.0, 0.0), ("Y", -0.5, 0.987654, 0.0)]   # elementos fictícios
FUNC = ["FuncaoX", "Exchange Functional    Exchange        .... TrocaX", "   Parametro P          ParP            ....  0.123"]


def _table(orbs, shift_eV=0.0):
    rows = ["  NO   OCC          E(Eh)            E(eV) "]
    for i, (occ, e) in enumerate(orbs):
        ev = e * 27.211386245988 + shift_eV
        rows.append(f"  {i:>2}   {occ:.4f}     {ev / 27.211386245988:12.6f}    {ev:12.4f} ")
    return rows


def out(*, guess="MODEL POTENTIAL", read_line=False, autostart=False, keywords="! OpcaoX", energy=-100.1234567,
        orbs=ORBS, shift_eV=0.0, unrestricted=False, beta_shift_eV=0.0, stability=False, terminated=True,
        scf_failed=False, scf_done=True, stab_input=None, stab_title=None, iterations=None, exchange_change=None,
        atoms=None, functional=None, charge_mult=(0, 1), excited=None):
    """Saída sintética do ORCA. ``guess=None``: sem o bloco INITIAL GUESS (só o eco da entrada diz algo).

    ``iterations``: energias da tabela de iterações do SCF; ``exchange_change``: a linha da reintegração depois do
    SCF; ``atoms``: o bloco CARTESIAN COORDINATES (ANGSTROEM) (símbolo, x, y, z); ``functional``: linhas do bloco do
    funcional (fictícias); ``excited``: título da tabela de estados excitados."""
    stab_input = stability if stab_input is None else stab_input
    stab_title = stability if stab_title is None else stab_title
    lines = ["                                 * O   R   C   A *", "", "INPUT FILE", "=" * 40,
             f"|  1> {keywords}"]
    n = 2
    if stab_input:
        lines.append(f"|  {n}> %scf STABPerform true end")
        n += 1
    lines += [f"|  {n}> * xyz {charge_mult[0]} {charge_mult[1]}", f"|  {n + 1}> X 0.0 0.0 0.0", f"|  {n + 2}> *",
              "****END OF INPUT****", ""]
    if atoms is not None:
        lines += ["---------------------------------", "CARTESIAN COORDINATES (ANGSTROEM)",
                  "---------------------------------", *(f"  {s:<2} {x:12.6f} {y:12.6f} {z:12.6f}" for s, x, y, z in atoms),
                  ""]
    if functional is not None:
        lines += [f"Density Functional     Method          .... {functional[0]}", *functional[1:], ""]
    if autostart:
        lines += ["Checking for AutoStart:", "The File: anterior.gbw exists", "     => Guess is set to MORead",
                  "     ... now leaving AutoStart", ""]
    if guess is not None:
        lines += ["-" * 30, f"INITIAL GUESS: {guess}", "-" * 30]
        if read_line:
            lines.append("Guess MOs are being read from file: anterior.gbw")
        lines.append("")
    lines += ["--------------", "SCF ITERATIONS", "--------------", "ITER       Energy         Delta-E"]
    for k, e in enumerate(iterations or []):
        lines.append(f"  {k}   {e:.10f}   {0.0 if k == 0 else e - iterations[k - 1]:.10f}  0.0100  0.0010")
    lines.append("")
    if exchange_change is not None:
        lines += ["SCF CONVERGED AFTER 9 CYCLES", "", "Old exchange energy                            =     -1.0 Eh",
                  f"Exchange energy change after final integration = {exchange_change:16.9f} Eh", ""]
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
    if stab_title:
        lines += ["WAVEFUNCTION STABILITY ANALYSIS", "  E(  0) =   0.0123 Eh", "Wavefunction is stable", ""]
    if excited:
        lines += [excited, "", "STATE  1:  E=   0.100000 au", ""]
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
    (dict(orbs=[(2.0, -0.612345), (0.0, -0.401234), (2.0, 0.051234), (0.0, 0.212345)]), "ocupação"),
])
def test_structural_differences_are_different(other, reason):
    cmp = WM.compare(run(), run(**other), tol_E_Eh=1.0, tol_orb_eV=10.0)
    assert cmp["same"] is False and reason in cmp["reason"]


def test_other_basis_or_molecule_gives_no_decision():
    """Outro número de orbitais (outra base) ou outros átomos: sem comparação, nunca "diferente"."""
    cmp = WM.compare(run(), run(orbs=ORBS[:3]), tol_E_Eh=1.0, tol_orb_eV=10.0)
    assert cmp["same"] is None and "número de orbitais" in cmp["reason"] and "sem decisão" in cmp["reason"]
    cmp = WM.compare(run(atoms=ATOMS), run(atoms=[("Y", *ATOMS[0][1:]), *ATOMS[1:]]), tol_E_Eh=1.0, tol_orb_eV=10.0)
    assert cmp["same"] is None and "átomos" in cmp["reason"]
    assert WM.compare(run(atoms=ATOMS), run(), tol_E_Eh=1.0, tol_orb_eV=10.0)["same"] is True   # sem geometria: não diz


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
    assert by["0_outra.out"]["resultado"] == WM.UNDECIDED and "número de orbitais" in by["0_outra.out"]["motivo"]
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
    assert res["referencia"] is None and res["mesma"] is None                 # sem comparação possível (O6)
    assert not any(r.get("referencia") for r in res["rows"])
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
    assert rows[header + 1][0] == str(target) and rows[header + 1][5] == WM.TARGET
    assert rows[header + 2][0] == "b_zero_interrompida/parcial.out" and rows[header + 2][5] == WM.SAME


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
    assert cli.main([*base, "--tol-orb-eV", "1e-3"]) == 2                     # sem tolerância de energia: não há padrão
    assert "não há valor padrão" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:                                     # nem a orbital
        cli.main([*base, "--tol-E-Eh", "1e-5"])
    assert exc.value.code == 2
    for p in root.rglob("*.out"):
        if p != target:
            p.unlink()
    assert cli.main([*base, "--tol-E-Eh", "1e-5", "--tol-orb-eV", "1e-3"]) == 2
    assert "nada para comparar" in capsys.readouterr().out


# ---------------------------------------------------------------- pedido 2026-12-13: última iteração do SCF


ITERS = [-99.9, -100.1, -100.1234]


def _line_of(text: str, needle: str) -> int:
    """Linha (1-based) da 1ª ocorrência, contando só ``\\n`` (como ``grep -n``)."""
    return text[:text.index(needle)].count("\n") + 1


def _report_rows(path):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return list(csv.DictReader(lines[lines.index(",".join(WM.REPORT_COLUMNS)):]))


def test_last_iteration_and_reintegration_are_read_with_their_lines():
    text = out(iterations=ITERS, exchange_change=-0.000012345)
    r = WM.parse_run(text, "a.out")
    assert r.last_iter_Eh == pytest.approx(-100.1234, abs=1e-12)
    assert r.exchange_change_Eh == pytest.approx(-1.2345e-5, abs=1e-15)
    assert r.last_iter_line == _line_of(text, "  2   -100.1234000000")
    assert r.exchange_change_line == _line_of(text, "Exchange energy change")
    assert r.cite(r.last_iter_line) == f"a.out:{r.last_iter_line}"
    colon = text.replace("final integration =", "final integration :")
    assert orca.final_integration_exchange_change(colon).value == pytest.approx(-1.2345e-5)   # type: ignore[union-attr]
    bare = WM.parse_run(out())
    assert bare.last_iter_Eh is None and bare.exchange_change_Eh is None and bare.last_iter_line is None


def test_last_iteration_stops_at_the_end_of_the_table_and_follows_the_final_scf():
    noisy = out(iterations=ITERS, exchange_change=-1e-5).replace("SCF CONVERGED AFTER 9 CYCLES",
                                                                 "SCF CONVERGED AFTER 9 CYCLES\n  7   -55.5")
    assert orca.last_scf_iteration(noisy).value == pytest.approx(-100.1234)   # type: ignore[union-attr]
    restart = out(iterations=[-99.0, -99.5], exchange_change=-1e-5) + out(iterations=[-100.0, -100.2])
    got = orca.last_scf_iteration(restart)
    assert got is not None and got.value == pytest.approx(-100.2)
    assert orca.final_integration_exchange_change(restart) is None             # a do 1º SCF não é desta energia
    failed = out(iterations=[-100.0, -100.2], scf_failed=True, scf_done=False)
    assert orca.last_scf_iteration(failed).value == pytest.approx(-100.2)      # type: ignore[union-attr]


def test_iteration_tolerance_leaves_the_reintegration_out():
    """Mesma solução, reintegração diferente: a energia total separa, a da última iteração não."""
    ref = run(iterations=[-100.0, -100.1234], exchange_change=-1e-4, energy=-100.1235)
    other = run(iterations=[-100.0, -100.1234 + 1e-8], exchange_change=-3e-4, energy=-100.1237)
    cmp = WM.compare(ref, other, tol_E_Eh=1e-5, tol_orb_eV=1e-3)
    assert cmp["same"] is False and "energia SCF difere" in cmp["reason"]
    assert cmp["dE_iter_Eh"] == pytest.approx(1e-8, abs=1e-12)
    cmp = WM.compare(ref, other, tol_E_Eh=None, tol_orb_eV=1e-3, tol_iter_Eh=1e-6)
    assert cmp["same"] is True and cmp["dE_Eh"] == pytest.approx(2e-4, abs=1e-12)   # mostrada, não decide
    cmp = WM.compare(ref, other, tol_E_Eh=1e-5, tol_orb_eV=1e-3, tol_iter_Eh=1e-6)
    assert cmp["same"] is False and "última iteração" not in cmp["reason"]
    cmp = WM.compare(ref, other, tol_E_Eh=None, tol_orb_eV=1e-3, tol_iter_Eh=1e-9)
    assert cmp["same"] is False and "energia da última iteração do SCF difere" in cmp["reason"]
    cmp = WM.compare(ref, run(), tol_E_Eh=None, tol_orb_eV=1e-3, tol_iter_Eh=1e-6)   # sem tabela: sem decisão
    assert cmp["same"] is None and "sem a tabela de iterações do SCF" in cmp["reason"]
    assert WM.check_tolerances(None, 1e-3, 1e-6) == (None, 1e-3, 1e-6)
    for bad in ((None, 1e-3, None), (None, 1e-3, -1.0), (None, 1e-3, math.nan), (1e-5, 1e-3, 5.0)):
        with pytest.raises(WM.WavefunctionMatchError):
            WM.check_tolerances(*bad)


def test_cli_iteration_tolerance_and_reintegration_apart(tmp_path, capsys):
    root = tmp_path / "c"
    root.mkdir()
    (root / "zero.out").write_text(out(iterations=[-100.0, -100.1234], exchange_change=-1e-4, energy=-100.1235))
    target = tmp_path / "alvo.out"
    target.write_text(out(guess="MOREAD", read_line=True, iterations=[-100.1234], energy=-100.1237))
    base = ["mesma-funcao-de-onda", str(target), str(root), "--tol-orb-eV", "1e-3"]
    assert cli.main([*base, "--tol-E-iter-Eh", "1e-6"]) == 0
    printed = capsys.readouterr().out
    line = _line_of((root / "zero.out").read_text(), "Exchange energy change")
    assert "última iteração do SCF 1e-06 Eh" in printed and "energia total" not in printed.split("\n")[0]
    assert f"zero.out: -1.000e-04 Eh (zero.out:{line})" in printed
    assert f"{target} (alvo): não impressa" in printed
    assert cli.main([*base, "--tol-E-Eh", "1e-5"]) == 1                      # a total inclui a reintegração
    assert cli.main([*base, "--tol-E-Eh", "1e-5", "--tol-E-iter-Eh", "1e-6"]) == 1
    capsys.readouterr()
    csv_path = tmp_path / "r.csv"
    assert cli.main([*base, "--tol-E-iter-Eh", "1e-6", "--saida", str(csv_path)]) == 0
    rows = _report_rows(csv_path)
    assert rows[0]["resultado"] == WM.TARGET and rows[0]["reintegracao_pos_scf_Eh"] == ""
    assert rows[1]["reintegracao_em"] == f"zero.out:{line}" and float(rows[1]["dE_ultima_iteracao_Eh"]) < 1e-9


# ---------------------------------------------------------------- pareceres do #109 (O5, O6, O7)


def test_stability_test_is_the_analysis_in_the_output_not_the_input_echo():
    assert run(stab_input=True, stab_title=False).stability is False          # pediu e não rodou (ou caiu antes)
    assert run(stab_input=False, stab_title=True).stability is True


def test_no_reference_line_when_nothing_is_comparable(tmp_path, capsys):
    root = tmp_path / "c"
    root.mkdir()
    (root / "outra.out").write_text(out(orbs=ORBS[:3], stability=True))
    target = tmp_path / "alvo.out"
    target.write_text(out())
    csv_path = tmp_path / "r.csv"
    assert cli.main(["mesma-funcao-de-onda", str(target), str(root), "--tol-E-Eh", "1e-5", "--tol-orb-eV", "1e-3",
                     "--saida", str(csv_path)]) == 2
    printed = capsys.readouterr().out
    assert "REFERÊNCIA" not in printed and "SEM DECISÃO" in printed.upper()
    rows = _report_rows(csv_path)
    assert [r["referencia"] for r in rows] == ["", "False"]


def test_scf_failure_phrases_ignore_case_and_do_not_depend_on_the_rule_name():
    from polycalc.pipeline import diagnose
    assert WM._SCF_FAILED.search("the scf did NOT converge") and WM._SCF_FAILED.search("Wavefunction is not converged")
    assert run(keywords="! OpcaoX").scf_failed is False
    assert WM.parse_run(out() + "\nThe SCF Did Not Converge\n").scf_failed is True
    assert [r.id for r in diagnose.RULES if r.pattern == diagnose.ORCA_SCF_FAILED] == ["orca_scf"]


# ---------------------------------------------------------------- pedido 2026-12-13: marca de estabilidade


def _shifted(atoms, dx):
    return [(s, x + dx, y, z) for s, x, y, z in atoms]


@pytest.fixture
def family(tmp_path):
    root = tmp_path / "cadeia"
    root.mkdir()
    same = dict(atoms=ATOMS, functional=FUNC, guess="MOREAD", read_line=True)
    (root / "a_estab.out").write_text(out(atoms=ATOMS, functional=FUNC, stability=True))
    (root / "b_tripleto.out").write_text(out(**same, charge_mult=(0, 3)))
    (root / "c_excitados_t.out").write_text(out(**same, excited="TD-DFT/TDA EXCITED STATES (TRIPLETS)"))
    (root / "d_cation.out").write_text(out(**same, charge_mult=(1, 2), orbs=ORBS[:3]))
    (root / "e_outro_funcional.out").write_text(out(atoms=ATOMS, functional=["FuncaoY"]))
    (root / "f_outra_geometria.out").write_text(out(atoms=_shifted(ATOMS, 0.01), functional=FUNC))
    (root / "g_sem_funcional.out").write_text(out(atoms=ATOMS))
    target = tmp_path / "alvo.out"
    target.write_text(out(**same, excited="TD-DFT EXCITED STATES (SINGLETS)"))
    return target, root


def test_closed_stability_mark_lists_every_calculation_with_same_geometry_and_functional(family):
    target, root = family
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    assert res["referencia"] == "a_estab.out" and res["mesma"] is True and res["marca_estabilidade"] == "a_estab.out"
    assert res["mesma_geometria_e_funcional"] == ["b_tripleto.out", "c_excitados_t.out", "d_cation.out"]
    by = {r["arquivo"]: r for r in res["rows"]}
    assert (by["b_tripleto.out"]["carga"], by["b_tripleto.out"]["multiplicidade"]) == (0, 3)
    assert (by["d_cation.out"]["carga"], by["d_cation.out"]["multiplicidade"]) == (1, 2)
    assert by["d_cation.out"]["resultado"] == WM.UNDECIDED                  # outro sistema: listado, não comparado
    assert by["c_excitados_t.out"]["calculo"] == "estados excitados (tripletos)"
    assert by["a_estab.out"]["calculo"] == "teste de estabilidade"
    assert res["alvo_linha"]["calculo"] == "estados excitados (singletos)"
    assert by["e_outro_funcional.out"]["mesma_geometria_e_funcional"] is False
    assert by["f_outra_geometria.out"]["mesma_geometria_e_funcional"] is False
    assert by["g_sem_funcional.out"]["mesma_geometria_e_funcional"] is None
    assert "f_outra_geometria.out" in WM.scan_chain(target, root, 1e-5, 1e-3, tol_A=0.05)["mesma_geometria_e_funcional"]
    with pytest.raises(WM.WavefunctionMatchError):
        WM.scan_chain(target, root, 1e-5, 1e-3, tol_A=-1.0)


def test_stability_mark_on_screen_and_only_when_it_closes(family, capsys):
    target, root = family
    base = ["mesma-funcao-de-onda", str(target), str(root), "--tol-orb-eV", "1e-3"]
    assert cli.main([*base, "--tol-E-Eh", "1e-5"]) == 0
    printed = capsys.readouterr().out
    assert "Marca de estabilidade fechada com a_estab.out" in printed and "mesmo funcional: 3" in printed
    assert "d_cation.out: SCF, carga 1, multiplicidade 2 (resultado: sem decisão)" in printed
    assert "c_excitados_t.out: estados excitados (tripletos), carga 0, multiplicidade 1" in printed
    target.write_text(out(atoms=ATOMS, functional=FUNC, energy=-100.2))     # outra solução: a marca não fecha
    assert cli.main([*base, "--tol-E-Eh", "1e-5"]) == 1
    assert "Marca de estabilidade" not in capsys.readouterr().out
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    assert res["marca_estabilidade"] is None and res["mesma_geometria_e_funcional"] == []
    (root / "a_estab.out").write_text(out(atoms=ATOMS, functional=FUNC))  # referência sem teste: sem marca
    target.write_text(out(atoms=ATOMS, functional=FUNC))
    assert WM.scan_chain(target, root, 1e-5, 1e-3)["marca_estabilidade"] is None


def test_functional_charge_multiplicity_and_excited_states_are_literal():
    assert orca.dft_functional(out(functional=FUNC)) == ("Density Functional Method .... FuncaoX | Exchange Functional "
                                                         "Exchange .... TrocaX | Parametro P ParP .... 0.123")
    assert orca.dft_functional(out()) is None
    scf_lines = ("Total Charge           Charge          ....   -1\n"
                 "Multiplicity           Mult            ....    2\n")
    assert orca.charge_multiplicity(scf_lines) == (-1, 2)
    assert orca.charge_multiplicity("", ["* xyzfile 2 1 geo.xyz"]) == (2, 1)
    assert orca.charge_multiplicity("", ["# * xyz 2 1", "!OpcaoX"]) == (None, None)
    both = "TD-DFT EXCITED STATES (SINGLETS)\n\nCIS-EXCITED STATES (TRIPLETS)\n"
    assert orca.excited_states(both) == "singletos e tripletos"
    assert orca.excited_states("TD-DFT/TDA EXCITED STATES\n") == "sim" and orca.excited_states(out()) is None


# ---------------------------------------------------------------- pedido 2026-12-13: arquivo:linha do editor


def test_editor_lines_break_only_on_newline(tmp_path):
    from polycalc.parsers.common import read_text_with_lines
    data = b"a\rb\r\nc\nd\re\n\rf\r\r\ng"
    path = tmp_path / "x.out"
    path.write_bytes(data)
    text, lines = read_text_with_lines(path)
    assert "\r" not in text
    for ch in "abcdefg":
        assert lines.line(text, text.index(ch)) == data[:data.index(ch.encode())].count(b"\n") + 1, ch


def test_citations_match_the_editor_with_a_lone_carriage_return(tmp_path):
    body = out(iterations=ITERS, exchange_change=-1e-5)
    data = ("cabeçalho\rcom retorno solto\r\n" + body.replace("INITIAL GUESS", "INITIAL\rGUESS", 0)).encode()
    data = data.replace(b"SCF ITERATIONS\n", b"SCF ITERATIONS\r\n").replace(b"ORBITAL ENERGIES\n", b"\r\rORBITAL ENERGIES\n")
    path = tmp_path / "cr.out"
    path.write_bytes(data)
    r, why = WM.read_run(path)
    assert why is None and r is not None and r.usable
    assert r.last_iter_line == data[:data.index(b"  2   -100.1234")].count(b"\n") + 1
    assert r.exchange_change_line == data[:data.index(b"Exchange energy change")].count(b"\n") + 1
    assert r.last_iter_line == WM.parse_run(body).last_iter_line + 1        # só a 1ª linha (com "\r" solto) a mais


def test_diagnosis_evidence_is_the_matched_line_with_a_lone_carriage_return():
    from polycalc.pipeline import diagnose
    rule = next(r for r in diagnose.RULES if r.id == "orca_scf")
    got = diagnose._match(rule, "antes\rainda antes\nSCF NOT CONVERGED AFTER 9 CYCLES\ndepois\n")
    assert got is not None and got[0].startswith("SCF NOT CONVERGED")


# ---------------------------------------------------------------- PR #110, Censor r1: layout do ORCA 6 e lacunas


_OLD_TABLE = "--------------\nSCF ITERATIONS\n--------------\nITER       Energy         Delta-E\n\n"


def orca6(text, energies, exchange_change=None):
    """Troca a tabela de iterações de ``out()`` pela do ORCA 6: sem o título ``SCF ITERATIONS``, blocos D-I-I-S e
    S-O-S-C-F com o cabeçalho ``Iteration    Energy (Eh)`` e energias com 16 casas (números arbitrários)."""
    assert _OLD_TABLE in text

    def row(k, e, prev):
        return f"{k:>5}    {e:.16f}    {e - prev:9.2e}  1.00e-04  1.00e-03  1.00e-03     0.5"

    lines = ["-" * 40 + "D-I-I-S" + "-" * 44,
             "Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     DIISErr   Damp  Time(sec)",
             "-" * 91, "               ***  Starting incremental Fock matrix formation  ***",
             row(1, energies[0], energies[0]), "                      ***Turning on AO-DIIS***",
             "                              *** Initializing SOSCF ***",
             "-" * 39 + "S-O-S-C-F" + "-" * 38,
             "Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     MaxGrad    Time(sec)", "-" * 86]
    for k, e in enumerate(energies[1:], start=2):
        lines.append(row(k, e, energies[k - 2]))
        if k == 2:
            lines.append("               *** Restarting incremental Fock matrix formation ***")
    lines += ["                 **** Energy Check signals convergence ****", "",
              "               " + "*" * 53, "               *                     SUCCESS                       *",
              f"               *           SCF CONVERGED AFTER   {len(energies)} CYCLES          *",
              "               " + "*" * 53, ""]
    if exchange_change is not None:
        lines += ["Old exchange energy                            :     -1.000000000 Eh",
                  f"Exchange energy change after final integration : {exchange_change:16.9f} Eh", ""]
    return text.replace(_OLD_TABLE, "\n".join(lines) + "\n")


def test_orca6_table_without_title_and_with_16_decimals():
    text = orca6(out(), [-99.9, -100.1, -100.12345678901234], exchange_change=6.5e-5)
    assert "SCF ITERATIONS" not in text
    r = WM.parse_run(text, "seis.out")
    assert r.last_iter_Eh == pytest.approx(-100.12345678901234, abs=1e-12)
    assert r.last_iter_line == _line_of(text, "    3    -100.1234567890")
    assert r.exchange_change_Eh == pytest.approx(6.5e-5, abs=1e-15)
    assert r.exchange_change_line == _line_of(text, "Exchange energy change")


def test_orca6_last_iteration_compares_and_cli_exits_0(tmp_path, capsys):
    root = tmp_path / "c"
    root.mkdir()
    (root / "zero.out").write_text(orca6(out(energy=-100.1235), [-100.0, -100.1234], exchange_change=-1e-4))
    target = tmp_path / "alvo.out"
    target.write_text(orca6(out(guess="MOREAD", read_line=True, energy=-100.1237), [-100.1234 + 1e-9],
                            exchange_change=-3e-4))
    base = ["mesma-funcao-de-onda", str(target), str(root), "--tol-orb-eV", "1e-3"]
    assert cli.main([*base, "--tol-E-iter-Eh", "1e-6"]) == 0
    assert cli.main([*base, "--tol-E-Eh", "1e-5"]) == 1
    assert "zero.out: -1.000e-04 Eh" in capsys.readouterr().out


def test_orca6_optimization_start_is_the_first_scf():
    """Sem o título ``SCF ITERATIONS``, o 1º SCF termina no 1º cabeçalho ``Iteration    Energy (Eh)``."""
    text = orca6(out(guess="MODEL POTENTIAL"), [-100.0, -100.1]) + orca6(out(guess="MOREAD", read_line=True),
                                                                          [-100.1, -100.2])
    rec = orca.scf_start(text)
    assert rec == {"origin": orca.SCF_FROM_SCRATCH, "guess": "MODEL POTENTIAL", "autostart": False}
    assert orca.last_scf_iteration(text).value == pytest.approx(-100.2)        # type: ignore[union-attr]
    retried = orca6(out(scf_failed=True, scf_done=False), [-1.0, -2.0, -3.0]) + orca6(out(), [-100.0, -100.5])
    assert orca.last_scf_iteration(retried).value == pytest.approx(-100.5)     # type: ignore[union-attr]


def test_orca5_verbose_iterations_use_the_last_total_energy():
    boxes = []
    for k, e in enumerate([-100.0, -100.1, -100.1234]):
        boxes += ["               " + "-" * 30, f"                         !        ITERATION    {k:>2}   !",
                  "               " + "-" * 30, f"   Total Energy        :    {e:.12f} Eh",
                  f"   Energy Change       :    {0.0:.12f} Eh", ""]
    text = out().replace("ITER       Energy         Delta-E\n", "\n".join(boxes) + "\n")
    text = text.replace("----------------\nTOTAL SCF ENERGY", "SCF CONVERGED AFTER 3 CYCLES\n\n----------------\n"
                                                              "TOTAL SCF ENERGY")
    got = orca.last_scf_iteration(text)
    assert got is not None and got.value == pytest.approx(-100.1234, abs=1e-12)
    assert text[:got.pos].count("\n") + 1 == _line_of(text, "   Total Energy        :    -100.123400")


def test_reference_skips_another_molecule_with_the_same_orbital_count(tmp_path):
    """Outra molécula com o mesmo número de orbitais, do zero e com estabilidade (melhor posição): não é referência."""
    root = tmp_path / "c"
    root.mkdir()
    (root / "0_outra_molecula.out").write_text(out(atoms=[("Z", *ATOMS[0][1:]), *ATOMS[1:]], stability=True))
    (root / "1_mesma.out").write_text(out(atoms=ATOMS, guess="MOREAD", read_line=True))
    target = tmp_path / "alvo.out"
    target.write_text(out(atoms=ATOMS))
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    assert res["referencia"] == "1_mesma.out" and res["mesma"] is True
    by = {r["arquivo"]: r for r in res["rows"]}
    assert by["0_outra_molecula.out"]["resultado"] == WM.UNDECIDED and not by["0_outra_molecula.out"]["referencia"]


def test_scf_charge_and_multiplicity_come_before_the_input():
    text = ("|  2> * xyz 0 1\n" "Total Charge           Charge          ....    1\n"
            "Multiplicity           Mult            ....    2\n")
    assert orca.charge_multiplicity(text, ["* xyz 0 1"]) == (1, 2)


def test_functional_block_stops_at_the_ri_lines():
    ri = [*FUNC, " RI-approximation to the Coulomb term is turned on",
          "   Number of AuxJ basis functions       .... 600", "   RIJ-COSX (HFX calculated with COS-X)).... on"]
    other_aux = [*ri[:-2], "   Number of AuxJ basis functions       .... 700", ri[-1]]
    assert orca.dft_functional(out(functional=ri)) == orca.dft_functional(out(functional=FUNC))
    assert orca.dft_functional(out(functional=other_aux)) == orca.dft_functional(out(functional=FUNC))


def test_cli_tol_a_widens_the_stability_mark_list(family, capsys):
    target, root = family
    base = ["mesma-funcao-de-onda", str(target), str(root), "--tol-E-Eh", "1e-5", "--tol-orb-eV", "1e-3"]
    assert cli.main(base) == 0
    assert "f_outra_geometria.out: SCF" not in capsys.readouterr().out
    assert cli.main([*base, "--tol-A", "0.05"]) == 0
    assert "f_outra_geometria.out: SCF" in capsys.readouterr().out
    assert cli.main([*base, "--tol-A", "-1"]) == 2


def test_coarse_geometry_is_left_out_of_the_stability_mark_list(family):
    target, root = family
    coarse = out(atoms=ATOMS, functional=FUNC)
    for s, x, y, z in ATOMS:
        coarse = coarse.replace(f"  {s:<2} {x:12.6f} {y:12.6f} {z:12.6f}", f"  {s:<2} {x:6.2f} {y:6.2f} {z:6.2f}")
    assert f"{ATOMS[1][1]:12.6f}" not in coarse
    (root / "h_grosseira.out").write_text(coarse)
    res = WM.scan_chain(target, root, 1e-5, 1e-3)
    by = {r["arquivo"]: r for r in res["rows"]}
    assert by["h_grosseira.out"]["mesma_geometria_e_funcional"] is None
    assert "h_grosseira.out" not in res["mesma_geometria_e_funcional"]
