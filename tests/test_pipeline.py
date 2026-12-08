"""Pipeline: geradores de entrada, run.sh e execução local com programas simulados."""

from __future__ import annotations

import shlex
import subprocess

import pytest

from polycalc.pipeline import inputs
from polycalc.pipeline.schema import default_config, parameter_sources, validate_config

from .conftest import FIXTURES, requires_bash, with_user_choices


def cfg(**stages):
    config = default_config()
    for sid, values in stages.items():
        config["stages"][sid]["enabled"] = True
        config["stages"][sid]["params"].update(values)
    return config


def test_defaults_are_valid_and_sourced(neutral_presets):
    config, errors, _ = validate_config(with_user_choices({}))
    assert not errors
    sources = {(r["stage"], r["param"]): r["origin"] for r in parameter_sources(config)}
    assert sources[("xtb", "method")] == "padrão do xtb"
    assert sources[("ff", "method")] == "sugestão"


def test_xtb_neutral_defaults_call(neutral_presets):
    prm = default_config()["stages"]["xtb"]["params"]
    flags = inputs.xtb_flags(prm, opt=True).split()
    assert set("--gfn 2 --opt --chrg 0 --etemp 300 --uhf 0 --iterations 250".split()) <= set(flags)
    # o PolyCalc explicita o nível de otimização ("normal")
    assert flags[flags.index("--opt") + 1] == "normal"
    assert "--vipea" not in inputs.xtb_stage_script(prm)  # neutro: IP/EA desligado
    assert "--vipea" in inputs.xtb_stage_script({**prm, "vipea": True})
    # um limite baixo de ciclos deixa otimizações sem convergir: sem valor, quem decide é o xtb
    assert "--cycles" not in flags, "0 = o xtb decide (200 a 10000)"
    assert inputs.xtb_flags({**prm, "cycles": 300}, opt=True).split()[-2:] == ["--cycles", "300"]


def test_xtb_vipea_method_same_or_ipea():
    prm = {**default_config()["stages"]["xtb"]["params"], "vipea": True}
    same = inputs.xtb_vipea_args(prm)
    assert same[:2] == ["--gfn", "2"] and same[-1] == "--vipea" and "--opt" not in same
    ipea = inputs.xtb_vipea_args({**prm, "vipea_method": "ipea"})
    assert ipea[:2] == ["--gfn", "1"] and ipea[-1] == "--vipea"
    script = inputs.xtb_stage_script({**prm, "vipea_method": "ipea"})
    assert "--gfn 2 --opt normal" in script and "xtbopt.xyz --gfn 1" in script
    assert "--cycles" not in inputs.xtb_stage_script({**prm, "method": "gxtb"})


def test_xtb_solvent_and_gxtb_driver():
    prm = {**default_config()["stages"]["xtb"]["params"], "solvation": "alpb", "solvent": "chloroform"}
    assert "--alpb chloroform" in inputs.xtb_flags(prm, opt=True)
    gx = inputs.xtb_stage_script({**prm, "method": "gxtb"})
    assert '--driver "$GXTB -grad -c xtbdriver.xyz"' in gx and ".CHRG" in gx



def test_gxtb_opt_level_is_shell_quoted():
    """revisão de segurança A8: o nível de otimização do g-xTB entra no run.sh entre aspas, como as outras flags."""
    prm = {**default_config()["stages"]["xtb"]["params"], "method": "gxtb"}
    assert f"--opt {prm['opt_level']} " in inputs.xtb_stage_script(prm)  # valor da lista: igual a antes
    hostile = inputs.xtb_stage_script({**prm, "opt_level": "tight; rm -rf ~"})
    assert "--opt 'tight; rm -rf ~'" in hostile

def test_orca_pople_basis_and_cpcm():
    prm = {**default_config()["stages"]["dft"]["params"], "basis": "6-311G(d,p)", "functional": "B3LYP",
           "dispersion": "D3BJ", "solvation": "CPCM", "solvent": "chloroform", "task": "SP"}
    first = inputs.orca_dft_input(prm).splitlines()[0]
    assert first.startswith("! B3LYP 6-311G(d,p)") and "D3BJ" in first and "CPCM(chloroform)" in first
    assert " Opt" not in first


