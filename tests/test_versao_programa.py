"""Versão do programa no manifesto e aviso quando o mesmo programa aparece em versões diferentes num estudo.

Só dados sintéticos: estruturas didáticas (tiofeno e furano), saídas de xTB inventadas com números redondos e
versões fictícias (8.8.8 e 9.9.9). Nenhum programa de cálculo roda.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from polycalc.cli import main
from polycalc.parsers import execution, orca, xtb
from polycalc.pipeline import inputs, service
from polycalc.pipeline.schema import default_config

pytest.importorskip("rdkit")

CSV = ("mol_name,smiles_F*\n"
       "TH,[*:1]c1ccc([*:2])s1\n"
       "FUR,[*:1]c1ccc([*:2])o1\n")


def xtb_out(version: str | None) -> str:
    """Saída mínima no formato do xtb (valores inventados), com a versão fictícia no cabeçalho."""
    head = f"   * xtb version {version} (ficticia)\n\n" if version else ""
    return head + """\
          program call               : xtb input.xyz --gfn 2 --opt
    * Orbital Energies and Occupations

         #    Occupation            Energy/Eh            Energy/eV
      -------------------------------------------------------------
        10        2.0000           -0.4000000             -10.0000
        11        2.0000           -0.3500000              -9.5000 (HOMO)
        12                         -0.2500000              -7.0000 (LUMO)
        13                         -0.2000000              -5.5000
      -------------------------------------------------------------
                  HL-Gap            0.1000000 Eh            2.5000 eV

           -------------------------------------------------
          | TOTAL ENERGY              -10.000000000000 Eh   |
          | HOMO-LUMO GAP               2.500000000000 eV   |
           -------------------------------------------------
 * finished run on 2026/01/01 at 00:00:00.000
