"""Teste de sensibilidade à partida da otimização xTB (pedido 0320, item 7; opção ``sensitivity_shift_deg``).

Só moléculas genéricas (tertiofeno gerado aqui pelo RDKit) e saídas de xtb escritas à mão ou por um xtb falso que
copia a entrada; nenhum programa de química roda e nenhum número vem de cálculo.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from polycalc.chem import torsions as T
from polycalc.pipeline import gates, inputs
from polycalc.pipeline import sensitivity as SENS
from polycalc.pipeline.schema import default_config

pytest.importorskip("rdkit")
from rdkit import Chem  # noqa: E402
from rdkit.Chem import AllChem  # noqa: E402

TERTIOFENO = "c1ccc(s1)-c1ccc(s1)-c1cccs1"
SHIFT = 20.0
ON = {"sensitivity_shift_deg": SHIFT}


def _geometry() -> T.Geometry:
    mol = Chem.AddHs(Chem.MolFromSmiles(TERTIOFENO))
    assert AllChem.EmbedMolecule(mol, randomSeed=11) == 0
    conf = mol.GetConformer()
    rows = [f"{a.GetSymbol()} {conf.GetAtomPosition(i).x:.6f} {conf.GetAtomPosition(i).y:.6f} "
            f"{conf.GetAtomPosition(i).z:.6f}" for i, a in enumerate(mol.GetAtoms())]
    return T.read_xyz(("\n".join([str(mol.GetNumAtoms()), "sintetica", *rows]) + "\n").encode())


GEO = _geometry()
XYZ = T.write_xyz(GEO.symbols, GEO.coords, "sintetica")
LINES = SENS.torsion_lines(XYZ)
ROWS = [tuple(int(t) for t in line.partition(":")[0].split()) for line in LINES.splitlines()[1:]]


def _shifted(tmp_path: Path, deg: float = SHIFT, lines: str = LINES) -> subprocess.CompletedProcess:
    (tmp_path / "xtbopt.xyz").write_text(XYZ)
    (tmp_path / inputs.SENS_TORSIONS).write_text(lines)
    return subprocess.run([sys.executable, "-I", "-", "xtbopt.xyz", inputs.SENS_TORSIONS, f"{deg:g}"],
                          input=inputs.SHIFT_TORSIONS_PY, text=True, capture_output=True, cwd=tmp_path)


# --------------------------------------------------------------------------- opção e script da etapa


@pytest.mark.parametrize("value, want", [(None, 0.0), (0, 0.0), ("", 0.0), ("abc", 0.0), (-5, 0.0), (90.5, 0.0),
                                         (float("nan"), 0.0), (float("inf"), 0.0), (20, 20.0), ("15", 15.0),
                                         (90, 90.0)])
def test_deslocamento_so_vale_entre_zero_e_noventa(value, want):
    assert inputs.sensitivity_shift({"sensitivity_shift_deg": value}) == want
    assert inputs.sensitivity_shift({}) == 0.0


def test_desligado_o_script_da_etapa_nao_muda_e_ligado_ganha_o_bloco():
    prm = {**default_config()["stages"]["xtb"]["params"], "vipea": True}
    assert default_config()["stages"]["xtb"]["params"]["sensitivity_shift_deg"] == 0
    base = inputs.xtb_stage_script(prm)
    assert "POLYCALC_SHIFT" not in base and inputs.SENS_DIR not in base.split()
    on = inputs.xtb_stage_script({**prm, **ON})
    assert "POLYCALC_SHIFT" in on and inputs.SHIFT_TORSIONS_PY.rstrip("\n") in on
    assert f"mkdir -p {inputs.SENS_DIR}/control {inputs.SENS_DIR}/shifted" in on
    assert inputs.xtb_flags(prm, opt=True) in on.split("POLYCALC_SHIFT")[-1]  # mesmo método e critério da etapa
    # extra: o bloco vem antes do IP/EA e nunca derruba a etapa
    assert on.index("POLYCALC_SHIFT") < on.index("--vipea") and inputs.BUSY_OR_GO in on.split("POLYCALC_SHIFT")[-1]


def test_g_xtb_nao_tem_o_teste():
    prm = {**default_config()["stages"]["xtb"]["params"], "method": "gxtb"}
    assert inputs.xtb_stage_script({**prm, **ON}) == inputs.xtb_stage_script(prm)


def test_run_sh_com_o_teste_ligado_e_bash_valido():
    if shutil.which("bash") is None:
        pytest.skip("bash não encontrado")
    config = default_config()
    config["stages"]["xtb"]["params"].update(ON)
    run_sh = inputs.run_script("PIPE-S", "0", "agora", config, ["P_N3"], {"P_N3": 0})
    assert "POLYCALC_SHIFT" in run_sh
    assert subprocess.run(["bash", "-n"], input=run_sh, text=True, capture_output=True).returncode == 0


def test_bloco_do_script_limpa_parte_da_geometria_aceita_e_limpa_na_falha():
    """Censor (#98 r1): as três linhas que nenhum outro teste segurava, na ordem do bloco."""
    prm = {**default_config()["stages"]["xtb"]["params"], **ON}
    block = inputs.xtb_stage_script(prm).splitlines()
    start = next(i for i, line in enumerate(block) if line.startswith("# Teste de sensibilidade à partida"))
    assert block[start + 1] == f"rm -rf {inputs.SENS_DIR}"                       # não sobra teste velho
    assert block[start + 3] == (f"  mkdir -p {inputs.SENS_DIR}/control {inputs.SENS_DIR}/shifted; "
                                f"cp xtbopt.xyz {inputs.SENS_DIR}/control/input.xyz")  # controle = geometria aceita
    fail = next(line for line in block[start:] if "teste não rodou" in line)
    assert fail.endswith(f"rm -rf {inputs.SENS_DIR}; fi")                         # falha: nada pela metade


def test_relatorio_volta_da_maquina_de_calculo():
    from polycalc.pipeline import environment

    for level in ("summary", "important"):
        assert inputs.SENS_TORSIONS in environment.FETCH_PATTERNS[level]


# --------------------------------------------------------------------------- torções e deslocamento


def test_torcoes_do_esqueleto_com_o_lado_que_gira():
    assert LINES.splitlines()[0] == SENS.HEADER and "base 0" in SENS.HEADER   # pedido 0320, item 8
    assert len(ROWS) == 2
    skeleton = [tuple(t["atomos"]) for t in T.inter_ring_torsions(GEO)]
    assert ROWS == skeleton
    for line, (_a, b, c, _d) in zip(LINES.splitlines()[1:], ROWS):
        moving = {int(i) for i in line.partition(":")[2].split()}
        assert c in moving and b not in moving


def test_sem_torcao_entre_aneis_ou_xyz_ruim_nao_ha_lista():
    assert SENS.torsion_lines("3\nagua\nO 0 0 0\nH 0.96 0 0\nH -0.24 0.93 0\n") == ""
    assert SENS.torsion_lines("isto não é xyz") == ""


def test_deslocamento_gira_cada_torcao_do_mesmo_angulo_e_preserva_as_ligacoes(tmp_path):
    run = _shifted(tmp_path)
    assert run.returncode == 0, run.stderr
    out = T.read_xyz(run.stdout.encode())
    assert out.symbols == GEO.symbols and T.bond_set(out.adj) == T.bond_set(GEO.adj)
    for row in ROWS:
        assert math.isclose(T.wrap(T.measure(out.coords, row) - T.measure(GEO.coords, row)), SHIFT, abs_tol=1e-4)
    # comprimentos de ligação iguais: rotação rígida
    for a, b in T.bond_set(GEO.adj):
        assert math.isclose(math.dist(out.coords[a], out.coords[b]), math.dist(GEO.coords[a], GEO.coords[b]),
                            abs_tol=1e-5)


@pytest.mark.parametrize("lines", ["", SENS.HEADER + "\n", SENS.HEADER + "\n0 1 2 3 :\n",
                                   SENS.HEADER + "\n0 1 2 3 : 1 2\n", SENS.HEADER + "\n0 1 2 9999 : 2\n",
                                   SENS.HEADER + "\nlixo\n",
                                   "\n".join(LINES.splitlines()[1:]) + "\n",                  # sem a base declarada
                                   LINES.replace("base 0", "base 1")])
def test_lista_que_nao_serve_falha_sem_escrever_geometria(tmp_path, lines):
    run = _shifted(tmp_path, lines=lines)
    assert run.returncode != 0 and run.stdout == ""


# --------------------------------------------------------------------------- relatório


def _end(folder: Path, xyz: str, energy: str = "-10.000000000000", gap: str = "3.000000",
         converged: bool = True) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "xtbopt.xyz").write_text(xyz)
    (folder / "xtb.out").write_text(("   GEOMETRY OPTIMIZATION CONVERGED AFTER 5 ITERATIONS\n" if converged else "")
                                    + f"          | TOTAL ENERGY  {energy} Eh   |\n"
                                    + f"         | HOMO-LUMO GAP  {gap} eV   |\n"
                                    + " total:\n * wall-time:     0 d,  0 h,  1 min, 40.000 sec\n")


