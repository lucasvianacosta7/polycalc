"""Portão de reprodutibilidade: job 0 antes do primeiro lote num perfil (pedido 0830, item 1).

Só dados fictícios: a "saída do ORCA" é montada aqui com números inventados; nenhum programa de química roda.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from polycalc.cli import main as cli_main
from polycalc.pipeline import environment as env
from polycalc.pipeline import repro_compare as RC
from polycalc.pipeline import repro_gate as G
from polycalc.pipeline import service as P
from polycalc.services.errors import ServiceError

ATOMS = [("O", 0.0, 0.0, 0.1), ("H", 0.0, 0.75, -0.45), ("H", 0.0, -0.75, -0.45)]
FREQS = [1600.0, 3650.0, 3750.0]
INPUT = "! HF STO-3G Opt Freq\n* xyz 0 1\nO 0.0 0.0 0.1\nH 0.0 0.75 -0.45\nH 0.0 -0.75 -0.45\n*\n"


def orca_out(energy=-75.0, atoms=ATOMS, freqs=FREQS, normal=True, version="9.9.9") -> str:
    """Saída de mentira com os blocos que o comparador lê (os valores não são de cálculo nenhum)."""
    geo = "\n".join(f"  {el}  {x: .6f}  {y: .6f}  {z: .6f}" for el, x, y, z in atoms)
    modes = "\n".join(f"   {i}:       0.00 cm**-1" for i in range(6))
    modes += "\n" + "\n".join(f"   {i + 6}:    {f:8.2f} cm**-1" for i, f in enumerate(freqs))
    return "\n".join([
        f"                                 Program Version {version} -  RELEASE  -",
        "---------------------------------", "CARTESIAN COORDINATES (ANGSTROEM)", "---------------------------------",
        "  O  0.000000  0.000000  0.200000", "  H  0.000000  0.800000 -0.500000", "  H  0.000000 -0.800000 -0.500000",
        "", "FINAL SINGLE POINT ENERGY      -74.000000000",
        "---------------------------------", "CARTESIAN COORDINATES (ANGSTROEM)", "---------------------------------",
        geo, "",
        f"FINAL SINGLE POINT ENERGY     {energy:.9f}", "",
        "-----------------------", "VIBRATIONAL FREQUENCIES", "-----------------------", "", modes, "",
        "------------", "NORMAL MODES", "------------", "",
        "****ORCA TERMINATED NORMALLY****" if normal else "ABORTING THE RUN", ""])


def rotated(atoms, angle=0.7, shift=(1.0, -2.0, 3.0)):
    c, s = math.cos(angle), math.sin(angle)
    return [(el, c * x - s * y + shift[0], s * x + c * y + shift[1], z + shift[2]) for el, x, y, z in atoms]


@pytest.fixture()
def ref_files(tmp_path):
    inp, out = tmp_path / "ref.inp", tmp_path / "ref.out"
    inp.write_text(INPUT, encoding="utf-8")
    out.write_text(orca_out(), encoding="utf-8")
    return inp, out


# --------------------------------------------------------------------------- #
# Comparador (roda sozinho no computador de cálculo)
# --------------------------------------------------------------------------- #

def test_parse_orca_reads_the_last_blocks():
    got = RC.parse_orca(orca_out())
    assert got["versao"] == "9.9.9" and got["terminou_normalmente"] and got["energia_Eh"] == -75.0
    assert [a[0] for a in got["geometria"]] == ["O", "H", "H"] and got["geometria"][1][2] == 0.75
    assert got["frequencias_cm1"] == FREQS  # os seis 0.00 de translação/rotação ficam de fora


def test_rmsd_is_invariant_to_rotation_and_matches_kabsch():
    from polycalc.pipeline.geometry_store import rmsd as kabsch

    assert RC.rmsd(ATOMS, rotated(ATOMS)) == pytest.approx(0.0, abs=1e-7)
    moved = [("O", 0.02, -0.01, 0.12), ("H", 0.01, 0.79, -0.43), ("H", -0.03, -0.72, -0.47)]
    xyz = lambda atoms: f"{len(atoms)}\n\n" + "\n".join(f"{e} {x} {y} {z}" for e, x, y, z in atoms) + "\n"  # noqa: E731
    assert RC.rmsd(ATOMS, rotated(moved)) == pytest.approx(kabsch(xyz(ATOMS), xyz(moved)), abs=1e-8)
    assert RC.rmsd(ATOMS, [("N", *ATOMS[0][1:]), *ATOMS[1:]]) is None
    assert RC.rmsd(ATOMS, ATOMS[:2]) is None


def expected(**over):
    base = {"energia_Eh": -75.0, "geometria": [list(a) for a in ATOMS], "frequencias_cm1": FREQS,
            "tolerancias": {"energia_Eh": 1e-5, "rmsd_A": 0.01, "frequencia_cm1": 2.0}}
    return {**base, **over}


def test_compare_passes_within_tolerances_and_says_why_it_fails():
    ok = RC.compare(RC.parse_orca(orca_out(energy=-75.000004, atoms=rotated(ATOMS), freqs=[1601.0, 3650.0, 3749.0])),
                    expected())
    assert ok["passou"] and [c["passou"] for c in ok["checagens"]] == [True, True, True]

    bad = RC.compare(RC.parse_orca(orca_out(energy=-75.001)), expected())
    assert not bad["passou"] and bad["motivos"][0].startswith("energia: diferença 0.001 Eh acima")

    freq = RC.compare(RC.parse_orca(orca_out(freqs=[1600.0, 3650.0])), expected())
    assert not freq["passou"] and "2 modos na saída, 3 na referência" in freq["motivos"][0]

    stopped = RC.compare(RC.parse_orca(orca_out(normal=False)), expected())
    assert not stopped["passou"] and "não terminou normalmente" in stopped["motivos"][0]


def test_compare_skips_what_the_reference_does_not_have():
    got = RC.compare(RC.parse_orca(orca_out()), {"energia_Eh": -75.0})
    assert got["passou"] and [c["nome"] for c in got["checagens"]] == ["energia"]
    assert RC.tolerances({"tolerancias": {"rmsd_A": -1, "energia_Eh": "x"}}) == RC.DEFAULT_TOLERANCES


def test_main_writes_verdict_and_exit_code(tmp_path):
    (tmp_path / "esperado.json").write_text(json.dumps(expected(cobre=["energia"], nao_cobre=["TD-DFT"])))
    (tmp_path / "ref.out").write_text(orca_out())
    args = [str(tmp_path / n) for n in ("ref.out", "esperado.json", "portao.json")]
    assert RC.main(args) == 0
    verdict = json.loads((tmp_path / "portao.json").read_text())
    assert verdict["passou"] and verdict["nao_cobre"] == ["TD-DFT"]
    text = (tmp_path / "portao.txt").read_text()
    assert "PASSOU" in text and "Não cobre: TD-DFT" in text

    (tmp_path / "ref.out").unlink()
    assert RC.main(args) == 1
    assert "não existe" in json.loads((tmp_path / "portao.json").read_text())["motivos"][0]
    assert RC.main(args[:2]) == 2
    assert sorted(f.name for f in tmp_path.iterdir()) == ["esperado.json", "portao.json", "portao.txt"]  # sem .tmp


def test_main_swaps_the_verdict_in_one_step(tmp_path, monkeypatch):
    """O portao.json final só aparece pelo os.replace: nunca é aberto para escrita no lugar."""
    (tmp_path / "esperado.json").write_text(json.dumps(expected()))
    (tmp_path / "ref.out").write_text(orca_out())
    opened, real_open = [], open

    def spy(path, mode="r", *a, **k):
        if "w" in mode:
            opened.append(os.path.basename(str(path)))
        return real_open(path, mode, *a, **k)

    monkeypatch.setattr("builtins.open", spy)
    assert RC.main([str(tmp_path / n) for n in ("ref.out", "esperado.json", "portao.json")]) == 0
    assert opened == ["portao.txt.tmp", "portao.json.tmp"]
    assert json.loads((tmp_path / "portao.json").read_text())["passou"] is True


@pytest.mark.parametrize("raw,passed", [('{"passou": true}', True), ('{"passou": "true"}', False),
                                        ('{"passou": 1}', False), ('{"passou": false}', False)])
def test_read_verdict_only_accepts_a_real_true(raw, passed):
    class Conn:
        def run(self, command, timeout=120):
            return 0, raw, ""

    assert G.read_verdict(Conn(), "/scratch/x")["passou"] is passed


# --------------------------------------------------------------------------- #
# Referência e registro (pasta de dados, fora do git)
# --------------------------------------------------------------------------- #

def test_reference_is_created_from_a_checked_run_and_validated(tmp_path, ref_files):
    home = tmp_path / "home"
    home.mkdir()
    assert G.load_reference(home) is None  # sem referência: portão desligado
    ref = G.make_reference(home, *ref_files, {"rmsd_A": 0.02}, description="água fictícia")
    assert ref.expected["energia_Eh"] == -75.0 and ref.expected["frequencias_cm1"] == FREQS
    assert ref.tolerances == {**RC.DEFAULT_TOLERANCES, "rmsd_A": 0.02}
    with pytest.raises(ServiceError, match="--substituir"):
        G.make_reference(home, *ref_files)
    with pytest.raises(ServiceError, match="entre"):
        G.make_reference(home, *ref_files, {"energia_Eh": 1.0}, replace=True)
    assert G.load_reference(home).sha256 == ref.sha256  # recusa não estraga a instalada

    for external in ("* xyzfile 0 1 geom.xyz", "* gzmtfile 0 1 geom.gzmt", "* pdbfile 0 1 geom.pdb",
                     '%moinp "antes.gbw"', '%basis GTOName "base.bas" end', '%geom InHessName "x.hess" end',
                     '%pointcharges "x.pc"'):
        ref_files[0].write_text(f"! HF\n{external}\n* xyz 0 1\nO 0 0 0\n*\n", encoding="utf-8")
        with pytest.raises(ServiceError, match="lê outro arquivo"):
            G.make_reference(home, *ref_files, replace=True)
    assert G.load_reference(home).sha256 == ref.sha256

    (home / G.REF_DIR / G.REF_FILE).unlink()
    with pytest.raises(ServiceError, match="incompleta"):
        G.load_reference(home)


@pytest.mark.parametrize("which", [G.REF_DIR, G.REF_DIR + ".novo"])
def test_substituir_nao_apaga_a_pasta_apontada_por_um_atalho(tmp_path, ref_files, which):
    """Custos r1 B1: com a referência (ou a pasta de troca) apontando para a pasta comum do laboratório, o
    --substituir recusa antes de apagar qualquer coisa, e os arquivos do destino continuam lá."""
    home = tmp_path / "home"
    home.mkdir()
    shared = tmp_path / "pasta_do_lab"
    (shared / "sub").mkdir(parents=True)
    for name in ("dado1.csv", "dado2.out", "sub/x.txt"):
        (shared / name).write_text("fictício\n")
    before = sorted(str(p.relative_to(shared)) for p in shared.rglob("*"))
    try:
        (home / which).symlink_to(shared, target_is_directory=True)
    except OSError:
        pytest.skip("sem permissão para criar atalho neste sistema")
    for replace in (False, True):
        with pytest.raises(ServiceError, match="atalho"):
            G.make_reference(home, *ref_files, replace=replace)
    assert sorted(str(p.relative_to(shared)) for p in shared.rglob("*")) == before
    assert (home / which).is_symlink()
    with pytest.raises(ServiceError, match="atalho"):
        G._remove_tree(home / which)
    assert sorted(str(p.relative_to(shared)) for p in shared.rglob("*")) == before


def test_reference_refuses_bad_json_and_links(tmp_path, ref_files):
    home = tmp_path / "home"
    G.make_reference(home, *ref_files)
    meta = home / G.REF_DIR / G.REF_FILE
    data = json.loads(meta.read_text())
    for bad, msg in [({**data, "entrada": "../x.inp"}, "só o nome"), ({**data, "energia_Eh": None}, "energia_Eh"),
                     ({**data, "geometria": [["O", 0, 0]]}, "geometria"),
                     ({**data, "tolerancias": {"outra": 1}}, "desconhecida")]:
        meta.write_text(json.dumps(bad))
        with pytest.raises(ServiceError, match=msg):
            G.load_reference(home)
    meta.write_text(json.dumps(data))
    inp = home / G.REF_DIR / "ref.inp"
    target = tmp_path / "fora.inp"
    target.write_text(INPUT)
    inp.unlink()
    try:
        inp.symlink_to(target)
    except OSError:
        pytest.skip("sem atalhos neste sistema")
    with pytest.raises(ServiceError, match="atalhos"):
        G.load_reference(home)


PROFILE = {"name": "fila1", "host": "cluster.exemplo", "username": "pesquisador", "auth": "key",
           "scheduler": "slurm", "remote_dir": "/scratch/pesquisador", "binaries": {"ORCA": "/opt/orca/orca"}}


def test_registry_clears_the_profile_until_the_program_changes(tmp_path, ref_files):
    home = tmp_path / "home"
    ref = G.make_reference(home, *ref_files)
    assert G.plan(home, PROFILE) is ref or G.plan(home, PROFILE).sha256 == ref.sha256
    gate = G.gate_config(ref, PROFILE, "11")
    G.record_pass(home, "fila1", gate, {"versao_programa": "9.9.9"}, "PIPE-1")
    assert G.plan(home, PROFILE) is None
    raw = (home / G.REGISTRY).read_text()
    assert "cluster.exemplo" not in raw and "pesquisador" not in raw and "9.9.9" in raw
    assert G.plan(home, {**PROFILE, "binaries": {"ORCA": "/opt/orca6/orca"}}) is not None  # programa novo
    assert G.plan(home, {**PROFILE, "modules": "orca/6"}) is not None
    G.make_reference(home, *ref_files, {"energia_Eh": 1e-6}, replace=True)
    assert G.plan(home, PROFILE) is not None  # referência nova: aprovação antiga não vale
    assert G.forget(home, "outro") == 0 and G.forget(home, "fila1") == 1 and G.load_registry(home) == []


def test_coverage_names_what_is_left_out():
    covers, leaves = G.coverage({"energia_Eh": -1.0})
    assert len(covers) == 1 and any("TD-DFT" in x for x in leaves)
    assert any(x.startswith("geometria") for x in leaves) and any(x.startswith("frequências") for x in leaves)
    covers, _ = G.coverage(expected())
    assert any("RMSD" in x for x in covers) and any("frequências" in x for x in covers)


# --------------------------------------------------------------------------- #
# Job 0 no pacote
# --------------------------------------------------------------------------- #

def test_job0_files_for_queue_and_no_queue(tmp_path, ref_files):
    home = tmp_path / "home"
    ref = G.make_reference(home, *ref_files)
    root = tmp_path / "pc_slurm"
    root.mkdir()
    job0 = G.write_job0(root, ref, "slurm", "PIPE-XYZ12345", PROFILE)
    sub = (job0 / "submit_slurm.sh").read_text()
    assert "#SBATCH -J polycalc0-PIPE-XYZ12345" in sub and sub.rstrip().endswith("bash run_ref.sh")
    assert 'export ORCA="/opt/orca/orca"' in sub
    exp = json.loads((job0 / "esperado.json").read_text())
    assert any("TD-DFT" in x for x in exp["nao_cobre"]) and exp["tolerancias"] == RC.DEFAULT_TOLERANCES
    assert (job0 / "comparar.py").read_text() == Path(RC.__file__).read_text()
    assert "Não cobre:" in (job0 / "LEIA-ME.txt").read_text()
    assert G.job0_name("pbs", "PIPE-XYZ12345") == "p0-XYZ12345"

    root = tmp_path / "pc_direto"
    root.mkdir()
    job0 = G.write_job0(root, ref, "none", "PIPE-X", PROFILE)
    assert (job0 / "gate_then_run.sh").is_file() and not list(job0.glob("submit_*.sh"))


def test_dependency_and_cancel_commands_only_take_job_numbers():
    assert G.dependency_args("slurm", "123") == "--dependency=afterok:123 --kill-on-invalid-dep=yes"
    assert G.dependency_args("pbs", "77.servidor") == "-W depend=afterok:77.servidor"
    for bad in ("1;rm", "$(x)", ""):
        with pytest.raises(ServiceError):
            G.dependency_args("slurm", bad)
    with pytest.raises(ServiceError):
        G.dependency_args("pbs", "1 2")
    assert G.cancel_command("slurm", "123").endswith("scancel 123")
    assert G.cancel_command("slurm", "1;x") is None and G.cancel_command("none", "4242") is None


@pytest.mark.skipif(not shutil.which("bash"), reason="precisa de bash")
@pytest.mark.parametrize("energy,code", [(-75.0, 0), (-74.9, 1)])
def test_run_ref_script_runs_standalone(tmp_path, ref_files, energy, code):
    """run_ref.sh + comparar.py rodam com o python3 do sistema, sem o PolyCalc no caminho de importação."""
    home = tmp_path / "home"
    ref = G.make_reference(home, *ref_files)
    root = tmp_path / "pc"
    root.mkdir()
    job0 = G.write_job0(root, ref, "slurm", "PIPE-X", PROFILE)
    fake = tmp_path / "orca_falso"
    (tmp_path / "saida.txt").write_text(orca_out(energy=energy))
    fake.write_text(f"#!/bin/bash\ncat {tmp_path / 'saida.txt'}\n")
    fake.chmod(0o755)
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "python3").symlink_to(sys.executable)
    run = subprocess.run(["bash", str(job0 / "run_ref.sh")], capture_output=True, text=True,
                         env={"PATH": f"{shim}:/usr/bin:/bin", "ORCA": str(fake), "PYTHONPATH": "",
                              "PYTHONNOUSERSITE": "1", "HOME": str(tmp_path)}, cwd=tmp_path)
    assert run.returncode == code, run.stderr
    verdict = json.loads((job0 / "portao.json").read_text())
    assert verdict["passou"] is (code == 0) and verdict["versao_programa"] == "9.9.9"


@pytest.mark.skipif(not shutil.which("bash"), reason="precisa de bash")
def test_run_ref_drops_an_old_pass_before_running_again(tmp_path, ref_files):
    """Reenvio na mesma pasta sem o PolyCalc: um portao.json velho com passou=true não vale para o novo job 0."""
    home = tmp_path / "home"
    root = tmp_path / "pc"
    root.mkdir()
    job0 = G.write_job0(root, G.make_reference(home, *ref_files), "slurm", "PIPE-X", PROFILE)
    (job0 / "portao.json").write_text(json.dumps({"formato": 1, "passou": True}))
    (job0 / "portao.json.tmp").write_text('{"passou": tr')
    fake = tmp_path / "orca_que_falha"
    fake.write_text("#!/bin/bash\nexit 3\n")
    fake.chmod(0o755)
    shim = tmp_path / "bin"  # python3 que quebra antes de gravar: sobra só o que já estava na pasta
    shim.mkdir()
    (shim / "python3").write_text("#!/bin/bash\nexit 2\n")
    (shim / "python3").chmod(0o755)
    run = subprocess.run(["bash", str(job0 / "run_ref.sh")], capture_output=True, text=True,
                         env={"PATH": f"{shim}:/usr/bin:/bin", "ORCA": str(fake), "HOME": str(tmp_path)},
                         cwd=tmp_path)
    assert run.returncode == 1, run.stderr
    verdict = json.loads((job0 / "portao.json").read_text())
    assert verdict["passou"] is False and "a comparação não rodou" in verdict["motivos"][0]
    assert not (job0 / "portao.json.tmp").exists()


@pytest.mark.skipif(not shutil.which("bash"), reason="precisa de bash")
def test_run_ref_without_python_still_writes_a_failed_verdict(tmp_path, ref_files):
    home = tmp_path / "home"
    root = tmp_path / "pc"
    root.mkdir()
    job0 = G.write_job0(root, G.make_reference(home, *ref_files), "slurm", "PIPE-X", PROFILE)
    tools = tmp_path / "so_rm_mv"  # PATH sem python3: só o rm e o mv que o script usa
    tools.mkdir()
    for tool in ("rm", "mv"):
        (tools / tool).symlink_to(shutil.which(tool))
    bash = shutil.which("bash")
    run = subprocess.run([bash, str(job0 / "run_ref.sh")], capture_output=True, text=True,
                         env={"PATH": str(tools), "ORCA": "/nao/existe"})
    assert run.returncode == 1
    assert "python3 ausente" in json.loads((job0 / "portao.json").read_text())["motivos"][0]


@pytest.mark.skipif(not shutil.which("bash"), reason="precisa de bash")
@pytest.mark.parametrize("energy,started", [(-75.0, True), (-74.9, False)])
def test_no_queue_wrapper_starts_run_sh_only_after_a_pass(tmp_path, ref_files, energy, started):
    home = tmp_path / "home"
    root = tmp_path / "pc"
    root.mkdir()
    job0 = G.write_job0(root, G.make_reference(home, *ref_files), "none", "PIPE-X", PROFILE)
    (root / "run.sh").write_text("touch lote_comecou\n")
    (tmp_path / "saida.txt").write_text(orca_out(energy=energy))
    fake = tmp_path / "orca_falso"
    fake.write_text(f"#!/bin/bash\ncat {tmp_path / 'saida.txt'}\n")
    fake.chmod(0o755)
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "python3").symlink_to(sys.executable)
    run = subprocess.run(["bash", "job0/gate_then_run.sh"], capture_output=True, text=True, cwd=root,
                         env={"PATH": f"{shim}:/usr/bin:/bin", "ORCA": str(fake), "HOME": str(tmp_path)})
    assert (root / "lote_comecou").exists() is started
    assert run.returncode == (0 if started else 3)
    assert json.loads((job0 / "portao.json").read_text())["passou"] is started


# --------------------------------------------------------------------------- #
# Envio: job 0 primeiro, lote preso a ele
# --------------------------------------------------------------------------- #

class QueueConn:
    def __init__(self, scheduler="slurm", job0_code=0):
        self.scheduler, self.job0_code, self.commands = scheduler, job0_code, []

    def put_dir(self, local, remote_parent):
        pass

    def run(self, command, timeout=120):
        self.commands.append(command)
        if f"/{G.JOB0} &&" in command:
            if self.job0_code:
                return self.job0_code, "", "sbatch: error: conta inválida"
            return 0, ("Submitted batch job 111\n" if self.scheduler == "slurm" else "111.servidor\n"), ""
        if "sbatch" in command:
            return 0, "Submitted batch job 222\n", ""
        if "qsub" in command:
            return 0, "222.servidor\n", ""
        return 0, "4242\n", ""


@pytest.fixture()
def sending(settings, tmp_path, monkeypatch, ref_files):
    monkeypatch.setattr(P, "_preflight_remote", lambda *a, **k: None)
    monkeypatch.setattr(P, "_set", lambda *a, **k: None)
    merged: dict = {}
    monkeypatch.setattr(P, "_merge_config", lambda _db, _uid, **kv: merged.update(kv))
    settings.ensure_dirs()
    root = tmp_path / "polycalc_PIPE-X"
    root.mkdir()
    return {"settings": settings, "root": root, "merged": merged, "ref_files": ref_files}


@pytest.mark.parametrize("scheduler,dep", [("slurm", "sbatch --dependency=afterok:111 --kill-on-invalid-dep=yes "
                                                     "submit_slurm.sh"),
                                           ("pbs", "qsub -W depend=afterok:111.servidor submit_pbs.sh")])
def test_first_batch_sends_job0_and_holds_the_batch(sending, scheduler, dep):
    settings = sending["settings"]
    env.save_profile(settings, {**PROFILE, "scheduler": scheduler})
    G.make_reference(settings.home, *sending["ref_files"])
    conn = QueueConn(scheduler)
    P._submit_remote(None, settings, "PIPE-X", sending["root"], "fila1", None, conn=conn)
    job0, batch = [c for c in conn.commands if "sbatch" in c or "qsub" in c]
    assert "/job0 &&" in job0 and batch.endswith(dep)
    cleared = next(i for i, c in enumerate(conn.commands) if c.startswith("rm -f ") and "portao.json" in c)
    assert cleared < conn.commands.index(job0)  # veredito antigo apagado antes do job 0
    assert (sending["root"] / "job0" / f"submit_{scheduler}.sh").is_file()
    gate = sending["merged"]["repro_gate"]
    assert gate["estado"] == G.STATE_PENDING and gate["job"].startswith("111")


def test_without_reference_or_once_cleared_nothing_changes(sending):
    settings = sending["settings"]
    env.save_profile(settings, PROFILE)
    conn = QueueConn()
    P._submit_remote(None, settings, "PIPE-X", sending["root"], "fila1", None, conn=conn)
    assert [c for c in conn.commands if "sbatch" in c][-1].endswith("&& sbatch submit_slurm.sh")
    assert not (sending["root"] / "job0").exists() and not sending["merged"]

    ref = G.make_reference(settings.home, *sending["ref_files"])
    G.record_pass(settings.home, "fila1", G.gate_config(ref, env.get_profile(settings, "fila1"), "1"), {}, "P0")
    conn = QueueConn()
    P._submit_remote(None, settings, "PIPE-X", sending["root"], "fila1", None, conn=conn)
    assert len([c for c in conn.commands if "sbatch" in c]) == 1 and not sending["merged"]


def test_no_queue_runs_the_wrapper(sending):
    settings = sending["settings"]
    env.save_profile(settings, {**PROFILE, "scheduler": "none"})
    G.make_reference(settings.home, *sending["ref_files"])
    conn = QueueConn("none")
    P._submit_remote(None, settings, "PIPE-X", sending["root"], "fila1", None, conn=conn)
    assert "nohup bash job0/gate_then_run.sh" in conn.commands[-1]
    assert sending["merged"]["repro_gate"]["job"] is None


def test_job0_refused_means_no_batch(sending):
    settings = sending["settings"]
    env.save_profile(settings, PROFILE)
    G.make_reference(settings.home, *sending["ref_files"])
    conn = QueueConn(job0_code=1)
    with pytest.raises(env.RemoteError, match="job 0.*O lote não foi enviado"):
        P._submit_remote(None, settings, "PIPE-X", sending["root"], "fila1", None, conn=conn)
    assert len([c for c in conn.commands if "sbatch" in c]) == 1


# --------------------------------------------------------------------------- #
# Andamento: veredito do job 0
# --------------------------------------------------------------------------- #

def test_cli_status_reference_and_forget(tmp_path, ref_files, capsys):
    home = tmp_path / "home"
    assert cli_main(["portao", "status", "--home", str(home)]) == 0
    assert "desligado" in capsys.readouterr().out
    assert cli_main(["portao", "referencia", "--home", str(home), "--entrada", str(ref_files[0]),
                     "--saida", str(ref_files[1]), "--tol-freq", "5"]) == 0
    out = capsys.readouterr().out
    assert "Referência instalada" in out and "frequências 5 cm⁻¹" in out and "Não cobre:" in out
    assert cli_main(["portao", "referencia", "--home", str(home), "--entrada", str(ref_files[0]),
                     "--saida", str(ref_files[1])]) == 1
    assert "--substituir" in capsys.readouterr().err
    assert cli_main(["portao", "esquecer", "--home", str(home)]) == 0
    assert "0 aprovação" in capsys.readouterr().out


class GateCluster:
    """Cluster de mentira para o andamento: job 0 = 111, lote = 222; ``verdict`` é o portao.json (ou None)."""

    def __init__(self):
        self.verdict: dict | None = None
        self.raw: str | None = None  # portao.json como texto (lido no meio da escrita, por exemplo)
        self.squeue = ""
        self.sacct = ""
        self.commands: list[str] = []

    def put_dir(self, local, remote_parent):
        pass

    def get_results(self, remote, local_parent, level="summary"):
        pass

    def run(self, command, timeout=120):
        self.commands.append(command)
        if f"/{G.JOB0} &&" in command:
            return 0, "Submitted batch job 111\n", ""
        if "sbatch" in command:
            return 0, "Submitted batch job 222\n", ""
        if G.VERDICT in command:
            if self.raw is not None:
                return 0, self.raw, ""
            return (0, json.dumps(self.verdict), "") if self.verdict is not None else (1, "", "")
        if "squeue" in command:
            return 0, self.squeue, ""
        if "sacct" in command:
            return 0, self.sacct, ""
        if ".polycalc_status" in command:
            return 0, "pending\n", ""
        return 0, "", ""


@pytest.fixture()
def cluster(settings, monkeypatch, ref_files):
    pytest.importorskip("rdkit")
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.db import Database
    from polycalc.pipeline.schema import default_config
    from polycalc.runners import InlineRunner

    from .conftest import login

    env.save_profile(settings, PROFILE)
    G.make_reference(settings.home, *ref_files)
    conn = GateCluster()
    monkeypatch.setattr(env, "connect", lambda profile: conn)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        project = c.post("/api/projects", json={"name": "Portão"}).json()["uid"]

        def send(name="FUR"):
            cfg = default_config()
            for sid in ("dft", "stda", "tddft"):
                cfg["stages"][sid]["enabled"] = False
            cfg["stages"]["xtb"]["enabled"] = True
            cfg["stages"]["oligomer"]["params"]["n_units"] = [1]
            cfg["stages"]["desc"]["params"]["modules"] = ["rdkit"]
            out = c.post("/api/pipeline/batch", json={"project_uid": project, "mode": "remote", "profile": "fila1",
                                                      "config": cfg, "polymers": [{"name": name,
                                                                                   "smiles": "[*:1]c1ccc([*:2])o1"}]})
            assert out.json()["created"], out.json()
            return out.json()["created"][0]["uid"]

        yield {"conn": conn, "db": app.state.db, "settings": settings, "send": send}


def _row(world, uid):
    from polycalc.db import PipelineRun

    with world["db"].session() as s:
        p = s.query(PipelineRun).filter_by(uid=uid).one()
        return {"status": p.status, "errors": list(p.errors or []), "gate": (p.config or {}).get("repro_gate")}


def test_refresh_records_a_pass_and_the_next_batch_skips_job0(cluster):
    conn, uid = cluster["conn"], cluster["send"]()
    assert _row(cluster, uid)["gate"]["estado"] == G.STATE_PENDING
    assert P.refresh_remote(cluster["db"], cluster["settings"], uid)["status"] == "submitted"  # sem veredito ainda
    conn.verdict = {"passou": True, "versao_programa": "9.9.9"}
    P.refresh_remote(cluster["db"], cluster["settings"], uid)
    row = _row(cluster, uid)
    assert row["gate"]["estado"] == G.STATE_PASSED and row["status"] == "submitted" and not row["errors"]
    assert [e["perfil"] for e in G.load_registry(cluster["settings"].home)] == ["fila1"]

    conn.commands.clear()
    uid2 = cluster["send"]("FUR2")
    assert _row(cluster, uid2)["gate"] is None
    assert not any(f"/{G.JOB0} &&" in c for c in conn.commands)


def test_refresh_stops_the_batch_when_job0_fails(cluster):
    conn, uid = cluster["conn"], cluster["send"]()
    conn.verdict = {"passou": False, "motivos": ["energia: diferença 0.1 Eh acima da tolerância 1e-05 Eh"]}
    out = P.refresh_remote(cluster["db"], cluster["settings"], uid)
    assert out["status"] == "failed" and out["repro_gate"] == G.STATE_FAILED
    row = _row(cluster, uid)
    assert row["status"] == "failed" and "portão de reprodutibilidade não passou" in row["errors"][0]
    assert "energia: diferença" in row["errors"][0] and "cluster.exemplo" not in row["errors"][0]
    assert any(c.endswith("scancel 222") for c in conn.commands)
    assert G.load_registry(cluster["settings"].home) == []


def test_job0_that_left_the_queue_without_verdict_fails_the_gate(cluster):
    conn, uid = cluster["conn"], cluster["send"]()
    conn.sacct = "TIMEOUT\n"
    P.refresh_remote(cluster["db"], cluster["settings"], uid)
    row = _row(cluster, uid)
    assert row["status"] == "failed" and "saiu da fila sem gravar" in row["errors"][0]


def test_verdict_read_mid_write_waits_while_job0_runs(cluster):
    conn, uid = cluster["conn"], cluster["send"]()
    conn.raw, conn.squeue = '{"formato": 1, "passou": tr', "RUNNING\n"
    assert P.refresh_remote(cluster["db"], cluster["settings"], uid)["status"] == "submitted"
    row = _row(cluster, uid)
    assert row["gate"]["estado"] == G.STATE_PENDING and not row["errors"]
    assert not any("scancel" in c for c in conn.commands)

    conn.raw, conn.squeue, conn.sacct = None, "", "COMPLETED\n"  # a escrita terminou: vale o veredito inteiro
    conn.verdict = {"passou": True, "versao_programa": "9.9.9"}
    P.refresh_remote(cluster["db"], cluster["settings"], uid)
    assert _row(cluster, uid)["gate"]["estado"] == G.STATE_PASSED


def test_unreadable_verdict_after_job0_ended_fails_the_gate(cluster):
    conn, uid = cluster["conn"], cluster["send"]()
    conn.raw, conn.sacct = "nada de json", "COMPLETED\n"
    P.refresh_remote(cluster["db"], cluster["settings"], uid)
    row = _row(cluster, uid)
    assert row["status"] == "failed" and "ilegível" in row["errors"][0]
