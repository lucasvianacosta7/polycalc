"""``polycalc check`` e instalação (E10-S04: AC-10-5; risco R-22).

"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from polycalc import cli
from polycalc.pipeline import environment as env

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def fake_path(tmp_path, monkeypatch):
    bindir = tmp_path / "bin com espaço e acento ç"
    bindir.mkdir()
    for name in ("xtb", "orca", "orca_scf"):  # o ORCA de verdade traz os módulos (orca_scf…) na mesma pasta
        f = bindir / name
        f.write_text("#!/bin/sh\n")
        f.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("POLYCALC_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(env, "bundled_path", lambda: "")  # o xtb do ambiente de teste (se houver) não entra
    return bindir


def by_key(report):
    return {r["key"]: r for r in report}


def test_u1_report_states_per_system(fake_path):
    from polycalc.config import load_settings

    settings = load_settings()
    linux = by_key(env.tool_report(settings, "linux"))
    assert linux["XTB"]["state"] == "found" and str(fake_path) in linux["XTB"]["path"]
    assert linux["ORCA"]["state"] == "found"
    assert linux["STDA"]["state"] == "missing" and linux["GXTB"]["state"] == "missing"
    for system in ("windows", "macos"):
        assert by_key(env.tool_report(settings, system))["GXTB"]["state"] == "unavailable"


def test_u2_labels_are_portuguese(fake_path, capsys):
    cli.main(["check"])
    out = capsys.readouterr().out
    assert "encontrado" in out and "não encontrado" in out


def test_u3_header_has_system_and_versions(fake_path, capsys):
    cli.main(["check"])
    out = capsys.readouterr().out
    assert out.startswith("PolyCalc ") and "Sistema:" in out and f"Python:  {sys.version.split()[0]}" in out


def test_u5_install_guides_cover_the_steps():
    """Guias de instalação (macOS e Linux) e de atualização por tag assinada."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("environment.yml", "pip install", "polycalc check"):
        assert needle in readme, needle
    guide = (ROOT / "docs" / "ATUALIZACAO-LAB.md").read_text(encoding="utf-8")
    for needle in ("installer/build.sh", "allowed_signers", "polycalc setup https://", "git tag -s"):
        assert needle in guide, needle


def test_i1_cli_check_exit_code_and_lines(fake_path, capsys):
    code = cli.main(["check"])
    out = capsys.readouterr().out
    assert code == 0  # programas ausentes não derrubam; só o RDKit faria isso
    assert "xTB" in out and "ORCA" in out and "g-xTB" in out and str(fake_path) in out


def test_i2_cli_check_without_rdkit_fails_with_instructions(fake_path, capsys, monkeypatch):
    import polycalc.chem as chem

    monkeypatch.setattr(chem, "RDKIT_AVAILABLE", False)
    code = cli.main(["check"])
    out = capsys.readouterr().out
    assert code == 1 and "environment.yml" in out


def test_u1_another_program_called_orca_is_not_the_quantum_chemistry_orca(tmp_path, monkeypatch, capsys):
    """Caso real (2026-11-18): /opt/homebrew/bin/orca era o app Orca (Electron), não o ORCA de química."""
    from polycalc.config import load_settings

    app_bin = tmp_path / "Orca.app" / "Contents" / "Resources" / "bin"
    app_bin.mkdir(parents=True)
    impostor = app_bin / "orca"
    impostor.write_text("#!/usr/bin/env bash\nexec electron cli.js \"$@\"\n")
    impostor.chmod(0o755)
    path_dir = tmp_path / "homebrew-bin"
    path_dir.mkdir()
    (path_dir / "orca").symlink_to(impostor)
    monkeypatch.setenv("PATH", str(path_dir))
    monkeypatch.setattr(env, "bundled_path", lambda: "")
    monkeypatch.setenv("POLYCALC_HOME", str(tmp_path / "home"))
    settings = load_settings()
    tools = env.load_tools(settings)
    assert tools["ORCA"]["found"] is False and tools["ORCA"]["resolved"] is None
    assert "orca_scf" in tools["ORCA"]["note"] and str(path_dir / "orca") in tools["ORCA"]["note"]
    report = by_key(env.tool_report(settings, "macos"))["ORCA"]
    assert report["state"] == "missing" and report["note"]
    cli.main(["check"])
    assert "não é o ORCA de química" in capsys.readouterr().out
    assert "ORCA" not in env.tool_env(settings) or env.tool_env(settings).get("ORCA") != str(path_dir / "orca")


def test_u1_orca_configured_by_hand_is_trusted(tmp_path, monkeypatch):
    """Caminho escolhido pelo pesquisador em Ambiente → Programas: a escolha é dele (o teste local usa um falso)."""
    from polycalc.config import load_settings

    fake = tmp_path / "orca"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    monkeypatch.setattr(env, "bundled_path", lambda: "")
    monkeypatch.setenv("POLYCALC_HOME", str(tmp_path / "home"))
    settings = load_settings()
    env.save_tools(settings, {"ORCA": str(fake)})
    assert env.load_tools(settings)["ORCA"]["found"] is True


def test_u1_programs_shipped_with_polycalc_are_found_without_activating_the_environment(tmp_path, monkeypatch):
    """Instalador stand-alone (E19): o xtb que vem junto é achado mesmo com o PATH vazio (atalho, duplo clique)."""
    from polycalc.config import load_settings

    prefix_bin = tmp_path / "PolyCalc" / "bin"
    prefix_bin.mkdir(parents=True)
    for name in ("python", "xtb", "obabel"):
        f = prefix_bin / name
        f.write_text("#!/bin/sh\n")
        f.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(prefix_bin / "python"))
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "PolyCalc"))
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    monkeypatch.setenv("POLYCALC_HOME", str(tmp_path / "home"))
    tools = env.load_tools(load_settings())
    assert tools["XTB"]["resolved"] == str(prefix_bin / "xtb") and tools["OBABEL"]["found"]
    assert not tools["STDA"]["found"]