def _stage(tmp_path: Path, shifted_xyz: str | None = None, **shifted) -> Path:
    stage = tmp_path / "01_xtb"
    stage.mkdir()
    (stage / inputs.SENS_TORSIONS).write_text(LINES)
    if shifted_xyz is None:
        run = _shifted(tmp_path / "01_xtb")
        assert run.returncode == 0, run.stderr
        shifted_xyz = run.stdout
    _end(stage / inputs.SENS_DIR / "control", XYZ)
    _end(stage / inputs.SENS_DIR / "shifted", shifted_xyz, **shifted)
    return stage


def test_relatorio_compara_a_deslocada_com_o_controle(tmp_path):
    stage = _stage(tmp_path, energy="-10.001000000000", gap="2.900000")         # valores inventados
    got = SENS.summarize(tmp_path, stage, ON)
    assert got["state"] == "ok" and got["shift_deg"] == SHIFT and got["n_torsions"] == 2
    assert got["control_converged"] is True and got["shifted_converged"] is True
    assert math.isclose(got["dihedral_mean_abs_deg"], SHIFT, abs_tol=0.01)
    assert math.isclose(got["dihedral_max_abs_deg"], SHIFT, abs_tol=0.01)
    assert got["delta_energy_kcal_mol"] == round(-0.001 * SENS.EH_TO_KCAL_MOL, 3)
    assert got["delta_gap_eV"] == -0.1


