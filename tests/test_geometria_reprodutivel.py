"""Geometria de partida reprodutível entre máquinas: proveniência, reutilização, aviso de divergência e CLI.

Só moléculas sintéticas pequenas (bitiofeno genérico com [*:1]/[*:2]). Uma "outra máquina" é simulada com um segundo
diretório de dados; a divergência de plataforma é simulada editando o registro salvo.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from polycalc.cli import main

pytest.importorskip("rdkit")

from polycalc.pipeline import geometry as GEO  # noqa: E402
from polycalc.pipeline import geometry_store as G  # noqa: E402

UNIT = "[*:1]c1ccc(-c2ccc([*:2])s2)s1"  # bitiofeno genérico
CSV = "mol_name,smiles_F*\nBT,[*:1]c1ccc(-c2ccc([*:2])s2)s1\n"
FF = {"builder": "units", "method": "MMFF94", "fallback_uff": False, "dihedral": "none", "dihedral_table": "",
      "same_unit_conformer": True, "n_conformers": 8, "max_iters": 2000, "seed": 42}


def units(n: int, **kw) -> GEO.GeometryResult:
    return GEO.build_3d_units(UNIT, n, "MMFF94", FF["n_conformers"], FF["max_iters"], FF["seed"], **kw)


# ---------------------------------------------------------------- construção e proveniência


def test_reconstruir_da_unidade_salva_da_as_mesmas_coordenadas_em_n_1_a_3():
    ref = units(3)
    saved = json.loads(json.dumps(ref.unit))  # ida e volta pelo JSON, como no arquivo do estudo
    assert ref.unit and saved["conformer_id"] == ref.unit_conformer_id
    for n in (1, 2, 3):
        original = units(n, unit_conformer=ref.unit_conformer_id)
        rebuilt = units(n, unit_coords=saved)
        assert rebuilt.source == "reconstruida" and rebuilt.n_conformers_embedded == 1
        assert rebuilt.formula == original.formula
        assert G.xyz_sha256(rebuilt.xyz) == G.xyz_sha256(original.xyz)
        assert G.rmsd(rebuilt.xyz, original.xyz) == pytest.approx(0.0, abs=1e-6)


def test_registro_de_proveniencia_tem_todos_os_campos():
    geo = units(2)
    prov = G.provenance(geo, G.recipe(UNIT, FF), 2)
    env = prov["environment"]
    for key in ("polycalc", "rdkit", "numpy", "python", "system", "machine"):
        assert env[key], key
    for key in ("method", "method_used", "seed", "n_conformers", "unit_conformer_id", "dihedral_mode", "builder"):
        assert key in prov and prov[key] is not None, key
    assert len(prov["coords_sha256"]) == 64 and len(prov["unit_sha256"]) == 64
    assert prov["key"] == G.recipe_key(G.recipe(UNIT, FF)) and "4 casas" in prov["hash_rule"]


def test_hash_ignora_ruido_abaixo_de_4_casas_e_trata_menos_zero():
    a = "2\nt\nC 0.00000001 1.0 2.0\nH -0.00000001 1.5 2.0\n"
    b = "2\nt\nC 0.00000004 1.00000003 2.0\nH 0.0 1.5 2.0\n"
    assert G.xyz_sha256(a) == G.xyz_sha256(b)
    assert G.xyz_sha256(a) != G.xyz_sha256("2\nt\nC 0.001 1.0 2.0\nH 0.0 1.5 2.0\n")


def test_unidade_salva_de_outra_molecula_e_recusada():
    other = GEO.build_3d_units("[*:1]c1ccc([*:2])o1", 1, "MMFF94", 4, 500, 42).unit
    with pytest.raises(GEO.GeometryError, match="não corresponde"):
        units(1, unit_coords=other)


def test_geometria_salva_passa_de_novo_pela_guarda_de_valencia():
    geo = units(1)
    lines = geo.xyz.splitlines()
    h_lines = [i for i, line in enumerate(lines[2:], start=2) if line.startswith("H")]
    broken = [line for i, line in enumerate(lines) if i != h_lines[0]]
    broken[0] = str(int(broken[0]) - 1)
    with pytest.raises(GEO.FreeValenceError):
        GEO.from_saved("\n".join(broken) + "\n", geo.report(), "c1ccc(-c2cccs2)s1")


# ---------------------------------------------------------------- pacote pela CLI


def cli(capsys, *argv: str):
    code = main(list(argv))
    out, err = capsys.readouterr()
    text = out if out.strip() else err
    if "--json" in argv and text.strip():
        return code, json.loads(text)
    return code, text


def config_file(tmp_path: Path) -> str:
    off = {"enabled": False}
    cfg = {"stages": {"oligomer": {"params": {"n_units": [1, 2, 3]}}, "ff": {"params": FF}, "xtb": off, "stda": off,
                      "dft": off, "tddft": off, "desc": off}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return str(path)


@pytest.fixture()
def study(tmp_path, capsys, monkeypatch, neutral_presets):
    monkeypatch.delenv("POLYCALC_DB_URL", raising=False)
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)

    def make(name: str) -> str:
        home = str(tmp_path / name)
        cli(capsys, "estudo", "--home", home, "criar", "Sintético", "--codigo", "SIN")
        csv_path = tmp_path / "bt.csv"
        csv_path.write_text(CSV, encoding="utf-8")
        code, out = cli(capsys, "estudo", "--home", home, "importar-polimeros", "SIN", str(csv_path), "--json")
        assert code == 0, out
        return home

    return make


def package(capsys, home: str, cfg: str, *extra: str) -> tuple[int, dict]:
    code, out = cli(capsys, "estudo", "--home", home, "pacote", "SIN", "--config", cfg, "--json", *extra)
    return code, out


def no_new_geometry(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("não devia gerar geometria nova")

    monkeypatch.setattr(GEO, "build_3d", boom)


def test_pacote_guarda_e_reaproveita_as_geometrias_por_padrao(study, tmp_path, capsys, monkeypatch):
    home, cfg = study("maquina_a"), config_file(tmp_path)
    code, first = package(capsys, home, cfg)
    assert code == 0, first
    geos = first["pacotes"][0]["geometrias"]
    assert len(geos) == 3 and {g["source"] for g in geos.values()} == {"gerada"}
    folder = Path(first["pacotes"][0]["pasta"])
    for mol_dir in geos:
        prov = json.loads((folder / mol_dir / "00_ff" / "geom_provenance.json").read_text())
        assert prov["coords_sha256"] == G.xyz_sha256((folder / mol_dir / "00_ff" / "geom.xyz").read_text())

    no_new_geometry(monkeypatch)
    code, second = package(capsys, home, cfg)
    assert code == 0, second
    again = second["pacotes"][0]["geometrias"]
    assert {g["source"] for g in again.values()} == {"reutilizada"}
    assert sorted(g["sha256"] for g in again.values()) == sorted(g["sha256"] for g in geos.values())

    code, out = cli(capsys, "estudo", "--home", home, "geometrias", "conferir", "SIN", second["pacotes"][0]["pasta"], "--json")
    assert code == 0 and out["igual"] == 3


def test_outra_maquina_parte_das_mesmas_coordenadas_pelo_arquivo_exportado(study, tmp_path, capsys, monkeypatch):
    cfg = config_file(tmp_path)
    home_a = study("maquina_a")
    code, first = package(capsys, home_a, cfg)
    assert code == 0, first
    bundle = tmp_path / "geometrias.json"
    code, out = cli(capsys, "estudo", "--home", home_a, "geometrias", "exportar", "SIN", "--saida", str(bundle), "--json")
    assert code == 0 and out["oligomeros"] == 3

    # Simula origem em outra plataforma no arquivo exportado para conferir preservação na proveniência reutilizada
    exported = json.loads(bundle.read_text(encoding="utf-8"))
    expected_unit_sha = exported["entries"][0]["unit"]["sha256"]
    origin_created = {}
    for n, item in exported["entries"][0]["oligomers"].items():
        item["provenance"]["environment"].update(system="SistemaOrigem", machine="arquitetura-origem")
        origin_created[int(n)] = item["provenance"]["created"]
    bundle.write_text(json.dumps(exported), encoding="utf-8")

    home_b = study("maquina_b")
    code, out = cli(capsys, "estudo", "--home", home_b, "geometrias", "importar", "SIN", str(bundle), "--json")
    assert code == 0 and out["oligomeros"] == 3
    no_new_geometry(monkeypatch)
    code, second = package(capsys, home_b, cfg)
    assert code == 0, second
    a = sorted(g["sha256"] for g in first["pacotes"][0]["geometrias"].values())
    b = sorted(g["sha256"] for g in second["pacotes"][0]["geometrias"].values())
    assert a == b
    folder_b = Path(second["pacotes"][0]["pasta"])
    for mol_dir, info in second["pacotes"][0]["geometrias"].items():
        prov = json.loads((folder_b / mol_dir / "00_ff" / "geom_provenance.json").read_text(encoding="utf-8"))
        assert prov["source"] == "reutilizada"
        assert prov["unit_sha256"] == expected_unit_sha
        assert prov["origin_environment"]["system"] == "SistemaOrigem"
        assert prov["origin_environment"]["machine"] == "arquitetura-origem"
        assert prov["origin_created"] == origin_created[info["n_units"]]

    # importar de novo o mesmo arquivo não muda nada
    code, out = cli(capsys, "estudo", "--home", home_b, "geometrias", "importar", "SIN", str(bundle), "--json")
    assert code == 0 and out["iguais"] == 3 and out["receitas"] == 0


def _simulate_other_platform(home: str) -> None:
    """Registro salvo como se viesse de outra arquitetura, com o N=2 deslocado (outro confôrmero)."""
    folder = next((Path(home) / "geometrias").iterdir())
    path = next(folder.glob("*.json"))
    entry = json.loads(path.read_text())
    item = entry["oligomers"]["2"]
    lines = item["xyz"].splitlines()
    sym, x, y, z = lines[2].split()
    lines[2] = f"{sym} {float(x) + 0.8:.8f} {y} {z}"
    item["xyz"] = "\n".join(lines) + "\n"
    item["sha256"] = G.xyz_sha256(item["xyz"])
    item["provenance"]["environment"].update(system="SistemaSimulado", machine="arquitetura-simulada")
    G.save_entry(Path(home), folder.name, entry)


def test_regerar_com_registro_de_outra_plataforma_avisa_e_sai_com_codigo_4(study, tmp_path, capsys):
    home, cfg = study("maquina_a"), config_file(tmp_path)
    code, first = package(capsys, home, cfg)
    assert code == 0
    _simulate_other_platform(home)

    code, out = package(capsys, home, cfg, "--regerar-geometrias")
    assert code == 4, out
    assert len(out["divergencias"]) == 1 and out["divergencias"][0].endswith("_N2")
    warning = " ".join(out["pacotes"][0]["avisos"])
    assert "SistemaSimulado/arquitetura-simulada" in warning and "RMSD" in warning

    code, chk = cli(capsys, "estudo", "--home", home, "geometrias", "conferir", "SIN", first["pacotes"][0]["pasta"], "--json")
    assert code == 4 and chk["divergente"] == 1 and chk["igual"] == 2

    # sem --regerar-geometrias, o pacote parte da geometria salva: nenhuma divergência
    code, out = package(capsys, home, cfg)
    assert code == 0 and out["divergencias"] == []


# ---------------------------------------------------------------- arquivo importado: caminho e formato


def _valid_bundle(study, tmp_path, capsys) -> tuple[str, dict]:
    home, cfg = study("origem"), config_file(tmp_path)
    package(capsys, home, cfg)
    bundle = tmp_path / "ok.json"
    cli(capsys, "estudo", "--home", home, "geometrias", "exportar", "SIN", "--saida", str(bundle))
    return home, json.loads(bundle.read_text())


@pytest.mark.parametrize("mutate, message", [
    (lambda d: "não é json {", "ilegível"),
    (lambda d: {**d, "format": "outro"}, "Não é um arquivo"),
    (lambda d: d["entries"][0]["oligomers"]["1"].update(sha256="0" * 64) or d, "hash não confere"),
    (lambda d: d["entries"][0].update(key="0123456789abcdef") or d, "chave"),
    (lambda d: d["entries"][0]["unit"]["symbols"].__setitem__(0, "Xx1") or d, "símbolo"),
    (lambda d: d["entries"][0]["unit"]["coords"].__setitem__(0, [float("nan"), 0.0, 0.0]) or d, "coordenada"),
    (lambda d: d["entries"].append(json.loads(json.dumps(d["entries"][0]))) or d, "Chave duplicada"),
    (lambda d: d["entries"][0]["oligomers"]["1"].update(xyz=d["entries"][0]["oligomers"]["1"]["xyz"] + "EXTRA lixo\n") or d,
     "incompatíveis"),
])
def test_importar_recusa_arquivo_fora_do_formato(study, tmp_path, capsys, mutate, message):
    _, doc = _valid_bundle(study, tmp_path, capsys)
    home = study("destino")
    bad = mutate(json.loads(json.dumps(doc)))
    path = tmp_path / "ruim.json"
    path.write_text(bad if isinstance(bad, str) else json.dumps(bad), encoding="utf-8")
    code, err = cli(capsys, "estudo", "--home", home, "geometrias", "importar", "SIN", str(path), "--json")
    assert code == 1 and message in err["erro"]
    assert not (Path(home) / "geometrias").exists()  # nada gravado


def test_importar_recusa_caminho_invalido_e_link(study, tmp_path, capsys):
    _, doc = _valid_bundle(study, tmp_path, capsys)
    home = study("destino")
    code, err = cli(capsys, "estudo", "--home", home, "geometrias", "importar", "SIN", str(tmp_path / "nao-existe.json"))
    assert code == 1 and "não encontrado" in err
    code, err = cli(capsys, "estudo", "--home", home, "geometrias", "importar", "SIN", str(tmp_path))
    assert code == 1
    real = tmp_path / "real.json"
    real.write_text(json.dumps(doc))
    try:
        os.symlink(real, tmp_path / "link.json")
    except (OSError, NotImplementedError):
        pytest.skip("sistema sem links simbólicos")
    code, err = cli(capsys, "estudo", "--home", home, "geometrias", "importar", "SIN", str(tmp_path / "link.json"))
    assert code == 1 and "link" in err


def test_importar_geometria_diferente_so_com_substituir(study, tmp_path, capsys):
    home, doc = _valid_bundle(study, tmp_path, capsys)
    item = doc["entries"][0]["oligomers"]["1"]
    lines = item["xyz"].splitlines()
    sym, x, y, z = lines[2].split()
    lines[2] = f"{sym} {float(x) + 0.5:.8f} {y} {z}"
    item["xyz"] = "\n".join(lines) + "\n"
    item["sha256"] = G.xyz_sha256(item["xyz"])
    path = tmp_path / "diferente.json"
    path.write_text(json.dumps(doc))
    code, err = cli(capsys, "estudo", "--home", home, "geometrias", "importar", "SIN", str(path))
    assert code == 1 and "--substituir" in err
    code, out = cli(capsys, "estudo", "--home", home, "geometrias", "importar", "SIN", str(path), "--substituir", "--json")
    assert code == 0 and out["oligomeros"] >= 1


def test_exportar_sem_geometrias_e_conferir_pacote_antigo_sao_recusados(study, tmp_path, capsys):
    home = study("vazio")
    code, err = cli(capsys, "estudo", "--home", home, "geometrias", "exportar", "SIN", "--saida", str(tmp_path / "x.json"))
    assert code == 1 and "ainda não tem" in err
    old = tmp_path / "pacote_antigo"
    old.mkdir()
    (old / "manifest.json").write_text(json.dumps({"pipeline_uid": "PIPE-abcd1234"}))
    code, err = cli(capsys, "estudo", "--home", home, "geometrias", "conferir", "SIN", str(old))
    assert code == 1 and "não registra" in err


def test_registro_corrompido_gera_aviso_e_nao_e_sobrescrito(study, tmp_path, capsys):
    home, cfg = study("corrompido"), config_file(tmp_path)
    code, _ = package(capsys, home, cfg)
    assert code == 0
    folder = next((Path(home) / "geometrias").iterdir())
    store_file = next(folder.glob("*.json"))
    broken_content = "{registro corrompido"
    store_file.write_text(broken_content, encoding="utf-8")

    code, out = package(capsys, home, cfg)
    assert code == 0, out
    warnings = " ".join(out["pacotes"][0]["avisos"])
    assert "Geometrias salvas do estudo ignoradas" in warnings
    assert store_file.read_text(encoding="utf-8") == broken_content


def test_check_package_funciona_com_caminho_via_link_simbolico(study, tmp_path, capsys):
    home, cfg = study("symlink_root"), config_file(tmp_path)
    code, first = package(capsys, home, cfg)
    assert code == 0, first
    folder = Path(first["pacotes"][0]["pasta"])
    project_uid = next((Path(home) / "geometrias").iterdir()).name
    alias = tmp_path / "atalho_pacote"
    try:
        os.symlink(folder, alias)
    except (OSError, NotImplementedError):
        pytest.skip("sistema sem links simbólicos")
    rows = G.check_package(Path(home), project_uid, alias)
    assert len(rows) == 3 and {r["situacao"] for r in rows} == {"igual"}


def test_import_bundle_recusa_chaves_duplicadas_diretamente(study, tmp_path, capsys):
    home, doc = _valid_bundle(study, tmp_path, capsys)
    project_uid = next((Path(home) / "geometrias").iterdir()).name
    dup = json.loads(json.dumps(doc))
    dup["entries"].append(json.loads(json.dumps(dup["entries"][0])))
    with pytest.raises(G.GeometryStoreError, match="Chave duplicada"):
        G.import_bundle(Path(home), project_uid, dup)


def test_n_novo_e_reconstruido_da_unidade_salva_pela_cli(study, tmp_path, capsys):
    home, cfg = study("n_novo"), config_file(tmp_path)
    code, first = package(capsys, home, cfg, "--n", "1", "2")
    assert code == 0, first
    assert {g["source"] for g in first["pacotes"][0]["geometrias"].values()} == {"gerada"}

    code, second = package(capsys, home, cfg, "--n", "1", "2", "3")
    assert code == 0, second
    geos = second["pacotes"][0]["geometrias"]
    by_n = {info["n_units"]: info["source"] for info in geos.values()}
    assert by_n == {1: "reutilizada", 2: "reutilizada", 3: "reconstruida"}
    folder = Path(second["pacotes"][0]["pasta"])
    unit_shas = {
        json.loads((folder / mol_dir / "00_ff" / "geom_provenance.json").read_text(encoding="utf-8"))["unit_sha256"]
        for mol_dir in geos
    }
    assert len(unit_shas) == 1 and next(iter(unit_shas)) is not None