"""


def cli(capsys, *argv: str) -> tuple[int, dict, str]:
    code = main([*argv, "--json"])
    out, err = capsys.readouterr()
    return code, (json.loads(out) if out.strip() else {}), err


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("POLYCALC_DB_URL", raising=False)
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    return str(tmp_path / "dados")


def _package(capsys, home: str, tmp_path: Path, study: str, name: str) -> Path:
    off = {"enabled": False}
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"stages": {"xtb": {"enabled": True}, "stda": off, "dft": off, "tddft": off,
                                             "desc": off}}), encoding="utf-8")
    code, out, err = cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(config), "--n", "1",
                         "--nome", name)
    assert code == 0, err
    return Path(out["pacotes"][0]["pasta"])


def _ran(package: Path, version: str | None) -> None:
    """Simula o run.sh: xTB concluído com a saída sintética em cada oligômero."""
    for olig in json.loads((package / "manifest.json").read_text(encoding="utf-8"))["oligomers"]:
        stage = package / olig["dir"] / inputs.STAGE_DIRS["xtb"]
        stage.mkdir(parents=True, exist_ok=True)
        (stage / "xtb.out").write_text(xtb_out(version), encoding="utf-8")
        (stage / ".polycalc_status").write_text("completed\n")


def _study(capsys, home: str, tmp_path: Path) -> str:
    code, out, _ = cli(capsys, "estudo", "--home", home, "criar", "Versoes", "--codigo", "VER")
    assert code == 0
    polymers = tmp_path / "polimeros.csv"
    polymers.write_text(CSV, encoding="utf-8")
    assert cli(capsys, "estudo", "--home", home, "importar-polimeros", "VER", str(polymers))[0] == 0
    return out["estudo"]["uid"]


# --------------------------------------------------------------------------- leitura da versão

def test_program_version_reads_each_program_and_invents_nothing():
    assert execution.program_version("xtb", xtb_out("9.9.9")) == "9.9.9"
    assert execution.program_version("ORCA", "                         Program Version 9.9.9 -  RELEASE  -\n") == "9.9.9"
    assert execution.program_version("stda", "  Version 9.9 (ficticia)\n") == "9.9"
    assert execution.program_version("DFTB+", "|  DFTB+ release 99.1\n") == "99.1"
    assert execution.program_version("xtb", xtb_out(None)) is None, "saída sem versão: nada é inventado"
    assert execution.program_version("ProgramaDesconhecido", "Version 1.0\n") is None
    assert execution.program_version("xtb", "* xtb version 9.9.9\x1b[0m\n") == "9.9.9", "controle sai do texto"
    assert set(execution.STAGE_PROGRAM) == set(service.STAGE_OUTPUTS), "toda etapa com saída tem programa"


def test_program_version_matches_what_the_parser_stores(tmp_path):
    """O manifesto e o cálculo importado dizem a mesma versão."""
    out = tmp_path / "xtb.out"
    out.write_text(xtb_out("9.9.9"), encoding="utf-8")
    assert xtb.parse_xtb_run(out).metadata["xtb_version"] == execution.program_version("xtb", xtb_out("9.9.9"))
    text = "Program Version 9.9.9 -  RELEASE  -\n"
    assert orca.extract_version(text) == execution.program_version("ORCA", text)


# --------------------------------------------------------------------------- manifesto

def test_manifest_has_program_and_version(tmp_path):
    cfg = default_config()
    (tmp_path / "manifest.json").write_text(json.dumps({"polycalc_version": "0.0.0-ficticia"}), encoding="utf-8")
    ff = tmp_path / "A_N1" / "00_ff"
    ff.mkdir(parents=True)
    stage = tmp_path / "A_N1" / inputs.STAGE_DIRS["xtb"]
    stage.mkdir(parents=True)
    (stage / "xtb.out").write_text(xtb_out("9.9.9"), encoding="utf-8")
    rows = {r["etapa"]: r for r in csv.DictReader(
        service.write_calc_manifest(tmp_path, cfg, {"A_N1": "x"}).open(encoding="utf-8"))}
    assert (rows["xtb"]["programa"], rows["xtb"]["versao_programa"]) == ("xtb", "9.9.9")
    assert (rows["ff"]["programa"], rows["ff"]["versao_programa"]) == ("PolyCalc", "0.0.0-ficticia")
    (stage / "xtb.out").write_text(xtb_out(None), encoding="utf-8")
    rows = {r["etapa"]: r for r in csv.DictReader(
        service.write_calc_manifest(tmp_path, cfg, {"A_N1": "x"}).open(encoding="utf-8"))}
    assert (rows["xtb"]["programa"], rows["xtb"]["versao_programa"]) == ("xtb", ""), "sem versão na saída: vazia"
    assert service.stage_program(tmp_path / "nao-existe", "xtb") == {"name": "xtb", "version": None}


# --------------------------------------------------------------------------- aviso no estudo

def test_versions_that_differ_in_a_study_are_warned(home, tmp_path, capsys, neutral_presets):
    from sqlalchemy import select

    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database
    from polycalc.services.calculations import version_divergences

    study = _study(capsys, home, tmp_path)
    first = _package(capsys, home, tmp_path, study, "TH")
    _ran(first, "8.8.8")
    code, out, _ = cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(first))
    assert code == 0 and out["avisos_versao"] == [], "uma versão só: sem aviso"
    rows = list(csv.DictReader((first / "manifesto_calculos.csv").open(encoding="utf-8")))
    assert {r["versao_programa"] for r in rows if r["etapa"] == "xtb"} == {"8.8.8"}

    second = _package(capsys, home, tmp_path, study, "FUR")
    _ran(second, "9.9.9")
    code, out, _ = cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(second))
    warning = "Versões diferentes do xTB neste estudo: 8.8.8, 9.9.9. Compare valores só entre cálculos da mesma versão."
    assert code == 0 and out["avisos_versao"] == [warning]
    main(["estudo", "--home", home, "importar-saidas", study, str(second)])
    assert f"  VERSÃO: {warning}" in capsys.readouterr().out.splitlines()

    settings = load_settings(Path(home))
    db = Database(settings.db_url)
    with db.session() as s:
        pipe = service.get_pipeline(s, out["pipeline"])
        assert pipe.warnings.count(warning) == 1, "importar de novo troca o aviso, não repete"
        runs = s.scalars(select(CalculationRun).where(CalculationRun.superseded.is_not(True))).all()
        fur = [r for r in runs if r.software.get("version") == "9.9.9"]
        th = [r for r in runs if r.software.get("version") == "8.8.8"]
        assert fur and th
        assert all("outra versão (8.8.8)" in " ".join(r.warnings) for r in fur), "o cálculo novo diz as versões"
        assert not any("outra versão" in " ".join(r.warnings) for r in th), "o cálculo de antes não muda"
        project_id = pipe.project_id
        # Cálculo com falha ou substituído não conta: a versão dele não está em vigor.
        for r in th:
            r.superseded = True
        s.flush()
        assert version_divergences(s, project_id) == []
        for r in th:
            r.superseded, r.status = False, "failed"
        s.flush()
        assert version_divergences(s, project_id) == []
        for r in th:
            r.status = "completed"
        s.flush()
        assert version_divergences(s, project_id) == [warning]
        assert version_divergences(s, project_id + 1000) == [], "outro estudo não conta"


def test_other_study_with_another_version_is_not_warned(home, tmp_path, capsys, neutral_presets):
    study = _study(capsys, home, tmp_path)
    code, out, _ = cli(capsys, "estudo", "--home", home, "criar", "Outro", "--codigo", "OUT")
    other = out["estudo"]["uid"]
    polymers = tmp_path / "polimeros.csv"
    assert cli(capsys, "estudo", "--home", home, "importar-polimeros", "OUT", str(polymers))[0] == 0
    first = _package(capsys, home, tmp_path, study, "TH")
    _ran(first, "8.8.8")
    assert cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(first))[1]["avisos_versao"] == []
    second = _package(capsys, home, tmp_path, other, "TH")
    _ran(second, "9.9.9")
    code, out, _ = cli(capsys, "estudo", "--home", home, "importar-saidas", other, str(second))
    assert code == 0 and out["avisos_versao"] == []
    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database

    with Database(load_settings(Path(home)).db_url).session() as s:
        runs = [r for r in s.query(CalculationRun).all() if (r.software or {}).get("name") == "xtb"]
        assert len(runs) == 2 and not any("outra versão" in " ".join(r.warnings) for r in runs)


class _Ctx:
    job_uid = None

    def __init__(self) -> None:
        self.lines: list[str] = []

    def log(self, message: str) -> None:
        self.lines.append(message)

    def set_total(self, total: int) -> None:
        pass

    def progress(self, done: int, message: str | None = None) -> None:
        pass


def test_folder_import_logs_the_versions(home, tmp_path, capsys, neutral_presets):
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.services.calculations import task_import_folder

    study = _study(capsys, home, tmp_path)
    package = _package(capsys, home, tmp_path, study, "TH")
    _ran(package, "8.8.8")
    assert cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(package))[0] == 0
    folder = tmp_path / "pastas" / "TH_1" / "GFN-XTB2"
    folder.mkdir(parents=True)
    (folder / "TH_1.out").write_text(xtb_out("9.9.9"), encoding="utf-8")
    settings = load_settings(Path(home))
    ctx = _Ctx()
    status = task_import_folder(Database(settings.db_url), settings)(
        ctx, {"module": "xtb", "project_uid": study, "root": str(tmp_path / "pastas"), "copy_files": False})
    assert status == "completed_with_warnings"
    assert "Versões diferentes do xTB neste estudo: 8.8.8, 9.9.9. Compare valores só entre cálculos da mesma versão." \
        in ctx.lines


def test_version_order_reads_by_numbers_and_the_new_run_says_all_others(home, tmp_path, capsys, neutral_presets):
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.services.calculations import task_import_folder, version_list

    assert version_list({"12.0.1", "9.9.9", "6.0.1"}) == "6.0.1, 9.9.9, 12.0.1", "por números, não como texto"
    study = _study(capsys, home, tmp_path)
    for code, version in (("TH", "8.8.8"), ("FUR", "12.0.1")):
        package = _package(capsys, home, tmp_path, study, code)
        _ran(package, version)
        assert cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(package))[0] == 0
    folder = tmp_path / "pastas" / "TH_1" / "GFN-XTB2"
    folder.mkdir(parents=True)
    (folder / "TH_1.out").write_text(xtb_out("9.9.9"), encoding="utf-8")
    settings = load_settings(Path(home))
    ctx = _Ctx()
    task_import_folder(Database(settings.db_url), settings)(
        ctx, {"module": "xtb", "project_uid": study, "root": str(tmp_path / "pastas"), "copy_files": False})
    assert ("Versões diferentes do xTB neste estudo: 8.8.8, 9.9.9, 12.0.1. Compare valores só entre cálculos da mesma "
            "versão.") in ctx.lines
    from polycalc.db import CalculationRun

    with Database(settings.db_url).session() as s:
        new = [r for r in s.query(CalculationRun).all() if (r.software or {}).get("version") == "9.9.9"]
        assert len(new) == 1
        assert ("O estudo já tem cálculos do xTB em outras versões (8.8.8, 12.0.1); este é da versão 9.9.9."
                in " ".join(new[0].warnings))


def test_raw_version_with_control_characters_is_cleaned_everywhere(home, tmp_path, capsys, neutral_presets):
    """Saída forjada: ESC/BEL (título do terminal, limpar a tela) e 2 MB colados na versão. O terminal, o banco e o
    manifesto recebem o mesmo texto limpo e curto."""
    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database

    study = _study(capsys, home, tmp_path)
    first = _package(capsys, home, tmp_path, study, "TH")
    _ran(first, "8.8.8")
    assert cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(first))[0] == 0
    second = _package(capsys, home, tmp_path, study, "FUR")
    _ran(second, "9.9.9\x1b]0;titulo\x07\x1b[2J" + "9" * 2_000_000)
    main(["estudo", "--home", home, "importar-saidas", study, str(second)])
    printed = capsys.readouterr().out
    lines = [line for line in printed.splitlines() if line.startswith("  VERSÃO: ")]
    assert len(lines) == 1 and len(printed) < 20_000
    assert not any(ch in printed for ch in "\x1b\x07")
    with Database(load_settings(Path(home)).db_url).session() as s:
        stored = {(r.software or {}).get("version") for r in s.query(CalculationRun).all()}
        raw = {(r.run_metadata or {}).get("xtb_version") for r in s.query(CalculationRun).all()}
        pipe_warnings = [w for p in s.query(service.PipelineRun).all() for w in p.warnings or []]
    assert all(v is None or (len(v) <= execution.MAX_TEXT and v.isprintable()) for v in stored | raw)
    assert raw - {None} <= stored, "os metadados do parser guardam a mesma versão limpa"
    assert all(len(w) < 1000 and "\x1b" not in w for w in pipe_warnings)
    rows = list(csv.DictReader((second / "manifesto_calculos.csv").open(encoding="utf-8")))
    assert {r["versao_programa"] for r in rows if r["etapa"] == "xtb"} <= stored


def test_folder_import_reads_the_dftb_version_like_the_pipeline():
    from polycalc.services.calculations import software_from_metadata

    assert software_from_metadata("dftb", {"dftbplus_version": "99.1\x1b[0m"}) == {"name": "DFTB+", "version": "99.1"}
    assert software_from_metadata("dftb", {}) == {"name": "DFTB+", "version": None}, "sem versão: nada é inventado"
    assert execution.VERSION_PATTERNS["DFTB+"].search("|  DFTB+ release 99.1\n").group(1) == "99.1"


def _folder(tmp_path: Path, name: str, text: str) -> Path:
    root = tmp_path / name
    folder = root / "TH_1" / "GFN-XTB2"
    folder.mkdir(parents=True)
    (folder / "TH_1.out").write_text(text, encoding="utf-8")
    return root


def test_failed_run_in_another_version_does_not_warn_and_the_summary_alone_flags_the_import(
        home, tmp_path, capsys, neutral_presets, monkeypatch):
    """Cálculo com erro não entra na comparação nem recebe o aviso; a divergência que já existe no estudo basta para a
    importação por pasta terminar "com avisos", mesmo sem nenhum cálculo novo com aviso."""
    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database
    from polycalc.services import calculations as C
    from polycalc.services.calculations import task_import_folder

    study = _study(capsys, home, tmp_path)
    package = _package(capsys, home, tmp_path, study, "TH")
    _ran(package, "8.8.8")
    assert cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(package))[0] == 0
    settings = load_settings(Path(home))
    db = Database(settings.db_url)
    broken = _folder(tmp_path, "quebrada", "   * xtb version 9.9.9 (ficticia)\n\n * finished run (sem propriedades)\n")
    ctx = _Ctx()
    task_import_folder(db, settings)(ctx, {"module": "xtb", "project_uid": study, "root": str(broken),
                                           "copy_files": False})
    with db.session() as s:
        failed = [r for r in s.query(CalculationRun).all() if (r.software or {}).get("version") == "9.9.9"]
        assert [r.status for r in failed] == ["failed"]
        assert not any("outra versão" in w for w in failed[0].warnings or [])
    assert not any(line.startswith("Versões diferentes") for line in ctx.lines), "falha não conta como versão em vigor"

    other = _package(capsys, home, tmp_path, study, "FUR")
    _ran(other, "9.9.9")
    assert cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(other))[0] == 0
    no_version = _folder(tmp_path, "sem_versao", xtb_out(None))
    (no_version / "FUR_1" / "GFN-XTB2").mkdir(parents=True)
    (no_version / "FUR_1" / "GFN-XTB2" / "FUR_1.out").write_text(xtb_out(None), encoding="utf-8")
    real_parse = C.parse_folder

    def quiet_parse(*args, **kwargs):  # a saída sintética é mínima: tira os avisos dela (dipolo, quadrupolo)
        parsed, roles, elements = real_parse(*args, **kwargs)
        parsed.warnings.clear()
        return parsed, roles, elements

    monkeypatch.setattr(C, "parse_folder", quiet_parse)
    ctx = _Ctx()
    status = task_import_folder(db, settings)(ctx, {"module": "xtb", "project_uid": study, "root": str(no_version),
                                                    "copy_files": False})
    assert [line.split(": ")[1].split(" ")[0] for line in ctx.lines if " N=1: " in line] == ["completed"] * 2, ctx.lines
    assert status == "completed_with_warnings", "só a divergência do estudo já pede atenção"
