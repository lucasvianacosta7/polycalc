"""Checagem de memória e de nó antes do envio (Pedido 8).

Só inputs, scripts de fila e tabelas de nós inventados (nomes ``no01``…, números redondos), sem nenhum host,
usuário, ID de job ou número real.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from polycalc.cli import main as cli_main
from polycalc.pipeline import environment as env
from polycalc.pipeline import service, sizing
from polycalc.pipeline.sizing import NodeInfo, PreflightError
from polycalc.services.errors import ServiceError

from .conftest import make_symlink

RAM_MB = 16 * 1024  # nó inventado de 16 GB


def orca(nprocs: int, maxcore: int | None, *, style: str = "inline") -> str:
    head = "! B3LYP def2-SVP Opt\n"
    if style == "inline":
        pal = f"%pal nprocs {nprocs} end\n"
    elif style == "block":
        pal = f"%pal\n  nprocs {nprocs}   # comentário\nend\n"
    else:
        head = f"! B3LYP def2-SVP Opt PAL{nprocs}\n"
        pal = ""
    mem = f"%maxcore {maxcore}\n" if maxcore is not None else ""
    return head + pal + mem + "\n* xyzfile 0 1 geom.xyz\n"


def pbs_script(ppn: int, mem: str | None = None, pmem: str | None = None) -> str:
    lines = ["#!/bin/bash", "#PBS -N teste", f"#PBS -l nodes=1:ppn={ppn}", "#PBS -l walltime=01:00:00"]
    if mem:
        lines.append(f"#PBS -l mem={mem}")
    if pmem:
        lines.append(f"#PBS -l pmem={pmem}")
    return "\n".join(lines + ["", "bash run.sh"]) + "\n"


def pbsnodes(*nodes: tuple[str, str, int, int]) -> str:
    """Saída no formato do ``pbsnodes -a`` do Torque: (nome, estado, núcleos, RAM em kb)."""
    blocks = []
    for name, state, np_, kb in nodes:
        blocks.append(f"{name}\n     state = {state}\n     power_state = Running\n     np = {np_}\n"
                      f"     ntype = cluster\n     status = opsys=linux,uname=Linux,ncpus={np_},"
                      f"physmem={kb}kb,availmem={kb}kb,totmem={kb}kb\n")
    return "\n".join(blocks) + "\n"


def maxcore_for(fraction: float, nprocs: int = 4, ram_mb: float = RAM_MB) -> int:
    return int(fraction * ram_mb / nprocs)


# --------------------------------------------------------------------------- #
# Critérios de pronto do pedido
# --------------------------------------------------------------------------- #


def test_pedido_a_150_por_cento_da_ram_falha_e_a_70_passa():
    node = [NodeInfo("no01", "free", "livre", 16, RAM_MB)]
    high = sizing.parse_orca_resources(orca(4, maxcore_for(1.50)), "alto.inp")
    low = sizing.parse_orca_resources(orca(4, maxcore_for(0.70)), "baixo.inp")
    assert high is not None and low is not None

    bad = sizing.evaluate([high], nodes=node, target="no01")
    assert not bad.ok
    assert any("150 %" in e and "75 %" in e for e in bad.errors), bad.errors

    good = sizing.evaluate([low], nodes=node, target="no01")
    assert good.ok, good.errors
    assert good.node_fraction == pytest.approx(0.70, abs=1e-3)
    assert [n["no"] for n in good.apt_nodes] == ["no01"]

    # limite configurável: 70 % passa a falhar com limite de 60 %
    assert not sizing.evaluate([low], nodes=node, target="no01", limit=0.60).ok
    # o mesmo valendo com --ram-no (sem a saída dos nós)
    assert sizing.evaluate([low], node_ram_mb=RAM_MB).ok
    assert not sizing.evaluate([high], node_ram_mb=RAM_MB).ok


def test_no_down_ou_offline_e_recusado():
    text = pbsnodes(("no01", "down", 16, 16 * 1024 * 1024), ("no02", "offline", 16, 16 * 1024 * 1024),
                    ("no03", "free", 16, 16 * 1024 * 1024), ("no04", "job-exclusive", 16, 16 * 1024 * 1024),
                    ("no05", "state-unknown,down", 16, 16 * 1024 * 1024))
    nodes = sizing.parse_node_states(text)  # formato detectado: pbsnodes
    assert {n.name: n.status for n in nodes} == {"no01": "fora", "no02": "fora", "no03": "livre",
                                                 "no04": "ocupado", "no05": "fora"}
    assert nodes[0].ram_mb == pytest.approx(RAM_MB) and nodes[0].cores == 16
    job = sizing.parse_orca_resources(orca(4, 1000))
    assert job is not None

    down = sizing.evaluate([job], nodes=nodes, target="no01")
    assert not down.ok and any("no01" in e and "down" in e for e in down.errors)
    assert not sizing.evaluate([job], nodes=nodes, target="no02").ok

    anyone = sizing.evaluate([job], nodes=nodes)
    assert anyone.ok
    assert sorted(n["no"] for n in anyone.apt_nodes) == ["no03", "no04"]
    assert sorted(n["no"] for n in anyone.refused_nodes) == ["no01", "no02", "no05"]

    only_down = [n for n in nodes if n.status == "fora"]
    assert not sizing.evaluate([job], nodes=only_down).ok


def test_no_da_lista_de_exclusao_e_recusado(tmp_path: Path):
    nodes = [NodeInfo("no01", "idle", "livre", 16, RAM_MB), NodeInfo("no02.cluster.exemplo", "idle", "livre", 16, RAM_MB)]
    job = sizing.parse_orca_resources(orca(4, 1000))
    assert job is not None
    rep = sizing.evaluate([job], nodes=nodes, target="no01", excluded=["no01"])
    assert not rep.ok and any("exclusão" in e for e in rep.errors)
    # padrão com * e nome curto de um nó listado com domínio
    rep = sizing.evaluate([job], nodes=nodes, excluded=sizing.parse_exclusions("# comentário\nno0*\n"))
    assert not rep.ok and not rep.apt_nodes
    assert sizing.is_excluded("no02.cluster.exemplo", ["no02"])

    # configuração local fora do git
    home = tmp_path / "home"
    home.mkdir()
    assert sizing.load_local_config(home) == sizing.LocalConfig()
    (home / sizing.CONFIG_NAME).write_text(json.dumps(
        {"limite_ram": 0.6, "folga_mb_por_processo": 100, "nos_excluidos": ["no02*"]}), encoding="utf-8")
    cfg = sizing.load_local_config(home)
    assert cfg.limit == 0.6 and cfg.overhead_mb_per_proc == 100 and cfg.excluded == ("no02*",)
    for bad in ('{"limite_ram": 1.5}', '{"limite_ram": NaN}', '{"outra": 1}', '{"nos_excluidos": "no01"}',
                '{"folga_mb_por_processo": -1}', "[1, 2]", "{nada"):
        (home / sizing.CONFIG_NAME).write_text(bad, encoding="utf-8")
        with pytest.raises(ServiceError):
            sizing.load_local_config(home)


def test_input_e_pbs_incoerentes_falham():
    job = sizing.parse_orca_resources(orca(8, 2000), "dft.inp")
    assert job is not None

    few_cores = sizing.parse_queue_script(pbs_script(4, mem="32gb"), "job.pbs")
    rep = sizing.evaluate([job], queue=few_cores, node_ram_mb=64 * 1024)
    assert not rep.ok and any("nprocs 8" in e and "ppn/ncpus=4" in e for e in rep.errors), rep.errors

    small_mem = sizing.parse_queue_script(pbs_script(8, mem="8gb"), "job.pbs")
    rep = sizing.evaluate([job], queue=small_mem, node_ram_mb=64 * 1024)
    assert not rep.ok and any("reserva só 8.0 GB" in e for e in rep.errors), rep.errors

    small_pmem = sizing.parse_queue_script(pbs_script(8, mem="32gb", pmem="1gb"), "job.pbs")
    assert not sizing.evaluate([job], queue=small_pmem, node_ram_mb=64 * 1024).ok

    coherent = sizing.parse_queue_script(pbs_script(8, mem="32gb"), "job.pbs")
    assert coherent == sizing.QueueRequest("pbs", 8, 32 * 1024, None, "job.pbs")
    rep = sizing.evaluate([job], queue=coherent, node_ram_mb=64 * 1024)
    assert rep.ok, rep.errors

    # sem mem= é só aviso; núcleos sobrando também
    rep = sizing.evaluate([job], queue=sizing.parse_queue_script(pbs_script(16), "job.pbs"), node_ram_mb=64 * 1024)
    assert rep.ok and len(rep.warnings) == 2

    # input sem %maxcore não passa
    no_mem = sizing.parse_orca_resources(orca(8, None), "sem_mem.inp")
    assert no_mem is not None and no_mem.maxcore_mb is None
    assert not sizing.evaluate([no_mem], queue=coherent, node_ram_mb=64 * 1024).ok


# --------------------------------------------------------------------------- #
# Leitura de inputs, scripts e estado dos nós
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("style", ["inline", "block", "keyword"])
def test_nprocs_e_maxcore_nas_tres_formas_do_orca(style):
    job = sizing.parse_orca_resources(orca(6, 1500, style=style))
    assert job is not None and job.nprocs == 6 and job.maxcore_mb == 1500
    assert job.total_mb(100) == 6 * 1600


def test_texto_que_nao_e_orca_e_ignorado():
    assert sizing.parse_orca_resources("$md\n   time=10\n$end\n") is None
    with pytest.raises(ServiceError):
        sizing.parse_orca_resources("! HF\n%pal\n  nthreads 2\nend\n")


def test_script_slurm_e_saidas_do_slurm_e_do_free():
    q = sizing.parse_queue_script("#!/bin/bash\n#SBATCH -J t\n#SBATCH -N 1\n#SBATCH --ntasks=8\n#SBATCH --mem=32G\n"
                                  "#SBATCH --mem-per-cpu=4000\n#SBATCH -t 01:00:00\n", "job.slurm")
    assert q == sizing.QueueRequest("slurm", 8, 32 * 1024, 4000, "job.slurm")
    assert sizing.parse_queue_script("#!/bin/bash\nbash run.sh\n") is None
    with pytest.raises(ServiceError):
        sizing.parse_queue_script("#PBS -l nodes=1:ppn=2\n#SBATCH --ntasks=2\n")
    with pytest.raises(ServiceError):
        sizing.parse_queue_script("#PBS -l nodes=1:ppn=2\n#PBS -l mem=muito\n")

    sinfo = ("no01 16 64000 idle\nno02 16 64000 down*\nno03 16 64000 mixed\nno04 16 64000 idle*\n"
             "no05 16 64000 drained\nno01 16 64000 idle\nno06 16 64000 allocated+\n")
    nodes = {n.name: n.status for n in sizing.parse_node_states(sinfo, "sinfo")}
    assert nodes == {"no01": "livre", "no02": "fora", "no03": "ocupado", "no04": "fora", "no05": "fora",
                     "no06": "ocupado"}
    with pytest.raises(ServiceError):
        sizing.parse_node_states("no01 16 idle\n", "sinfo")

    scontrol = ("NodeName=no01 Arch=x86_64 CoresPerSocket=8\n   CPUTot=16 RealMemory=64000 State=IDLE+DRAIN\n\n"
                "NodeName=no02 Arch=x86_64\n   CPUTot=16 RealMemory=64000 State=MIXED\n")
    nodes_sc = sizing.parse_node_states(scontrol)
    assert [(n.name, n.status, n.cores, n.ram_mb) for n in nodes_sc] == [
        ("no01", "fora", 16, 64000), ("no02", "ocupado", 16, 64000)]

    free = ("               total        used        free      shared  buff/cache   available\n"
            "Mem:        16777216     1048576    15000000       10000      700000    15500000\n"
            "Swap:        2097152           0     2097152\n")
    (local,) = sizing.parse_node_states(free, local_name="no01", local_cores=8)
    assert local.name == "no01" and local.status == "livre" and local.ram_mb == pytest.approx(RAM_MB)
    (local_h,) = sizing.parse_node_states("Mem: 16Gi 1Gi 14Gi 0B 1Gi 15Gi\n", "free")
    assert local_h.ram_mb == pytest.approx(RAM_MB)


def test_no_com_poucos_nucleos_ou_ram_desconhecida_nao_e_apto():
    job = sizing.parse_orca_resources(orca(8, 500))
    assert job is not None
    nodes = [NodeInfo("no01", "idle", "livre", 4, RAM_MB), NodeInfo("no02", "idle", "livre", 16, None)]
    rep = sizing.evaluate([job], nodes=nodes)
    assert not rep.ok and not rep.apt_nodes
    assert not sizing.evaluate([job], nodes=nodes, target="no99").ok
    assert not sizing.evaluate([job]).ok  # sem estado dos nós nem RAM: não dá para comparar
    with pytest.raises(ServiceError):
        sizing.evaluate([job], node_ram_mb=RAM_MB, limit=0)


def test_resumo_de_dimensionamento():
    job = sizing.parse_orca_resources(orca(4, maxcore_for(0.5)), "dft.inp")
    assert job is not None
    rep = sizing.evaluate([job], queue=sizing.parse_queue_script(pbs_script(4, mem="16gb")),
                          nodes=[NodeInfo("no01", "free", "livre", 16, RAM_MB)], target="no01")
    text = "\n".join(rep.lines())
    for piece in ("núcleos (nprocs): 4", "memória por núcleo (%maxcore): 2.0 GB", "total pedido: 8.0 GB",
                  "nó alvo no01: RAM 16.0 GB, uso 50 % (limite 75 %)", "nós aptos: no01 (50 %)", "apto para envio"):
        assert piece in text, text
    doc = rep.as_dict()
    assert doc["apto"] is True and doc["fracao_ram_no_alvo"] == pytest.approx(0.5, abs=1e-3)


# --------------------------------------------------------------------------- #
# Linha de comando
# --------------------------------------------------------------------------- #


def test_cli_envio_checar(tmp_path: Path, capsys):
    home = tmp_path / "home"
    inp = tmp_path / "dft.inp"
    inp.write_text(orca(4, maxcore_for(0.70)), encoding="utf-8")
    job = tmp_path / "job.pbs"
    job.write_text(pbs_script(4, mem="16gb"), encoding="utf-8")
    states = tmp_path / "nos.txt"
    states.write_text(pbsnodes(("no01", "free", 16, 16 * 1024 * 1024), ("no02", "down", 16, 16 * 1024 * 1024)),
                      encoding="utf-8")
    base = ["estudo", "--home", str(home), "envio", "checar", "--entrada", str(inp), "--fila", str(job),
            "--nos", str(states)]

    assert cli_main([*base, "--no", "no01", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True and doc["apto"] is True and doc["no_alvo"] == "no01"

    assert cli_main([*base, "--no", "no02"]) == 1
    err = capsys.readouterr().err
    assert "Envio bloqueado" in err and "no02" in err

    excl = tmp_path / "excluidos.txt"
    excl.write_text("no01\n", encoding="utf-8")
    assert cli_main([*base, "--excluidos", str(excl), "--json"]) == 1
    doc = json.loads(capsys.readouterr().err)
    assert doc["ok"] is False and doc["apto"] is False

    assert cli_main([*base, "--limite", "0.5"]) == 1
    capsys.readouterr()
    assert cli_main([*base, "--limite", "2"]) == 1
    assert "Limite de RAM inválido" in capsys.readouterr().err

    inp.write_text(orca(4, maxcore_for(1.50)), encoding="utf-8")
    assert cli_main(["estudo", "--home", str(home), "envio", "checar", "--entrada", str(inp),
                     "--ram-no", "16gb"]) == 1
    assert "150 %" in capsys.readouterr().err

    link = tmp_path / "link.inp"
    make_symlink(link, inp)
    assert cli_main(["estudo", "--home", str(home), "envio", "checar", "--entrada", str(link), "--ram-no", "16gb"]) == 1
    assert "link simbólico" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# Trava no envio ao cluster
# --------------------------------------------------------------------------- #


class NodesConn:
    def __init__(self, nodes_text: str, code: int = 0):
        self.nodes_text, self.code = nodes_text, code
        self.commands: list[str] = []
        self.uploaded = False

    def put_dir(self, local, remote_parent):
        self.uploaded = True

    def run(self, command, timeout=120):
        self.commands.append(command)
        if "pbsnodes" in command:
            return self.code, self.nodes_text, ""
        if "qsub" in command:
            return 0, "1.servidor\n", ""
        return 0, "", ""


def _package(root: Path, maxcore: int, ppn: int = 4, mem: str = "16gb") -> Path:
    (root / "FUR" / "04_dft").mkdir(parents=True)
    (root / "FUR" / "04_dft" / "dft.inp").write_text(orca(4, maxcore), encoding="utf-8")
    (root / "submit_pbs.sh").write_text(pbs_script(ppn, mem=mem), encoding="utf-8")
    return root


def test_envio_remoto_bloqueado_antes_de_copiar_o_pacote(settings, tmp_path: Path):
    settings.ensure_dirs()
    env.save_profile(settings, {"name": "fila1", "host": "cluster.exemplo", "username": "pesquisador",
                                "auth": "key", "scheduler": "pbs", "remote_dir": "/scratch/pesquisador"})
    nodes = pbsnodes(("no01", "free", 16, 16 * 1024 * 1024), ("no02", "down", 16, 64 * 1024 * 1024))

    conn = NodesConn(nodes)
    root = _package(tmp_path / "pc_alto", maxcore_for(1.50))
    with pytest.raises(PreflightError, match="Envio bloqueado"):
        service._submit_remote(None, settings, "uid", root, "fila1", None, conn=conn)
    assert not conn.uploaded and not any("qsub" in c for c in conn.commands)
    assert any(c.endswith("pbsnodes -a") for c in conn.commands)

    conn = NodesConn(nodes)
    root = _package(tmp_path / "pc_incoerente", maxcore_for(0.5), ppn=2)
    with pytest.raises(PreflightError, match="ppn/ncpus=2"):
        service._submit_remote(None, settings, "uid", root, "fila1", None, conn=conn)
    assert not conn.uploaded

    # nó excluído na configuração local: o único nó no ar deixa de ser apto
    (settings.home / sizing.CONFIG_NAME).write_text(json.dumps({"nos_excluidos": ["no01"]}), encoding="utf-8")
    conn = NodesConn(nodes)
    root = _package(tmp_path / "pc_excluido", maxcore_for(0.5))
    with pytest.raises(PreflightError, match="Nenhum nó apto"):
        service._submit_remote(None, settings, "uid", root, "fila1", None, conn=conn)
    (settings.home / sizing.CONFIG_NAME).unlink()

    # dentro do limite, no ar e coerente: a checagem libera (e o pacote segue para a cópia)
    conn = NodesConn(nodes)
    root = _package(tmp_path / "pc_ok", maxcore_for(0.5))
    report = sizing.check_package(root, "pbs", node_text=nodes, config=sizing.LocalConfig())
    assert report.ok and [n["no"] for n in report.apt_nodes] == ["no01"]
    service._preflight_remote(settings, root, "pbs", {"partition": None}, conn, lambda _m: None)

    # cluster sem pbsnodes: só a coerência local vale, com aviso
    conn = NodesConn("", code=127)
    logs: list[str] = []
    service._preflight_remote(settings, root, "pbs", {}, conn, logs.append)
    assert any("Estado dos nós indisponível" in line for line in logs)


def test_comando_de_estado_dos_nos_cita_a_particao():
    assert sizing.node_state_command("pbs") == "pbsnodes -a"
    assert sizing.node_state_command("slurm", "fila-a") == "sinfo -N -h -p fila-a -o '%N %c %m %T'"
    assert sizing.node_state_command("slurm", "a b;c") == "sinfo -N -h -p 'a b;c' -o '%N %c %m %T'"
    assert sizing.node_state_command("direct") == "free -k"