def test_mesma_geometria_final_da_desvio_zero(tmp_path):
    got = SENS.summarize(tmp_path, _stage(tmp_path, XYZ), ON)
    assert (got["state"], got["dihedral_max_abs_deg"], got["delta_energy_kcal_mol"], got["delta_gap_eV"]) == (
        "ok", 0.0, 0.0, 0.0)


def test_desligado_ou_sem_lista_nao_ha_relatorio(tmp_path):
    stage = _stage(tmp_path)
    assert SENS.summarize(tmp_path, stage, {"sensitivity_shift_deg": 0}) is None
    (stage / inputs.SENS_TORSIONS).unlink()
    assert SENS.summarize(tmp_path, stage, ON) is None


def test_sem_convergir_fica_incompleto_e_diz_qual(tmp_path):
    stage = _stage(tmp_path, converged=False)
    (stage / inputs.SENS_DIR / "control" / "NOT_CONVERGED").write_text("")
    got = SENS.summarize(tmp_path, stage, ON)
    assert got["state"] == "incomplete" and got["note"] == "o controle e a deslocada não convergiram"
    assert "dihedral_mean_abs_deg" not in got


def test_ligacoes_diferentes_nao_viram_numero(tmp_path):
    lines = XYZ.splitlines()
    h = next(i for i, s in enumerate(GEO.symbols) if s == "H")
    lines[2 + h] = "H 50.0 50.0 50.0"                                             # hidrogênio que saiu da molécula
    got = SENS.summarize(tmp_path, _stage(tmp_path, "\n".join(lines) + "\n"), ON)
    assert got["state"] == "incomplete" and "ligações diferentes" in got["note"]


