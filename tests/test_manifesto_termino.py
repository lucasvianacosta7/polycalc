"""Manifesto de prova de término, bandeira vazia como erro e recontagem (pedido 2026-12-13 19h05).

Tudo sintético: pacotes de mentira com saídas que só têm as linhas que o manifesto procura. Nenhum programa de química
roda e nenhum resultado de cálculo entra aqui.
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from pathlib import Path

import pytest

from polycalc.cli import main as cli_main
from polycalc.pipeline import inputs
from polycalc.pipeline import termination_manifest as TM
from polycalc.services import flags as F

from .conftest import requires_bash

ORCA_END = "                             ****ORCA TERMINATED NORMALLY****"
ORCA_OUT = ("                                 * O   R   C   A *\n"
            "|  1> ! FICTICIO\n"
            "|  2> # ****ORCA TERMINATED NORMALLY****\n"   # eco da entrada: não é prova
            "FINAL SINGLE POINT ENERGY      -1.000000000\n"
            f"{ORCA_END}\n"
            "TOTAL RUN TIME: 0 days 0 hours 0 minutes 1 seconds 0 msec\n")


XTB_END = "   * finished run on 2000/01/01 at 00:00:00.000"


def _calc(root: Path, package: str, mol: str, stage_dir: str, files: dict[str, str | bytes],
          code: str | None = "0") -> Path:
    folder = root / package / mol / stage_dir
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)
    if code is not None:
        (folder / TM.EXIT_CODE_FILE).write_text(code + "\n")
    return folder


def _one(manifest: dict, calc_id: str) -> dict:
    return next(c for c in manifest["calculos"] if c["id"] == calc_id)


# --------------------------------------------------------------------------- item 1: prova por cálculo

def test_proof_cites_the_literal_line_stderr_exit_code_and_sha_of_each_file(tmp_path):
    folder = _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT, "dft.err": "", "dft.inp": "! FICTICIO\n",
                                                        "sub/extra.txt": "x\n"})
    manifest = TM.build([tmp_path / "pacA"])
    calc = _one(manifest, "pacA/M_N1/04_dft")
    assert calc["verdict"] == TM.PROVED and calc["terminou"] is True and calc["reasons"] == []
    assert calc["program"] == "ORCA" and calc["exit_code"] == 0
    assert calc["proof"] == {"file": "dft.out", "line": 5, "text": "****ORCA TERMINATED NORMALLY****"}
    assert calc["stderr"] == [{"file": "dft.err", "bytes": 0, "sha256": hashlib.sha256(b"").hexdigest(),
                               "empty": True, "tail": []}]
    listed = {f["file"]: f["sha256"] for f in calc["files"]}
    for name in ("dft.out", "dft.err", "dft.inp", "sub/extra.txt", TM.EXIT_CODE_FILE):
        assert listed[name] == hashlib.sha256((folder / name).read_bytes()).hexdigest()
    assert manifest["contagem"] == {"terminaram": 1, "total": 1, "sem_prova": 0, "falharam": 0, "nao_se_aplica": 0}


def test_line_number_is_the_editor_line_even_with_lone_cr_and_a_huge_line(tmp_path):
    huge = b"x" * (TM.MAX_LINE_BYTES * 3)
    data = b"a\rb\n" + huge + b"\n" + ORCA_END.encode() + b"\n"   # \r solto não quebra linha no editor
    _calc(tmp_path, "pacA", "M_N1", "05_tddft", {"tddft.out": data})
    proof = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/05_tddft")["proof"]
    assert proof["line"] == 3 and proof["file"] == "tddft.out"


def test_echo_of_the_end_line_is_not_proof_and_exit_zero_alone_does_not_count(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": "|  2> # ****ORCA TERMINATED NORMALLY****\n"})
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert calc["verdict"] == TM.UNPROVED and calc["terminou"] is False and calc["proof"] is None
    assert any("linha de término normal do ORCA" in r for r in calc["reasons"])


def test_proof_line_without_exit_code_is_not_enough(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT}, code=None)
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert calc["verdict"] == TM.UNPROVED and calc["exit_code"] is None
    assert any("não gravou o código de saída" in r for r in calc["reasons"])


def test_nonzero_exit_code_is_failed_and_the_stderr_tail_is_kept(tmp_path):
    err = "".join(f"linha {i}\n" for i in range(1, 9)) + "\x1b[31merro fictício\x1b[0m\n"
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT, "dft.err": err}, code="3")
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert calc["verdict"] == TM.FAILED and calc["exit_code"] == 3 and calc["reasons"][0] == "código de saída 3"
    assert calc["stderr"][0]["tail"] == ["linha 5", "linha 6", "linha 7", "linha 8", "erro fictício"]


def test_xtb_proof_from_the_main_output_and_unknown_end_line_programs_stay_unproved(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "01_xtb", {"xtb.out": f"saída\n{XTB_END}\n", "xtb.err": "normal termination of xtb\n"})
    _calc(tmp_path, "pacA", "M_N1", "03_dftb", {"detailed.out": "qualquer coisa\n"})
    manifest = TM.build([tmp_path / "pacA"])
    xtb = _one(manifest, "pacA/M_N1/01_xtb")
    assert xtb["verdict"] == TM.PROVED and xtb["proof"] == {"file": "xtb.out", "line": 2, "text": XTB_END.strip()}
    dftb = _one(manifest, "pacA/M_N1/03_dftb")
    assert dftb["verdict"] == TM.UNPROVED and "não conhece a linha de término normal do DFTB+" in dftb["reasons"][0]
    assert manifest["contagem"] == {"terminaram": 1, "total": 2, "sem_prova": 1, "falharam": 0, "nao_se_aplica": 0}


@pytest.mark.parametrize("content", ["", "abc", "1;rm", "99999"])
def test_unreadable_exit_code_is_not_zero(tmp_path, content):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT}, code=content)
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert calc["exit_code"] is None and calc["verdict"] == TM.UNPROVED


def test_symlinks_are_not_followed(tmp_path):
    outside = tmp_path / "fora.txt"
    outside.write_text("fora do pacote\n")
    folder = _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    (folder / "link.out").symlink_to(outside)
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert "link.out" not in {f["file"] for f in calc["files"]}


@requires_bash
def test_run_sh_records_the_exit_code_of_each_stage(tmp_path):
    header = inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora")
    for mol in ("A_N1", "B_N1"):
        (tmp_path / mol / "01_xtb").mkdir(parents=True)
    body = ("stage_ruim() {\n  exit 3\n}\nstage_boa() {\n  echo x > xtbopt.xyz\n}\n"
            f"result_xtb() {{ {inputs.STAGE_RESULT['xtb'][1]}; }}\n"
            'run_stage A_N1 01_xtb "" stage_ruim result_xtb xtbopt.xyz\n'
            'run_stage B_N1 01_xtb "" stage_boa result_xtb xtbopt.xyz\n')
    (tmp_path / "run.sh").write_text(header + body + inputs.RUN_FOOTER + "\n")
    out = subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert (tmp_path / "A_N1/01_xtb" / TM.EXIT_CODE_FILE).read_text().strip() == "3"
    assert (tmp_path / "B_N1/01_xtb" / TM.EXIT_CODE_FILE).read_text().strip() == "0"


# --------------------------------------------------------------------------- item 2: bandeira vazia é erro

@pytest.mark.parametrize("value", [None, "", "   ", math.nan])
def test_empty_flag_is_an_error(value):
    with pytest.raises(F.FlagError, match="vazia"):
        F.parse_flag(value, column="convergiu", where="linha 2")


@pytest.mark.parametrize("value, expected", [("sim", True), ("Não", False), ("1", True), (0, False), (True, True)])
def test_filled_flag_is_read(value, expected):
    assert F.parse_flag(value, column="convergiu", where="linha 2") is expected


def test_unknown_flag_value_is_an_error():
    with pytest.raises(F.FlagError, match="não é sim nem não"):
        F.parse_flag("talvez", column="convergiu", where="linha 2")


def test_csv_with_an_empty_flag_fails_with_the_file_line(tmp_path):
    table = tmp_path / "t.csv"
    table.write_text("item,convergiu,marcado\na,sim,não\nb,,não\nc,não,\n")
    errors = F.check_csv(table, ["convergiu", "marcado"])
    assert len(errors) == 2
    assert errors[0].startswith("t.csv:3: a bandeira 'convergiu' está vazia")
    assert errors[1].startswith("t.csv:4: a bandeira 'marcado' está vazia")
    assert F.check_csv(table, ["ajustavel"]) == ["t.csv: falta a coluna de bandeira 'ajustavel'."]


@pytest.mark.parametrize("change, message", [
    (lambda c: c.pop("terminou"), "vazia"),
    (lambda c: c.update(terminou=None), "vazia"),
    (lambda c: c.update(terminou=""), "vazia"),
    (lambda c: c.update(proof=None), "sem a linha de término"),
    (lambda c: c.update(exit_code=False), "não é um número inteiro"),
    (lambda c: c.update(verdict=TM.UNPROVED), "não bate com o veredito"),
])
def test_manifest_flag_must_be_filled_and_backed_by_proof(tmp_path, change, message):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    manifest = TM.build([tmp_path / "pacA"])
    change(manifest["calculos"][0])
    path = TM.write(manifest, tmp_path / "m.json")
    with pytest.raises(TM.ManifestError, match=message):
        TM.load(path)


# --------------------------------------------------------------------------- item 3: recontagem num comando

def test_recount_reports_before_and_after_with_the_same_functions(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    _calc(tmp_path, "pacA", "M_N2", "04_dft", {"dft.out": "sem fim\n"})
    before = TM.write(TM.build([tmp_path / "pacA"]), tmp_path / "antes.json")
    _calc(tmp_path, "pacA", "M_N2", "04_dft", {"dft.out": ORCA_OUT})                 # refeito: agora termina
    _calc(tmp_path, "pacB", "M_N3", "04_dft", {"dft.out": ORCA_OUT}, code="1")       # item novo, de outra máquina
    report = TM.recount([tmp_path / "pacA", tmp_path / "pacB"], before)
    assert report["antes"] == {"terminaram": 1, "total": 2, "sem_prova": 1, "falharam": 0, "nao_se_aplica": 0}
    assert report["depois"] == {"terminaram": 2, "total": 3, "sem_prova": 0, "falharam": 1, "nao_se_aplica": 0}
    assert report["entraram"] == ["pacB/M_N3/04_dft"] and report["sairam"] == []
    assert report["mudaram"] == [{"id": "pacA/M_N2/04_dft", "antes": TM.UNPROVED, "depois": TM.PROVED}]
    assert report["arquivos_mudaram"] == ["pacA/M_N2/04_dft"]
    assert report["manifesto"] == TM.build([tmp_path / "pacA", tmp_path / "pacB"])


def test_recount_refuses_a_previous_manifest_with_an_empty_flag(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    manifest = TM.build([tmp_path / "pacA"])
    manifest["calculos"][0]["terminou"] = None
    before = TM.write(manifest, tmp_path / "antes.json")
    with pytest.raises(TM.ManifestError, match="vazia"):
        TM.recount([tmp_path / "pacA"], before)


def test_two_packages_with_the_same_name_are_refused(tmp_path):
    _calc(tmp_path / "m1", "pac", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    _calc(tmp_path / "m2", "pac", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    with pytest.raises(TM.ManifestError, match="mesmo nome"):
        TM.build([tmp_path / "m1/pac", tmp_path / "m2/pac"])


# --------------------------------------------------------------------------- linha de comando

def test_cli_manifest_recount_and_flags(tmp_path, capsys):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    out = tmp_path / "m.json"
    assert cli_main(["manifesto-termino", str(tmp_path / "pacA"), "--saida", str(out)]) == 0
    text = capsys.readouterr().out
    assert "dft.out:5 «****ORCA TERMINATED NORMALLY****»" in text and "1 de 1 terminaram com prova" in text
    assert json.loads(out.read_text())["schema"] == TM.SCHEMA

    _calc(tmp_path, "pacA", "M_N2", "04_dft", {"dft.out": "sem fim\n"})
    assert cli_main(["recontar", str(tmp_path / "pacA"), "--antes", str(out)]) == 1   # 1: nem todos com prova
    text = capsys.readouterr().out
    assert "Antes: 1 de 1 terminaram com prova" in text and "Depois: 1 de 2 terminaram com prova" in text
    assert "Entraram: pacA/M_N2/04_dft" in text

    bad = json.loads(out.read_text())
    bad["calculos"][0]["terminou"] = ""
    out.write_text(json.dumps(bad))
    assert cli_main(["recontar", str(tmp_path / "pacA"), "--antes", str(out)]) == 2
    assert "vazia" in capsys.readouterr().err

    table = tmp_path / "t.csv"
    table.write_text("item,convergiu\na,sim\nb,\n")
    assert cli_main(["validar-bandeiras", str(table), "--coluna", "convergiu"]) == 1
    assert "t.csv:3: a bandeira 'convergiu' está vazia" in capsys.readouterr().out
    table.write_text("item,convergiu\na,sim\nb,não\n")
    assert cli_main(["validar-bandeiras", str(table), "--coluna", "convergiu"]) == 0
    assert cli_main(["validar-bandeiras", str(tmp_path / "nao_existe.csv"), "--coluna", "convergiu"]) == 2


# --------------------------------------------------------------------------- rodada 2 da revisão

def test_auxiliary_outputs_never_prove_the_stage(tmp_path):
    # C1: o xtb roda outras vezes na mesma pasta; com o xtb.out cortado, props.out e quad.out completos não provam nada
    end = f"{XTB_END}\n"
    _calc(tmp_path, "pacA", "M_N1", "01_xtb", {"xtb.out": "otimização cortada no meio\n", "props.out": end,
                                               "gxtb_final.out": end, "quad.out": end, "xtb.err": "normal termination of xtb\n"})
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/01_xtb")
    assert calc["verdict"] == TM.UNPROVED and calc["proof"] is None
    assert any(r.startswith("xtb.out não tem a linha de término normal") for r in calc["reasons"])


@pytest.mark.parametrize("stage_dir, name", [("06_md", "md.out"), ("07_scan", "scan.out"), ("05_tddft", "tddft.out")])
def test_each_stage_reads_only_its_own_main_output(tmp_path, stage_dir, name):
    end = ORCA_OUT if name == "tddft.out" else f"{XTB_END}\n"
    _calc(tmp_path, "pacA", "M_N1", stage_dir, {"outra.out": end})
    calc = _one(TM.build([tmp_path / "pacA"]), f"pacA/M_N1/{stage_dir}")
    assert calc["verdict"] == TM.UNPROVED and any(f"falta a saída principal {name}" in r for r in calc["reasons"])
    _calc(tmp_path, "pacA", "M_N1", stage_dir, {name: end})
    assert _one(TM.build([tmp_path / "pacA"]), f"pacA/M_N1/{stage_dir}")["proof"]["file"] == name


def test_symlinked_main_output_is_not_proof(tmp_path):
    outside = tmp_path / "fora.out"
    outside.write_text(ORCA_OUT)
    folder = _calc(tmp_path, "pacA", "M_N1", "04_dft", {})
    (folder / "dft.out").symlink_to(outside)
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert calc["verdict"] == TM.UNPROVED and calc["proof"] is None


def test_the_last_occurrence_of_the_end_line_is_cited(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT + "segunda tarefa\n" + ORCA_OUT})
    assert _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")["proof"]["line"] == 12


def test_stage_without_the_expected_result_is_never_proved(tmp_path):
    # C2: pacote antigo (código 0 gravado antes da conferência) com o aviso do run.sh: nunca "provado"
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT, TM.NO_RESULT_LOG: "POLYCALC_NO_RESULT: ...\n"})
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert calc["verdict"] == TM.UNPROVED and calc["exit_code"] == 0
    assert any(TM.NO_RESULT_LOG in r for r in calc["reasons"])
    assert TM.NO_RESULT_LOG == inputs.NO_RESULT_LOG


@requires_bash
def test_run_sh_exit_code_follows_the_result_check_and_is_cleared_each_attempt(tmp_path):
    header = inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora")
    for mol in ("A_N1", "B_N1"):
        (tmp_path / mol / "01_xtb").mkdir(parents=True)
    (tmp_path / "B_N1/01_xtb" / TM.EXIT_CODE_FILE).write_text("0\n")    # da tentativa anterior
    body = ("stage_sem_resultado() {\n  echo nada > xtb.out\n}\n"
            # C5a: a etapa confere que o código da tentativa anterior já sumiu; se não sumiu, sai com 7
            f"stage_confere() {{\n  [ ! -e {TM.EXIT_CODE_FILE} ] || exit 7\n  echo x > xtbopt.xyz\n}}\n"
            f"result_xtb() {{ {inputs.STAGE_RESULT['xtb'][1]}; }}\n"
            'run_stage A_N1 01_xtb "" stage_sem_resultado result_xtb xtbopt.xyz\n'
            'run_stage B_N1 01_xtb "" stage_confere result_xtb xtbopt.xyz\n')
    (tmp_path / "run.sh").write_text(header + body + inputs.RUN_FOOTER + "\n")
    out = subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert (tmp_path / "A_N1/01_xtb" / TM.EXIT_CODE_FILE).read_text().strip() == "1"
    assert (tmp_path / "A_N1/01_xtb" / TM.NO_RESULT_LOG).exists()
    assert (tmp_path / "B_N1/01_xtb" / TM.EXIT_CODE_FILE).read_text().strip() == "0"


@pytest.mark.parametrize("sub", ["pacA/M_N1", "pacA/M_N1/04_dft", "."])
def test_folder_without_calculations_is_an_error(tmp_path, sub, capsys):
    # C3: pasta errada não entra calada como "0 de 0"
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    with pytest.raises(TM.ManifestError, match="nenhum cálculo"):
        TM.build([tmp_path / sub])
    assert cli_main(["manifesto-termino", str(tmp_path / sub)]) == 2
    assert "nenhum cálculo" in capsys.readouterr().err


@pytest.mark.parametrize("content", [
    "[" * 100000 + "]" * 100000,                                                   # aninhamento sem fim
    f'{{"schema": "{TM.SCHEMA}", "calculos": [], "x": {"9" * 5000}}}',             # número gigante
    "\ud800",                                                                      # UTF-8 inválido (bytes abaixo)
    None,                                                                          # files que não é lista
])
def test_malformed_previous_manifest_is_exit_code_2_not_a_traceback(tmp_path, capsys, content):
    # C4
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    before = tmp_path / "antes.json"
    if content is None:
        manifest = TM.build([tmp_path / "pacA"])
        manifest["calculos"][0]["files"] = 5
        TM.write(manifest, before)
    elif content == "\ud800":
        before.write_bytes(b"\xff\xfe{")
    else:
        before.write_text(content)
    assert cli_main(["recontar", str(tmp_path / "pacA"), "--antes", str(before)]) == 2
    err = capsys.readouterr().err
    assert "Traceback" not in err and "antes.json" in err


@pytest.mark.parametrize("change, message", [
    (lambda c: c.update(verdict="talvez"), "desconhecido"),                         # C5c
    (lambda c: c.update(verdict=TM.FAILED, terminou=False), "sem código de saída diferente de 0"),
    (lambda c: c.update(verdict=TM.UNPROVED, terminou=False, exit_code=3), "não «sem prova»"),
    (lambda c: c.update(exit_code="0"), "não é um número inteiro"),
])
def test_manifest_verdict_must_match_the_exit_code(tmp_path, change, message):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    manifest = TM.build([tmp_path / "pacA"])
    change(manifest["calculos"][0])
    with pytest.raises(TM.ManifestError, match=message):
        TM.load(TM.write(manifest, tmp_path / "m.json"))


def test_exit_code_file_longer_than_the_run_sh_writes_is_unreadable(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT}, code="0" + " " * 40)
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert calc["exit_code"] is None and calc["verdict"] == TM.UNPROVED


def test_file_cap_stops_at_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(TM, "MAX_FILES", 3)
    folder = _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT, "b.txt": "b"}, code="0")
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert len(calc["files"]) == 3 and calc["reasons"] == []             # exatamente no teto: lista completa
    (folder / "c.txt").write_text("c")
    calc = _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/04_dft")
    assert len(calc["files"]) == 3 and any("mais de 3 arquivos" in r for r in calc["reasons"])


def test_symlinked_molecule_folder_is_not_followed(tmp_path):
    _calc(tmp_path, "fora", "M_X", "04_dft", {"dft.out": ORCA_OUT})
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    (tmp_path / "pacA/M_LINK").symlink_to(tmp_path / "fora/M_X")
    assert [c["id"] for c in TM.build([tmp_path / "pacA"])["calculos"]] == ["pacA/M_N1/04_dft"]


def test_manifest_size_cap(tmp_path, monkeypatch):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    path = TM.write(TM.build([tmp_path / "pacA"]), tmp_path / "m.json")
    monkeypatch.setattr(TM, "MAX_MANIFEST_BYTES", path.stat().st_size - 1)
    with pytest.raises(TM.ManifestError, match="maior que"):
        TM.load(path)


@pytest.mark.parametrize("date", ["2000/01/01 \u009b31m", "2000/01/01 \u202eabc", "2000/01/01 \x85x"])
def test_xtb_end_line_with_control_or_bidi_is_not_proof(tmp_path, date):
    _calc(tmp_path, "pacA", "M_N1", "01_xtb", {"xtb.out": f"   * finished run on {date}\n"})
    assert _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/01_xtb")["proof"] is None


def test_cli_prints_folder_names_without_terminal_sequences(tmp_path, capsys):
    _calc(tmp_path, "pacA", "M\x1b[31mN1", "04_dft", {"dft.out": ORCA_OUT})
    assert cli_main(["manifesto-termino", str(tmp_path / "pacA")]) == 0
    text = capsys.readouterr().out
    assert "\x1b" not in text and "1 de 1 terminaram com prova" in text


def test_cli_manifest_exit_code_is_1_when_not_everything_is_proved(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    _calc(tmp_path, "pacA", "M_N2", "04_dft", {"dft.out": ORCA_OUT}, code="2")
    assert cli_main(["manifesto-termino", str(tmp_path / "pacA")]) == 1


def test_csv_with_a_repeated_flag_column_is_refused(tmp_path):
    table = tmp_path / "t.csv"
    table.write_text("id,convergiu,convergiu\na,,sim\n")
    assert F.check_csv(table, ["convergiu"]) == ["t.csv: a coluna de bandeira 'convergiu' aparece mais de uma vez no "
                                                 "cabeçalho."]


def test_csv_with_a_huge_field_is_exit_code_2(tmp_path, capsys, monkeypatch):
    table = tmp_path / "t.csv"
    table.write_text("id,convergiu\na," + "x" * 200_000 + "\n")
    with pytest.raises(F.FlagError, match="não é um CSV legível"):
        F.check_csv(table, ["convergiu"])
    assert cli_main(["validar-bandeiras", str(table), "--coluna", "convergiu"]) == 2
    assert "Traceback" not in capsys.readouterr().err
    monkeypatch.setattr(F, "MAX_FILE_BYTES", 10)
    with pytest.raises(F.FlagError, match="maior que"):
        F.check_csv(table, ["convergiu"])


# --------------------------------------------------------------------------- rodada 3 da revisão

def test_scan_outside_the_dimer_is_not_applicable_and_left_out_of_the_count(tmp_path, capsys):
    # C6: a varredura só roda no dímero; nos outros N o run.sh grava .not_applicable e sai com 0, sem scan.out
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    _calc(tmp_path, "pacA", "M_N1", "07_scan", {".not_applicable": "varredura só no dímero (N = 2)\n"})
    manifest = TM.build([tmp_path / "pacA"])
    scan = _one(manifest, "pacA/M_N1/07_scan")
    assert scan["verdict"] == TM.NOT_APPLICABLE and scan["terminou"] is False
    assert scan["reasons"] == ["o run.sh registrou que a etapa não se aplica (.not_applicable)"]
    assert manifest["contagem"] == {"terminaram": 1, "total": 1, "sem_prova": 0, "falharam": 0, "nao_se_aplica": 1}
    assert TM.load(TM.write(manifest, tmp_path / "m.json"))["contagem"] == manifest["contagem"]
    assert cli_main(["manifesto-termino", str(tmp_path / "pacA")]) == 0
    assert "1 de 1 terminaram com prova (0 sem prova, 0 falharam); 1 não se aplica(m)" in capsys.readouterr().out


@pytest.mark.parametrize("stage_dir, files, code, verdict", [
    ("07_scan", {".not_applicable": "x\n", "scan.out": "cortada\n"}, "0", TM.UNPROVED),   # rodou: precisa de prova
    ("07_scan", {".not_applicable": "x\n"}, "1", TM.FAILED),
    ("07_scan", {".not_applicable": "x\n"}, None, TM.UNPROVED),                         # sem código: não sai da conta
    ("04_dft", {".not_applicable": "x\n"}, "0", TM.UNPROVED),                           # só vale na varredura
])
def test_not_applicable_needs_the_scan_stage_exit_zero_and_no_output(tmp_path, stage_dir, files, code, verdict):
    _calc(tmp_path, "pacA", "M_N1", stage_dir, files, code=code)
    assert _one(TM.build([tmp_path / "pacA"]), f"pacA/M_N1/{stage_dir}")["verdict"] == verdict


def test_symlinked_not_applicable_marker_does_not_count(tmp_path):
    outside = tmp_path / "fora"
    outside.write_text("x\n")
    folder = _calc(tmp_path, "pacA", "M_N1", "07_scan", {})
    (folder / ".not_applicable").symlink_to(outside)
    assert _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/07_scan")["verdict"] == TM.UNPROVED


def test_not_applicable_with_a_nonzero_exit_code_is_refused_on_load(tmp_path):
    _calc(tmp_path, "pacA", "M_N1", "07_scan", {".not_applicable": "x\n"})
    manifest = TM.build([tmp_path / "pacA"])
    manifest["calculos"][0]["exit_code"] = 2
    with pytest.raises(TM.ManifestError, match="não se aplica"):
        TM.load(TM.write(manifest, tmp_path / "m.json"))


def test_previous_manifest_with_a_repeated_id_is_refused(tmp_path):
    # O5
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    manifest = TM.build([tmp_path / "pacA"])
    manifest["calculos"].append(dict(manifest["calculos"][0]))
    with pytest.raises(TM.ManifestError, match="mais de uma vez"):
        TM.load(TM.write(manifest, tmp_path / "m.json"))


def test_xtb_end_line_with_a_c0_control_is_not_proof(tmp_path):
    # O6: a faixa C0 da data do xtb também tem teste
    _calc(tmp_path, "pacA", "M_N1", "01_xtb", {"xtb.out": "   * finished run on 2000/01/01 \x1b[31m\n"})
    assert _one(TM.build([tmp_path / "pacA"]), "pacA/M_N1/01_xtb")["proof"] is None


def test_cli_recount_lists_forged_ids_and_reasons_without_terminal_sequences(tmp_path, capsys):
    # O6: ids de um --antes forjado (Saíram, Mudou) e motivos com nome de pasta passam por clean_text na tela
    _calc(tmp_path, "pacA", "M_N1", "04_dft", {"dft.out": ORCA_OUT})
    _calc(tmp_path, "pacA", "M\x1b]0;x\x07N2", "05_tddft", {}, code="0\n")
    manifest = TM.build([tmp_path / "pacA"])
    gone = dict(manifest["calculos"][0], id="pacA/\x1b[31mFORJADO\u202e/04_dft")
    changed = next(c for c in manifest["calculos"] if c["verdict"] == TM.PROVED)
    odd = next(c for c in manifest["calculos"] if "\x1b" in c["id"])      # pasta com OSC no nome: muda de veredito
    manifest["calculos"] = [gone, dict(changed, verdict=TM.UNPROVED, terminou=False),
                            dict(odd, verdict=TM.FAILED, exit_code=1)]
    before = TM.write(manifest, tmp_path / "antes.json")
    cli_main(["recontar", str(tmp_path / "pacA"), "--antes", str(before)])
    text = capsys.readouterr().out
    assert "FORJADO" in text and "Mudou: pacA/M_N1/04_dft" in text and "Saíram:" in text
    assert "Mudou: pacA/M]0;xN2/05_tddft: falhou → sem prova" in text
    assert not any(ch in text for ch in "\x1b\x07\u202e")