def test_dftb_hsd_3ob_periodic():
    prm = {**default_config()["stages"]["dftb"]["params"], "sk_path": "/sk/3ob-3-1", "periodic": True,
           "lattice": [10, 12, 30], "kpoints": [4, 3, 1], "lattice_opt": True, "dispersion": "lj_uff"}
    hsd = inputs.dftb_hsd(prm, ["C", "F", "H", "N", "O", "S"])
    assert 'Prefix = "/sk/3ob-3-1/"' in hsd and "ThirdOrderFull = Yes" in hsd
    assert "S = -0.11" in hsd and 'S = "d"' in hsd
    assert "4 0 0" in hsd and "0.5 0.0 0.0" in hsd and "LatticeOpt = Yes" in hsd
    assert "UFFParameters" in hsd
    with pytest.raises(ValueError):
        inputs.dftb_hsd(prm, ["C", "Se"])


def test_lumerical_script():
    device = {
        "pixel_area": 4.0,
        "layers": [
            {"role": "substrato", "material": "SiO2 (Glass) - Palik", "nk": "db"},
            {"role": "anodo", "material": "ITO", "thickness_nm": 150, "nk": "file", "nk_file": "/nk/ito.txt"},
            {"role": "HTL", "material": "PEDOT:PSS", "thickness_nm": 30, "nk": "file", "nk_file": "/nk/pedot.txt"},
            {"role": "ativa", "material": "D18:Y6", "thickness_nm": 100, "nk": "file", "nk_file": "/nk/blend.txt"},
            {"role": "catodo", "material": "Ag (Silver) - CRC", "thickness_nm": 100, "nk": "db"},
        ],
    }
    lum = {**default_config()["stages"]["lumerical"]["params"], "spectrum_dir": "/spec", "sources": ["AM1.5G", "LED-4000K"]}
    lsf = inputs.lumerical_script(device, lum, "PIPE-TEST")
    assert lsf.count("addrect;") == 5  # 4 camadas + substrato
    assert 'nkmaterial("L3_ativa_nk", "/nk/blend.txt")' in lsf
    assert '"Ag (Silver) - CRC"' in lsf and "Jsc_max" in lsf and '"LED-4000K"' in lsf
    assert "pixel_area_m2 = 4e-06" in lsf


def test_validation_blocks_missing_dependencies():
    _, errors, _ = validate_config({"stages": {"tddft": {"enabled": True}, "xtb": {"enabled": False}, "dft": {"enabled": False}}})
    assert any("TD-DFT depende" in e for e in errors)
    _, errors, _ = validate_config({"stages": {"ff": {"params": {"method": "CHARMM"}}}})
    assert any("valor inválido" in e and "CHARMM" in e for e in errors)  # só entram na lista os campos de força que rodam


@requires_bash
def test_run_script_syntax(tmp_path):
    config = cfg(stda={}, dft={}, tddft={}, dftb={"sk_path": "/sk"})
    script = inputs.run_script("PIPE-X", "0.2.0", "agora", config, ["P_N1", "P_N2"], {"P_N1": 0, "P_N2": 0})
    path = tmp_path / "run.sh"
    path.write_text(script)
    assert subprocess.run(["bash", "-n", str(path)]).returncode == 0
    assert script.index("stage_xtb") < script.index("stage_dft()") < script.index("stage_stda")  # sTDA depois do DFT


def test_run_script_syntax_with_every_stage_on(tmp_path):
    """Todas as etapas ligadas (inclui o heredoc do centrador do quadrupolo, padrão desde o #46): run.sh é bash válido."""
    from polycalc.pipeline.schema import default_config

    config = default_config()
    for st in config["stages"].values():
        if "enabled" in st:
            st["enabled"] = True
    if "dftb" in config["stages"]:
        config["stages"]["dftb"]["params"]["sk_path"] = "/sk"
    script = inputs.run_script("PIPE-X", "0.2.0", "agora", config, ["P_N1"], {"P_N1": 0})
    assert "POLYCALC_CENTER" in script
    assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0


def test_indent_stage_keeps_heredoc_bodies_and_skips_here_strings():
    body = "a <<< \"$x\"\ncat <<-'FIM'\n\tlinha\n\tFIM\nb\n(( 1 << 2 ))\nc"
    assert inputs._indent_stage(body).splitlines() == [
        '  a <<< "$x"', "  cat <<-'FIM'", "\tlinha", "\tFIM", "  b", "  (( 1 << 2 ))", "  c"]