def test_atomos_diferentes_nao_viram_numero(tmp_path):
    other = T.write_xyz(GEO.symbols[:-1], GEO.coords[:-1], "sem um H")
    got = SENS.summarize(tmp_path, _stage(tmp_path, other), ON)
    assert got["state"] == "incomplete" and "mesmos átomos" in got["note"]


def test_teste_que_nao_rodou_explica_onde_olhar(tmp_path):
    stage = _stage(tmp_path)
    shutil.rmtree(stage / inputs.SENS_DIR)
    got = SENS.summarize(tmp_path, stage, ON)
    assert got["state"] == "incomplete" and "run.ps1" in got["note"] and "xtb.err" in got["note"]


def test_lista_so_com_cabecalho_fica_incompleta_sem_erro(tmp_path):
    """Censor (#98 r1): antes, ZeroDivisionError derrubava a importação do pacote inteiro."""
    stage = _stage(tmp_path)
    (stage / inputs.SENS_TORSIONS).write_text(SENS.HEADER + "\n")
    assert SENS.summarize(tmp_path, stage, ON) == {"state": "incomplete", "shift_deg": SHIFT,
                                                   "note": "lista de torções vazia"}


def test_diferenca_que_estoura_vira_none_e_o_relatorio_continua_json(tmp_path):
    import json

    huge = "9" * 308 + ".0"                                                        # finito, perto do teto do float
    got = SENS.summarize(tmp_path, _stage(tmp_path, energy=huge, gap=huge), ON)
    assert got["state"] == "ok" and got["delta_energy_kcal_mol"] is None and got["delta_gap_eV"] is not None
    json.dumps(got, allow_nan=False)
    other = tmp_path / "b"
    other.mkdir()
    got = SENS.summarize(other, _stage(other, energy="9" * 400 + ".0"), ON)       # infinito já na leitura
    assert got["delta_energy_kcal_mol"] is None
    json.dumps(got, allow_nan=False)


def test_duas_torcoes_com_desvios_diferentes_dao_media_e_maxima_diferentes(tmp_path):
    one = SENS.HEADER + "\n" + LINES.splitlines()[1] + "\n"                       # só a primeira torção gira
    work = tmp_path / "w"
    work.mkdir()
    run = _shifted(work, lines=one)
    assert run.returncode == 0, run.stderr
    got = SENS.summarize(tmp_path, _stage(tmp_path, run.stdout), ON)
    assert math.isclose(got["dihedral_max_abs_deg"], SHIFT, abs_tol=0.01)
    assert math.isclose(got["dihedral_mean_abs_deg"], SHIFT / 2, abs_tol=0.01)


def test_torcao_dentro_de_ciclo_nao_entra_na_lista(monkeypatch):
    benzene = T.read_xyz(b"6\nanel\nC 1.39 0 0\nC 0.695 1.204 0\nC -0.695 1.204 0\nC -1.39 0 0\n"
                         b"C -0.695 -1.204 0\nC 0.695 -1.204 0\n")
    monkeypatch.setattr(T, "inter_ring_torsions", lambda geo: [{"atomos": [0, 1, 2, 3]}])
    assert SENS.torsion_lines(T.write_xyz(benzene.symbols, benzene.coords, "anel")) == ""


def test_pasta_sens_como_atalho_ou_arquivo_grande_nao_sao_lidos(tmp_path, monkeypatch):
    stage = _stage(tmp_path)
    real = tmp_path / "sens_real"
    (stage / inputs.SENS_DIR).rename(real)
    (stage / inputs.SENS_DIR).symlink_to(real, target_is_directory=True)
    got = SENS.summarize(tmp_path, stage, ON)
    assert got["state"] == "incomplete" and "não rodou" in got["note"]
    monkeypatch.setattr(SENS, "MAX_READ_BYTES", 10)                               # acima do teto: nem a lista é lida
    assert SENS.summarize(tmp_path, stage, ON) is None


