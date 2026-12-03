"""Etapas do pipeline: ordem, etapas ocultas, ajuda em todo campo, listas limpas,
opções completas por pacote e Dinâmica molecular funcional.

Valores esperados escritos à mão a partir da documentação dos programas (ORCA 6, xtb 6.7), não da implementação.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from polycalc.pipeline import inputs
from polycalc.pipeline.schema import STAGES_BY_ID, default_config, schema, validate_config

from .conftest import requires_bash, with_user_choices

WEB = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"


def cfg(**stages):
    config = with_user_choices(default_config())
    for sid, params in stages.items():
        config["stages"][sid]["enabled"] = True
        config["stages"][sid]["params"].update(params)
    normalized, errors, _ = validate_config(config)
    assert not errors, errors
    return normalized


def visible_stages():
    return schema()["stages"]


# ---------------------------------------------------------------- etapas visíveis, ordem e estado


def test_only_multiscale_and_lumerical_are_hidden_and_nothing_is_in_development():
    ids = [s["id"] for s in visible_stages()]
    assert "device" not in ids and "lumerical" not in ids
    assert "md" in ids
    assert {s["status"] for s in visible_stages()} == {"available"}
    assert STAGES_BY_ID["device"]["status"] == STAGES_BY_ID["lumerical"]["status"] == "hidden"


def test_excited_states_come_after_dft():
    ids = [s["id"] for s in visible_stages()]
    assert ids == ["oligomer", "desc", "ff", "xtb", "dftb", "dft", "stda", "tddft", "md", "scan"]


def test_hidden_stages_cannot_be_enabled():
    config = with_user_choices(default_config())
    config["stages"]["lumerical"]["enabled"] = True
    config["stages"]["device"]["enabled"] = True
    normalized, errors, _ = validate_config(config)
    assert not errors
    assert not normalized["stages"]["lumerical"]["enabled"] and not normalized["stages"]["device"]["enabled"]


@requires_bash
def test_run_script_runs_dft_before_stda_so_stda_can_use_the_dft_geometry():
    config = cfg(dft={}, stda={"geometry": "dft"}, tddft={})
    script = inputs.run_script("PIPE-1", "x", "agora", config, ["P_N1"], {"P_N1": 0})
    order = re.findall(r'run_stage "\$MOL" (\w+)', script)
    assert order == ["01_xtb", "04_dft", "02_stda", "05_tddft"]
    assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0


# ---------------------------------------------------------------- ajuda e listas limpas


def test_every_field_has_short_help():
    missing, long = [], []
    for stage in visible_stages():
        for prm in stage["params"]:
            text = (prm.get("help") or "").strip()
            if not text:
                missing.append(f"{stage['id']}.{prm['key']}")
            elif len(text) > 320:
                long.append(f"{stage['id']}.{prm['key']} ({len(text)})")
    assert missing == [] and long == []


def test_dropdown_labels_are_clean_and_caveats_live_in_notes():
    dirty = []
    for stage in visible_stages():
        for prm in stage["params"]:
            for option in prm.get("options") or []:
                label = option["label"]
                if len(label) > 34 or " · " in label or ";" in label or "—" in label:
                    dirty.append(f"{stage['id']}.{prm['key']}: {label}")
                assert option["available"], f"opção indisponível ainda listada: {stage['id']}.{prm['key']} {label}"
    assert dirty == []
    gxtb = next(o for o in STAGES_BY_ID["xtb"]["params"][0]["options"] if o["value"] == "gxtb")
    assert gxtb["label"] == "g-xTB" and "Linux" in gxtb["note"]


def test_ui_has_help_buttons_and_no_source_tags():
    js = (WEB / "pipeline.js").read_text(encoding="utf-8")
    for gone in ("sua escolha", "sourceTag", '"src ', "padrão do programa"):
        assert gone not in js, gone
    assert "helpButton(" in js and 'aria-expanded' in js and "Ajuda:" in js
    assert "em desenvolvimento" not in js


# ---------------------------------------------------------------- opções por pacote


def options(stage, key):
    return {o["value"] for o in next(p for p in STAGES_BY_ID[stage]["params"] if p["key"] == key)["options"]}


def test_orca_catalog_is_broad_and_has_no_recommended_group_without_presets(neutral_presets):
    functionals = next(p for p in STAGES_BY_ID["dft"]["params"] if p["key"] == "functional")["options"]
    assert not [o for o in functionals if (o.get("group") or "").startswith("Recomendados")]
    values = {o["value"] for o in functionals}
    assert {"PBE", "BP86", "r2SCAN", "PBE0", "TPSSh", "M062X", "wB97M-V", "LC-BLYP", "B2PLYP", "r2SCAN-3c", "PBEh-3c", "HF-3c"} <= values
    assert len(values) >= 45
    basis = options("dft", "basis")
    assert {"def2-SVP", "def2-TZVP", "def2-QZVPP", "def2-TZVPD", "ma-def2-TZVP", "cc-pVDZ", "aug-cc-pVTZ", "6-31G(d)", "pcseg-1"} <= basis
    assert len(basis) >= 35
    assert options("dft", "dispersion") >= {"none", "D3BJ", "D3ZERO", "D4"}
    assert options("dft", "ri") >= {"RIJCOSX", "RIJONX", "RI", "RIJK", "NORI"}
    assert options("dft", "scf") >= {"LooseSCF", "NormalSCF", "TightSCF", "VeryTightSCF"}
    assert options("dft", "solvation") == {"none", "CPCM", "SMD"}
    assert options("dft", "task") >= {"SP", "Opt", "TightOpt", "Opt Freq", "Freq"}


def test_neutral_defaults_leave_functional_and_basis_to_the_user(neutral_presets):
    d = default_config()["stages"]
    assert d["dft"]["params"]["functional"] is None and d["dft"]["params"]["task"] == "Opt"
    assert d["dft"]["params"]["basis"] is None
    assert d["tddft"]["params"]["functional"] is None and d["tddft"]["params"]["basis"] is None
    _, errors, _ = validate_config(default_config())
    assert {"DFT: informe 'Método / funcional'.", "DFT: informe 'Base'."} <= set(errors)
    _, errors, _ = validate_config(with_user_choices(default_config()))
    assert not errors
    # Método composto escolhido pelo usuário traz base e dispersão próprias: o input sai sem base.
    composite = {**d["dft"]["params"], "functional": "B97-3c", "nprocs": 4, "maxcore": 2000}
    assert "def2" not in inputs.orca_dft_input(composite).splitlines()[0]


def test_composite_method_drops_basis_and_dispersion():
    prm = cfg(dft={"functional": "B97-3c", "basis": "def2-TZVP", "dispersion": "D3BJ", "task": "Opt"})["stages"]["dft"]["params"]
    line = inputs.orca_dft_input(prm).splitlines()[0]
    assert line.startswith("! B97-3c ") and "def2-TZVP" not in line and "D3BJ" not in line and " Opt" in line
    hybrid = cfg(dft={"functional": "B3LYP", "basis": "def2-SVP", "dispersion": "D3BJ", "task": "SP"})["stages"]["dft"]["params"]
    line = inputs.orca_dft_input(hybrid).splitlines()[0]
    assert "B3LYP def2-SVP" in line and "D3BJ" in line


def test_orca_solvation_cpcm_and_smd_and_free_blocks():
    cpcm = cfg(dft={"functional": "B3LYP", "solvation": "CPCM", "solvent": "chloroform"})["stages"]["dft"]["params"]
    text = inputs.orca_dft_input(cpcm)
    assert "CPCM(chloroform)" in text.splitlines()[0] and "smd" not in text.lower()
    smd = cfg(dft={}, tddft={"solvation": "SMD", "solvent": "toluene", "extra_blocks": "%scf\n  MaxIter 300\nend"})["stages"]["tddft"]["params"]
    text = inputs.orca_tddft_input(smd)
    assert "CPCM(toluene)" in text.splitlines()[0]
    assert re.search(r'%cpcm\s+smd true\s+SMDsolvent "toluene"\s+end', text)
    assert "%scf\n  MaxIter 300\nend" in text and text.rstrip().endswith("geom.xyz")


def test_solvation_requires_a_solvent():
    config = default_config()
    config["stages"]["dft"]["enabled"] = True
    config["stages"]["dft"]["params"].update(solvation="SMD", solvent="")
    _, errors, _ = validate_config(config)
    assert any("Solvente" in e for e in errors)


def test_xtb_solvents_and_options():
    solvent = next(p for p in STAGES_BY_ID["xtb"]["params"] if p["key"] == "solvent")
    assert {"chloroform", "toluene", "thf", "water", "ch2cl2"} <= set(solvent["suggestions"])
    assert options("xtb", "solvation") == {"none", "alpb", "gbsa", "cpcmx"}
    assert options("xtb", "method") == {"gfn2", "gfn1", "gfn0", "gfnff", "gxtb", "gxtb_tblite"}
    assert "--acc" in inputs.xtb_flags(cfg(xtb={"acc": 0.5})["stages"]["xtb"]["params"], opt=True)


def test_force_field_list_has_only_what_runs():
    assert options("ff", "method") == {"UFF", "MMFF94", "MMFF94s", "GAFF"}


def test_dftb_sk_sets():
    assert options("dftb", "sk_set") >= {"3ob-3-1", "mio-1-1", "matsci-0-3", "ob2-1-1", "pbc-0-3"}


# ---------------------------------------------------------------- dinâmica molecular (xtb)


def md_params(**over):
    return cfg(md=over)["stages"]["md"]["params"]


def test_md_input_block_follows_xtb_documentation():
    text = inputs.xtb_md_input(md_params(temperature=350, time_ps=20, step_fs=2, dump_fs=100, shake="1", hmass=2, nvt=True))
    assert text.startswith("$md\n") and text.rstrip().endswith("$end")
    for line in ("temp=350", "time=20", "step=2", "dump=100", "shake=1", "hmass=2", "nvt=true"):
        assert re.search(rf"^\s*{re.escape(line)}\b", text, re.M), line


def test_md_defaults_are_the_xtb_defaults():
    prm = md_params()
    assert (prm["engine"], prm["temperature"], prm["time_ps"], prm["step_fs"], prm["dump_fs"], prm["shake"], prm["hmass"], prm["nvt"]) == (
        "gfnff", 298.15, 50, 4, 50, "2", 4, True)


@requires_bash
def test_md_stage_in_run_script_and_command_line():
    config = cfg(md={"engine": "gfnff", "solvation": "alpb", "solvent": "chloroform"})
    script = inputs.run_script("PIPE-1", "x", "agora", config, ["P_N1"], {"P_N1": 0})
    assert 'run_stage "$MOL" 06_md "01_xtb" stage_md' in script
    assert re.search(r'"\$XTB" geom\.xyz --md --input md\.inp --gfnff --chrg 0 --uhf 0 --alpb chloroform', script)
    assert "test -s xtb.trj" in script
    assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0


def test_md_depends_on_a_geometry_stage():
    config = default_config()
    config["stages"]["xtb"]["enabled"] = False
    config["stages"]["md"]["enabled"] = True
    _, errors, _ = validate_config(config)
    assert any("Dinâmica molecular" in e for e in errors)


def test_md_trajectory_parser(tmp_path):
    from polycalc.parsers.md import parse_xtb_md

    frames = "".join(f"3\n energy: {-10.0 - 0.1 * i:.6f} xtb: 6.7.1\nO 0 0 {i * 0.01}\nH 0 0 1\nH 0 1 0\n" for i in range(5))
    (tmp_path / "xtb.trj").write_text(frames)
    (tmp_path / "md.inp").write_text("$md\n  temp=300\n  time=1\n  dump=50\n$end\n")
    result = parse_xtb_md(tmp_path)
    assert result.status == "completed"
    assert result.get("n_frames") == 5 and result.get("n_atoms") == 3
    assert result.get("simulated_time_ps") == pytest.approx(5 * 50 / 1000)
    assert result.get("energy_first_Eh") == pytest.approx(-10.0) and result.get("energy_last_Eh") == pytest.approx(-10.4)
    assert result.get("energy_mean_Eh") == pytest.approx(-10.2)
    empty = tmp_path / "vazio"
    empty.mkdir()
    assert parse_xtb_md(empty).status == "failed"


# ---------------------------------------------------------------- guia de instalação


def test_install_guide_covers_every_program_with_linux_first(tmp_path):
    from fastapi.testclient import TestClient

    from .conftest import login
    from polycalc.api import create_app
    from polycalc.config import load_settings

    app = create_app(load_settings(tmp_path / "polycalc_data"), hosts={"testserver"})
    with TestClient(app) as client:
        assert client.get("/api/environment/install-guide").status_code == 401  # só com sessão
        login(client)
        body = client.get("/api/environment/install-guide").json()
    assert body["systems"][0] == "linux" and body["os"] in body["systems"]
    items = {i["key"]: i for i in body["programs"]}
    assert set(items) == {"XTB", "XTB4STDA", "STDA", "DFTBPLUS", "ORCA", "OBABEL", "GXTB"}  # Lumerical fica fora da v1
    visible = {s["id"] for s in schema()["stages"]}
    for item in items.values():
        assert item["state"] in ("found", "missing", "unavailable")
        assert item["used_for"] and set(item["stages"]) <= visible and item["stages"]
        assert item["steps"]["linux"], item["key"]
        assert item["check"]
    assert items["GXTB"]["steps"].get("windows") in (None, [])  # g-xTB só existe para Linux
    assert body["base"]["linux"]  # como instalar o próprio PolyCalc


def test_ui_has_an_installation_entry_point():
    web = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    assert 'href="#/install"' in html
    adv = re.search(r'<details[^>]*id="nav-advanced"[^>]*>(.*?)</details>', html, re.S)
    assert adv and 'href="#/install"' in adv.group(1)
    assert "#\\/install" in (web / "assets" / "app.js").read_text(encoding="utf-8")
    js = (web / "assets" / "pipeline.js").read_text(encoding="utf-8")
    assert "export async function viewInstall" in js and "/api/environment/install-guide" in js