# --------------------------------------------------------------------------- #
# Execução local de ponta a ponta com programas simulados
# --------------------------------------------------------------------------- #

# Caminhos entre aspas: o checkout pode estar numa pasta com espaço ("Working on"), e sem aspas o
# cp/cat do programa simulado recebe dois argumentos e a etapa falha (sTDA e TD-DFT ficavam failed).
_FX = shlex.quote(str(FIXTURES))
FAKE = {
    "xtb": f"""#!/bin/bash
if [[ " $* " == *" --opt "* ]]; then cat {_FX}/xtb/PTQ10_4.out; cp "$1" xtbopt.xyz
else cat {_FX}/xtb/PTQ10_4_props.out; fi""",
    "xtb4stda": "#!/bin/bash\necho xtb4stda simulado",
    "stda": f"#!/bin/bash\ncp {_FX}/stda/xtbopt_PTQ10_1_spectrum.dat tda.dat\necho 'spectral range up to (eV)     :    7.0'",
    "orca": f"""#!/bin/bash
cat {_FX}/tddft/dftopt_PTQ10_1_tddft.out
[ "$1" = "dft.inp" ] && cp geom.xyz dft.xyz
exit 0""",
}


@pytest.fixture()
def fake_tools(tmp_path, settings):
    from polycalc.pipeline import environment as env

    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in FAKE.items():
        f = bindir / name
        f.write_text(body + "\n")
        f.chmod(0o755)
    env.save_tools(settings, {"XTB": str(bindir / "xtb"), "XTB4STDA": str(bindir / "xtb4stda"),
                              "STDA": str(bindir / "stda"), "ORCA": str(bindir / "orca")})
    return bindir


def test_profiles_never_expose_password(settings):
    from polycalc.pipeline import environment as env

    saved = env.save_profile(settings, {"name": "lab", "host": "cluster.exemplo", "username": "pesquisador", "auth": "password",
                                        "password": "segredo", "scheduler": "slurm", "remote_dir": "/scratch/pesquisador"})
    assert "password" not in saved and saved["unlocked"] is True
    raw = (settings.home / "credentials.json").read_text()
    assert "segredo" not in raw
    assert oct((settings.home / "credentials.json").stat().st_mode)[-3:] == "600"
    script = inputs.submit_script("slurm", "PIPE-1", {**env.get_profile(settings, "lab"), "partition": "gpu", "ntasks": 24,
                                                       "modules": "orca/6.1.1, xtb/6.7.1", "binaries": {"ORCA": "/opt/orca/orca"}})
    assert "#SBATCH -p gpu" in script and "module load orca/6.1.1" in script and 'export ORCA="/opt/orca/orca"' in script
    env.delete_profile(settings, "lab")
    assert env.list_profiles(settings) == []
    assert env.get_password("lab") is None


def test_credencial_so_na_memoria_da_sessao(settings, monkeypatch):
    """A senha digitada não aparece em nenhum arquivo da pasta de dados nem no chaveiro; sair da sessão apaga."""
    from polycalc.pipeline import environment as env

    segredo = "frase-secreta-da-chave-9271"
    env.save_profile(settings, {"name": "slurm1", "host": "slurm.exemplo.org", "username": "pesquisador", "auth": "key",
                                "scheduler": "slurm", "remote_dir": "/scratch/pesquisador"})
    assert env.list_profiles(settings)[0]["unlocked"] is False
    env.unlock("slurm1", segredo)
    assert env.list_profiles(settings)[0]["unlocked"] is True
    assert segredo not in repr(env.list_profiles(settings))
    for path in settings.home.rglob("*"):
        if path.is_file():
            assert segredo.encode() not in path.read_bytes(), path
    assert not hasattr(env, "keyring")
    env.lock_all()
    assert env.get_password("slurm1") is None
    with pytest.raises(ValueError):
        env.unlock("slurm1", "")


def test_perfil_com_senha_pede_desbloqueio_na_sessao(settings):
    from polycalc.pipeline import environment as env

    env.save_profile(settings, {"name": "pbs1", "host": "pbs1", "username": "pesquisador", "auth": "password",
                                "scheduler": "slurm", "remote_dir": "/scratch/pesquisador"})
    with pytest.raises(env.RemoteError, match="nesta sessão"):
        env.connect(env.get_profile(settings, "pbs1"))