def test_lista_ilegivel_fica_incompleta(tmp_path):
    stage = _stage(tmp_path)
    (stage / inputs.SENS_TORSIONS).write_text(SENS.HEADER + "\n0 1 2 3 : x\n")
    assert SENS.summarize(tmp_path, stage, ON) == {"state": "incomplete", "shift_deg": SHIFT,
                                                   "note": "lista de torções ilegível"}
    (stage / inputs.SENS_TORSIONS).write_text("\n".join(LINES.splitlines()[1:]) + "\n")
    assert SENS.summarize(tmp_path, stage, ON) == {"state": "incomplete", "shift_deg": SHIFT,
                                                   "note": "lista de torções sem a base dos índices"}


def test_atalho_para_fora_do_pacote_nao_e_lido(tmp_path):
    outside = tmp_path / "fora"
    _end(outside, XYZ)
    root = tmp_path / "pacote"
    root.mkdir()
    stage = _stage(root)
    target = stage / inputs.SENS_DIR / "shifted" / "xtbopt.xyz"
    target.unlink()
    target.symlink_to(outside / "xtbopt.xyz")
    got = SENS.summarize(root, stage, ON)
    assert got["state"] == "incomplete" and got["shifted_converged"] is False
    assert got["note"] == "a deslocada não convergiu"                              # Venustas (#98 r1): sem ":" duplo


def test_tempo_do_teste_nao_entra_no_tempo_da_etapa(tmp_path):
    stage = _stage(tmp_path)
    _end(stage, XYZ)                                                               # a etapa: 100 s inventados
    checks = gates.gate_xtb(stage, {}, {})["checks"]
    assert checks["walltime_s"] == 100.0                                           # sem os 200 s do controle e da deslocada


# --------------------------------------------------------------------------- etapa de verdade, com xtb falso


def test_run_sh_desloca_e_reotimiza_as_duas_copias(tmp_path):
    """Corpo da etapa xTB no bash com um xtb falso que devolve a entrada: o teste roda e o relatório mede o deslocamento."""
    if shutil.which("bash") is None:
        pytest.skip("bash não encontrado")
    prm = {**default_config()["stages"]["xtb"]["params"], **ON, "hessian_max_n": 0, "vipea": False,
           "quad_centered": False}
    fake = tmp_path / "xtb_falso.sh"
    fake.write_text("#!/usr/bin/env bash\n"
                    'in="$1"; shift\n'
                    'case " $* " in *" --opt "*) cp "$in" xtbopt.xyz; echo "GEOMETRY OPTIMIZATION CONVERGED";; esac\n'
                    'echo "TOTAL ENERGY -1.0 Eh"\necho "HOMO-LUMO GAP 2.0 eV"\n')
    fake.chmod(0o755)
    script = inputs.RUN_HEADER.format(uid="PIPE-S", version="0", created="agora") + (
        "stage_xtb() {\n" + inputs._indent_stage(inputs.xtb_stage_script(prm)) + "\n}\n"
        'run_stage P_N3 01_xtb "" stage_xtb\n')
    stage = tmp_path / "P_N3" / "01_xtb"
    stage.mkdir(parents=True)
    (tmp_path / "P_N3" / "00_ff").mkdir()
    (tmp_path / "P_N3" / "00_ff" / "geom.xyz").write_text(XYZ)
    (stage / inputs.SENS_TORSIONS).write_text(LINES)
    (tmp_path / "run.sh").write_text(script)
    path = f"{os.path.dirname(sys.executable)}:/usr/bin:/bin"
    run = subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True,
                         env={"PATH": path, "XTB": str(fake)})
    err = (stage / "xtb.err").read_text(errors="replace") if (stage / "xtb.err").exists() else ""
    got = SENS.summarize(tmp_path, stage, ON)
    assert got and got["state"] == "ok", run.stdout + run.stderr + err
    assert math.isclose(got["dihedral_mean_abs_deg"], SHIFT, abs_tol=0.01)
    assert got["delta_energy_kcal_mol"] == 0.0 and got["delta_gap_eV"] == 0.0
    assert (stage / ".polycalc_status").read_text().strip() == "completed"


# --------------------------------------------------------------------------- API e pacote