def test_niveis_de_extracao_padrao_e_so_resumos():
    from polycalc.pipeline import environment as env
    from polycalc.pipeline.schema import FETCH_DEFAULT, FETCH_LEVELS, default_config, validate_config

    assert FETCH_DEFAULT == "summary" == default_config()["fetch"]
    assert set(FETCH_LEVELS) == set(env.FETCH_PATTERNS)
    config = default_config()
    assert validate_config(config)[0]["fetch"] == "summary"
    config["fetch"] = "tudo"
    assert any("extração" in e for e in validate_config(config)[1])
    resumo, importantes = env.FETCH_PATTERNS["summary"], env.FETCH_PATTERNS["important"]
    assert "*.err" not in resumo and "*.err" in importantes and env.FETCH_PATTERNS["full"] is None
    # R6: o quadrupolo na geometria centrada (#46) precisa destes três também na coleta padrão.
    assert {"quad.out", "quad/input.xyz", "xtb.err"} <= set(resumo)


def test_basis_has_no_neutral_default_anywhere(neutral_presets):
    """Sem pacote de padrões a base é escolha obrigatória em todos os cálculos com base atômica."""
    from polycalc.pipeline import schema

    assert schema.DEFAULT_BASIS is None
    bases = [prm for s in schema.STAGES for prm in s["params"] if prm["key"] == "basis"]
    assert bases and all(prm["default"] is None for prm in bases)


def test_dft_single_point_has_no_default_functional(neutral_presets):
    """Ponto único exige escolha do usuário (um padrão de otimização não vale para ele)."""
    opt_cfg, errors, _ = validate_config(with_user_choices({"stages": {"dft": {"enabled": True}}}))
    assert opt_cfg["stages"]["dft"]["params"]["functional"] == "PBE0" and not errors
    sp_cfg, errors, _ = validate_config({"stages": {"dft": {"enabled": True, "params": {"task": "SP"}}}})
    assert sp_cfg["stages"]["dft"]["params"]["functional"] is None
    assert any("ponto único" in e for e in errors)
    chosen, errors, _ = validate_config({"stages": {"dft": {"enabled": True, "params": {"task": "SP", "functional": "wB97M-V"}}}})
    assert chosen["stages"]["dft"]["params"]["functional"] == "wB97M-V"
    assert not [e for e in errors if "ponto único" in e]


def test_gxtb_tblite_uses_xtb_flag_without_vipea():
    """g-xTB dentro do xtb (6.7.1+, tblite): --gxtb no lugar de --gfn N, sem driver e sem --vipea."""
    prm = {**default_config()["stages"]["xtb"]["params"], "method": "gxtb_tblite", "vipea": True}
    args = inputs.xtb_args(prm, opt=True)
    assert args[0] == "--gxtb" and "--gfn" not in args and args[1:3] == ["--opt", prm["opt_level"]]
    script = inputs.xtb_stage_script(prm)
    assert '"$XTB" "$inp" --gxtb --opt' in script
    assert "--driver" not in script and "$GXTB" not in script and "--vipea" not in script and "props.out" not in script


def test_omp_stacksize_fits_job_memory():
    """Pilha OpenMP por thread: 16 GB e 8 núcleos dão 1024M (8 x 4G estourava o limite do PBS); sem memória, 4G do run.sh."""
    assert inputs.omp_stacksize("16gb", 8) == "1024M"
    assert inputs.omp_stacksize("64gb", 4) == "4096M" and inputs.omp_stacksize("2gb", 8) == "256M"
    assert inputs.omp_stacksize(None, 8) is None
    pbs = inputs.submit_script("pbs", "PIPE-X", {"ntasks": 8, "mem": "16gb"})
    assert "export POLYCALC_OMP_STACKSIZE=1024M" in pbs
    assert "POLYCALC_OMP_STACKSIZE" not in inputs.submit_script("pbs", "PIPE-X", {"ntasks": 8})
    prm = default_config()["stages"]["xtb"]["params"]
    assert "export OMP_STACKSIZE=${POLYCALC_OMP_STACKSIZE:-4G}" in inputs.xtb_stage_script(prm)