def test_api_so_repassa_campos_conferidos():
    from polycalc.services.calculations import _start_sensitivity

    assert _start_sensitivity(None) is None and _start_sensitivity({"state": "outro"}) is None
    odd = {"state": "ok", "shift_deg": True, "n_torsions": -1, "dihedral_mean_abs_deg": float("nan"),
           "dihedral_max_abs_deg": "2", "delta_energy_kcal_mol": float("inf"), "delta_gap_eV": 0.5,
           "note": "x" * 500, "extra": "<b>nao</b>"}
    assert _start_sensitivity(odd) == {"state": "ok", "shift_deg": None, "n_torsions": None,
                                       "dihedral_mean_abs_deg": None, "dihedral_max_abs_deg": None,
                                       "delta_energy_kcal_mol": None, "delta_gap_eV": 0.5, "note": "x" * 200}


def test_pacote_lista_as_torcoes_e_a_importacao_leva_o_relatorio_ao_calculo(tmp_path):
    """Pacote sintético (tertiofeno do construtor por unidades): o build grava a lista; a importação lê sens/."""
    from sqlalchemy import select

    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.pipeline import service
    from polycalc.runners import InlineRunner
    from polycalc.services import structures as S
    from polycalc.services.calculations import run_dict

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        project_uid = S.create_project(s, {"name": "Partida", "code": "SP1"}).uid
    off = {"enabled": False}
    cfg = {"stages": {"oligomer": {"enabled": True, "params": {"n_units": [3]}},
                      "ff": {"enabled": True, "params": {"builder": "units", "method": "UFF", "dihedral": "anti",
                                                         "seed": 7}},
                      "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0, "hessian_max_n": 0, **ON}},
                      "stda": off, "dft": off, "tddft": off, "dftb": off, "md": off, "scan": off, "desc": off}}
    pipe = service.start_pipeline(db, settings, InlineRunner(db), {
        "project_uid": project_uid, "name": "Partida", "smiles": "[*:1]c1ccc([*:2])s1", "mode": "package",
        "config": cfg})
    pkg = Path(pipe["package_dir"])
    mol_dir = next(iter(pipe["molecule_dirs"]))
    stage = pkg / mol_dir / "01_xtb"
    listed = (stage / inputs.SENS_TORSIONS).read_text()
    assert listed.splitlines()[0] == SENS.HEADER and len(listed.splitlines()) == 3
    geom = (pkg / mol_dir / "00_ff" / "geom.xyz").read_text(encoding="utf-8")
    (stage / "xtbopt.xyz").write_text(geom, encoding="utf-8")
    (stage / "xtb.out").write_text(
        "      * xtb version 6.6.1\n   GEOMETRY OPTIMIZATION CONVERGED AFTER 5 ITERATIONS\n"
        "          | TOTAL ENERGY  -10.0000000000 Eh   |\n"
        "         | HOMO-LUMO GAP               3.000000 eV   |\n", encoding="utf-8")
    (stage / ".polycalc_status").write_text("completed\n")
    run = subprocess.run([sys.executable, "-I", "-", "xtbopt.xyz", inputs.SENS_TORSIONS, f"{SHIFT:g}"],
                         input=inputs.SHIFT_TORSIONS_PY, text=True, capture_output=True, cwd=stage)
    assert run.returncode == 0, run.stderr
    _end(stage / inputs.SENS_DIR / "control", geom)
    _end(stage / inputs.SENS_DIR / "shifted", run.stdout, energy="-10.002000000000")   # inventado
    imported = service.import_results(db, settings, pipe["uid"], pkg, announce=False)
    with db.session() as s:
        xtb = s.scalars(select(CalculationRun).where(CalculationRun.uid.in_(imported["imported"]),
                                                     CalculationRun.module == "xtb")).one()
        shown = run_dict(xtb)["start_sensitivity"]
    assert shown["state"] == "ok" and shown["n_torsions"] == 2
    assert math.isclose(shown["dihedral_mean_abs_deg"], SHIFT, abs_tol=0.01)
    assert shown["delta_energy_kcal_mol"] == round(-0.002 * SENS.EH_TO_KCAL_MOL, 3)
