"""Torções de um XYZ pronto: girar diedros escolhidos e tabela das torções entre anéis (lacunas 92 e 93).

Moléculas pequenas e genéricas (bitiofeno, fenil-tiofeno, tertiofeno, trifenilbenzeno), com coordenadas geradas
aqui pelo RDKit ou escritas à mão; nenhum programa de química roda.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import time
from pathlib import Path

import numpy as np
import pytest
from rdkit import Chem
from rdkit.Chem import AllChem

from polycalc.chem import torsions as T
from polycalc.chem.geometry_check import dihedral_deg
from polycalc.cli import main as cli_main

from .conftest import make_symlink

BITIOFENO = "c1ccc(s1)-c1cccs1"  # átomos 0-4 (S = 4) e 5-9 (S = 9); ligação entre anéis 3-5
S_C_C_S = (4, 3, 5, 9)  # base 0
FENIL_TIOFENO = "c1ccc(s1)-c1ccccc1"  # tienila: 8 átomos com H; fenila: 11
TERTIOFENO = "c1ccc(s1)-c1ccc(s1)-c1cccs1"
TRIFENILBENZENO = "c1ccc(cc1)-c1cc(cc(c1)-c1ccccc1)-c1ccccc1"
HEXIL_BITIOFENO = "CCCCCCc1ccsc1-c1cccs1"
NAFTIL_TIOFENO = "c1ccc2ccccc2c1-c1cccs1"
ESTILBENO = "c1ccccc1C=Cc1ccccc1"
COLUNAS = ["arquivo", "sha256_xyz", "base_indices", "parte", "atomo_a", "atomo_b", "atomo_c", "atomo_d", "elementos",
           "phi_graus", "abs_phi_graus", "desvio_do_plano_graus", "quadrante"]


def _xyz(smiles: str, title: str = "sintetica") -> str:
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    assert AllChem.EmbedMolecule(mol, randomSeed=11) == 0
    conf = mol.GetConformer()
    rows = []
    for i, atom in enumerate(mol.GetAtoms()):
        p = conf.GetAtomPosition(i)
        rows.append(f"{atom.GetSymbol()} {p.x:.6f} {p.y:.6f} {p.z:.6f}")
    return "\n".join([str(mol.GetNumAtoms()), title, *rows]) + "\n"


def _write(folder: Path, name: str, text: str) -> Path:
    p = folder / name
    p.write_text(text, encoding="utf-8")
    return p


def _coords(path: Path) -> np.ndarray:
    return T.read_xyz(path.read_bytes()).coords


def _girar(tmp_path: Path, xyz: Path, *diedros: str, base: int = 1, saida: str = "girado.xyz",
           extra: tuple[str, ...] = ()) -> int:
    args = ["estudo", "girar-diedros", str(xyz), "--base", str(base), "--saida", str(tmp_path / saida), *extra]
    for d in diedros:
        args += ["--diedro", d]
    return cli_main(args)


def _b1(atoms: tuple[int, ...]) -> str:
    return ",".join(str(i + 1) for i in atoms)


# --------------------------------------------------------------------------- girar


@pytest.mark.parametrize("alvo", [0.0, 37.5, -150.0, 180.0, 90.0, -0.5, 179.95])
def test_rotate_and_measure_back(tmp_path, capsys, alvo):
    """Gira o S-C-C-S do bitiofeno até o alvo e mede de volta no arquivo gravado, com a medida do PolyCalc."""
    xyz = _write(tmp_path, "bitiofeno.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}={alvo}") == 0, capsys.readouterr().err
    phi = dihedral_deg(_coords(tmp_path / "girado.xyz"), *S_C_C_S)
    assert abs(T._wrap(phi - alvo)) < 0.1
    assert abs(T._wrap(phi - alvo)) < 1e-6, "a conta é exata; 0,1° é só o aceite do pedido"


def test_rotation_is_rigid_and_moves_only_the_smaller_side(tmp_path, capsys):
    """Fenil-tiofeno: a tienila (8 átomos) é o lado menor; gira em bloco e a fenila não sai do lugar, peça-se o
    diedro num sentido (lado de c = fenila) ou no outro (lado de c = tienila)."""
    xyz = _write(tmp_path, "ft.xyz", _xyz(FENIL_TIOFENO))
    before = _coords(xyz)
    thienyl = sorted(T._side(T.read_xyz(xyz.read_bytes()).adj, 3, (5, 3)))
    assert len(thienyl) == 8 and 4 in thienyl and 5 not in thienyl
    phenyl = [i for i in range(len(before)) if i not in thienyl]
    for k, atoms in enumerate([(4, 3, 5, 6), (6, 5, 3, 4)]):
        out = f"g{k}.xyz"
        assert _girar(tmp_path, xyz, f"{_b1(atoms)}=-63", saida=out) == 0, capsys.readouterr().err
        after = _coords(tmp_path / out)
        assert abs(dihedral_deg(after, *atoms) + 63) < 1e-6
        assert np.allclose(after[phenyl], before[phenyl], atol=1e-9), "o lado maior fica parado"
        inner = lambda c: np.linalg.norm(c[thienyl][:, None] - c[thienyl][None], axis=2)  # noqa: E731
        assert np.allclose(inner(after), inner(before), atol=1e-6), "o lado girado não se deforma"
        assert not np.allclose(after[thienyl], before[thienyl], atol=1e-3)
        record = json.loads((tmp_path / f"g{k}.origem.json").read_text(encoding="utf-8"))
        assert record["diedros"][0]["atomos_movidos"] == 8


def test_tie_moves_the_c_side(tmp_path, capsys):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    before = _coords(xyz)
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=120") == 0, capsys.readouterr().err
    after = _coords(tmp_path / "girado.xyz")
    assert np.allclose(after[:5], before[:5], atol=1e-9), "empate (8 + 8 átomos): gira o lado de c"


def test_origin_record(tmp_path, capsys):
    xyz = _write(tmp_path, "bitiofeno.xyz", _xyz(BITIOFENO))
    phi0 = dihedral_deg(_coords(xyz), *S_C_C_S)
    assert _girar(tmp_path, xyz, "5,4,6,10=145.25", base=1) == 0, capsys.readouterr().err
    out = tmp_path / "girado.xyz"
    record = json.loads((tmp_path / "girado.origem.json").read_text(encoding="utf-8"))
    assert record["entrada"] == {"arquivo": "bitiofeno.xyz", "sha256": hashlib.sha256(xyz.read_bytes()).hexdigest()}
    assert record["saida"] == {"arquivo": "girado.xyz", "sha256": hashlib.sha256(out.read_bytes()).hexdigest()}
    assert record["base_indices"] == 1 and record["comando"] == "estudo girar-diedros"
    (row,) = record["diedros"]
    assert row["atomos"] == [5, 4, 6, 10] and row["ligacao"] == [4, 6]
    assert row["antes_graus"] == pytest.approx(phi0, abs=1e-6)
    assert row["alvo_graus"] == 145.25 and row["depois_graus"] == pytest.approx(145.25, abs=1e-6)
    assert "dihedral_deg" in record["medida"]
    assert hashlib.sha256(xyz.read_bytes()).hexdigest() in out.read_text(encoding="utf-8").splitlines()[1]
    text = capsys.readouterr().out
    assert "5-4-6-10" in text and "145.25°" in text and "girado.origem.json" in text


def test_base_zero_and_one_point_to_the_same_atoms(tmp_path, capsys):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, "4,3,5,9=33", base=0, saida="z.xyz") == 0
    assert _girar(tmp_path, xyz, "5,4,6,10=33", base=1, saida="u.xyz") == 0
    assert (tmp_path / "z.xyz").read_bytes() == (tmp_path / "u.xyz").read_bytes()
    capsys.readouterr()
    assert _girar(tmp_path, xyz, "0,4,6,10=33", base=1, saida="x.xyz") == 1
    assert "primeiro átomo é o 1" in capsys.readouterr().err


def test_several_bonds_in_one_call(tmp_path, capsys):
    xyz = _write(tmp_path, "t.xyz", _xyz(TERTIOFENO))
    geo = T.read_xyz(xyz.read_bytes())
    first, second = (tuple(t["atomos"]) for t in T.inter_ring_torsions(geo))
    assert _girar(tmp_path, xyz, f"{_b1(first)}=150", f"{_b1(second)}=-30") == 0, capsys.readouterr().err
    after = _coords(tmp_path / "girado.xyz")
    assert abs(dihedral_deg(after, *first) - 150) < 1e-6 and abs(dihedral_deg(after, *second) + 30) < 1e-6
    record = json.loads((tmp_path / "girado.origem.json").read_text(encoding="utf-8"))
    assert [r["alvo_graus"] for r in record["diedros"]] == [150, -30]


def test_ring_bond_is_refused(tmp_path, capsys):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, "1,2,3,4=10") == 1
    err = capsys.readouterr().err
    assert "anel" in err and "1-2-3-4" in err
    assert _girar(tmp_path, xyz, "5,1,2,3=10") == 1, "ligação do 1º átomo do arquivo também é de anel"
    assert "anel" in capsys.readouterr().err
    assert not (tmp_path / "girado.xyz").exists() and not (tmp_path / "girado.origem.json").exists()
    with pytest.raises(T.TorsionError, match="anel"):
        T.check_requests(T.read_xyz(xyz.read_bytes()), [T.Request((0, 1, 2, 3), 10.0)])


@pytest.mark.parametrize("diedro, trecho", [
    ("5,4,6,99=10", "fora da molécula"),
    ("5,4,6,5=10", "diferentes"),
    ("5,4,7,10=10", "cadeia ligada"),
    ("1,4,6,10=10", "cadeia ligada"),
    ("5,4,6,1=10", "cadeia ligada"),
    ("5;4;6;10=10", "ilegível"),
    ("5,4,6,10=", "ilegível"),
    ("5,4,6,10=nan", "ilegível"),
    ("5,4,6,10=1e400", "ilegível"),
    ("5,4,6,10=" + "9" * 50, "ilegível"),
    ("5,4,6,10=12345", "ilegível"),
    ("5,4,6,10=３０", "ilegível"),
])
def test_bad_requests_are_refused(tmp_path, capsys, diedro, trecho):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    code = _girar(tmp_path, xyz, diedro)
    err = capsys.readouterr().err
    assert code == 1 and trecho in err
    assert not (tmp_path / "girado.xyz").exists()


def test_any_bonded_chain_is_accepted(tmp_path, capsys):
    """O diedro não precisa ser o S-C-C-S: qualquer cadeia ligada a-b-c-d com b-c fora de anel serve."""
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, "3,4,6,7=-12") == 0, capsys.readouterr().err
    assert abs(dihedral_deg(_coords(tmp_path / "girado.xyz"), 2, 3, 5, 6) + 12) < 1e-6


def test_target_is_wrapped_and_must_be_finite(tmp_path, capsys):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=270") == 0, capsys.readouterr().err
    record = json.loads((tmp_path / "girado.origem.json").read_text(encoding="utf-8"))
    assert record["diedros"][0]["alvo_graus"] == -90.0, "alvo em (-180, 180], como a medida"
    geo = T.read_xyz(xyz.read_bytes())
    for bad in (math.nan, math.inf):
        with pytest.raises(T.TorsionError, match="finito"):
            T.check_requests(geo, [T.Request(S_C_C_S, bad)])


def test_a_rotation_that_misses_is_caught(tmp_path, monkeypatch):
    """A conferência no arquivo gravado pega uma rotação que não chegou ao alvo."""
    geo = T.read_xyz(_xyz(BITIOFENO).encode())
    monkeypatch.setattr(T, "_rotate", lambda *a, **k: None)
    with pytest.raises(T.TorsionError, match="a medida dá"):
        T.rotated_xyz(geo, [T.Request(S_C_C_S, 77.0)], "x", 1)


def test_ring_bonds_are_not_bridges():
    """Pontes = ligações fora de anel, inclusive a do 1º átomo visitado."""
    ring = "6\nanel\n" + "".join(
        f"C {1.4 * math.cos(k * math.pi / 3):.6f} {1.4 * math.sin(k * math.pi / 3):.6f} 0\n" for k in range(6))
    assert T.bridges(T.read_xyz(ring.encode()).adj) == set()
    chain = "3\ncadeia\nC 0 0 0\nC 1.5 0 0\nC 3.0 0 0\n"
    assert T.bridges(T.read_xyz(chain.encode()).adj) == {(0, 1), (1, 2)}
    geo = T.read_xyz(_xyz(BITIOFENO).encode())
    heavy = {(a, b) for a, b in T.bridges(geo.adj) if geo.symbols[a] != "H" and geo.symbols[b] != "H"}
    assert heavy == {(3, 5)}


def test_same_bond_twice_is_refused(tmp_path, capsys):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, "5,4,6,10=10", "3,4,6,7=40") == 1
    assert "duas vezes" in capsys.readouterr().err


def test_clash_is_refused(tmp_path, capsys):
    """Cadeia C4 escrita à mão: em φ = 0 o 1º e o 4º átomos ficam a 0,9 Å e formariam ligação."""
    text = "4\ncadeia\nC 0.3 1.45 0\nC 0 0 0\nC 1.5 0 0\nC 1.2 -1.45 0\n"
    xyz = _write(tmp_path, "c.xyz", text)
    assert _girar(tmp_path, xyz, "1,2,3,4=120") == 0, capsys.readouterr().err
    assert _girar(tmp_path, xyz, "1,2,3,4=0", saida="choque.xyz") == 1
    err = capsys.readouterr().err
    assert "mudaria as ligações" in err and "1-4" in err
    assert not (tmp_path / "choque.xyz").exists()


def test_output_rules(tmp_path, capsys):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    d = f"{_b1(S_C_C_S)}=20"
    assert _girar(tmp_path, xyz, d) == 0
    first = (tmp_path / "girado.xyz").read_bytes()
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=40") == 1
    assert "--sobrescrever" in capsys.readouterr().err
    assert (tmp_path / "girado.xyz").read_bytes() == first
    (tmp_path / "girado.xyz").unlink()
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=40") == 1, "a origem antiga também não é substituída sem pedir"
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=40", extra=("--sobrescrever",)) == 0
    assert abs(dihedral_deg(_coords(tmp_path / "girado.xyz"), *S_C_C_S) - 40) < 1e-6
    assert _girar(tmp_path, xyz, d, saida="b.xyz") == 1
    assert "cairia em cima do arquivo de entrada b.xyz" in capsys.readouterr().err, "antes do 'já existe'"
    assert _girar(tmp_path, xyz, d, saida="b.xyz", extra=("--sobrescrever",)) == 1
    assert "cairia em cima" in capsys.readouterr().err
    make_symlink(tmp_path / "link.xyz", tmp_path / "alvo.xyz")
    assert _girar(tmp_path, xyz, d, saida="link.xyz", extra=("--sobrescrever",)) == 1
    assert not (tmp_path / "alvo.xyz").exists()
    assert _girar(tmp_path, xyz, d, saida="nada/g.xyz") == 1
    assert "não existe" in capsys.readouterr().err


def test_output_never_lands_on_the_input(tmp_path, capsys):
    """Com --sobrescrever, nem a saída nem a origem podem cair na entrada: outra caixa (APFS), link físico ou a origem
    com o nome da entrada; o mesmo para a --saida da tabela."""
    text = _xyz(BITIOFENO)
    d = f"{_b1(S_C_C_S)}=20"
    xyz = _write(tmp_path, "But.xyz", text)
    os.link(xyz, tmp_path / "fisico.xyz")
    targets = ["fisico.xyz"] + (["but.xyz"] if (tmp_path / "but.xyz").exists() else [])
    for name in targets:
        assert _girar(tmp_path, xyz, d, saida=name, extra=("--sobrescrever",)) == 1, name
        assert "A saída cairia em cima do arquivo de entrada But.xyz" in capsys.readouterr().err
        assert _tabela(str(xyz), "--base", "1", "--saida", str(tmp_path / name), "--sobrescrever") == 1, name
        assert "cairia em cima" in capsys.readouterr().err
    other = _write(tmp_path, "outro.xyz", text)
    assert _tabela(str(other), str(xyz), "--base", "1", "--saida", str(xyz), "--sobrescrever") == 1
    assert "cairia em cima do arquivo de entrada But.xyz" in capsys.readouterr().err
    src = _write(tmp_path, "m.origem.json", text)
    assert _girar(tmp_path, src, d, saida="m.xyz", extra=("--sobrescrever",)) == 1
    assert "A origem cairia em cima do arquivo de entrada m.origem.json" in capsys.readouterr().err
    assert not (tmp_path / "m.xyz").exists()
    assert xyz.read_text(encoding="utf-8") == text and src.read_text(encoding="utf-8") == text


def test_minus_180_is_written_as_180(tmp_path, capsys):
    """A convenção é (-180, 180]: o JSON, a tela e a tabela nunca mostram -180."""
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=-180", extra=("--json",)) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["diedros"][0]["alvo_graus"] == 180.0
    assert abs(doc["diedros"][0]["depois_graus"]) == pytest.approx(180, abs=1e-6)
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=-180", saida="g2.xyz") == 0
    assert "-180" not in capsys.readouterr().out
    assert T.fmt_deg(-179.996) == "180.00" and T.fmt_deg(-0.001) == "0.00" and T.fmt_deg(-179.99) == "-179.99"
    assert T.round_deg(-179.9999999) == 180.0 and T.round_deg(-180.0) == 180.0 and T.round_deg(-179.5) == -179.5
    assert math.copysign(1.0, T.round_deg(-1e-9)) == 1.0, "sem -0.0"


@pytest.mark.parametrize("medida, no_json", [(-179.9999999, 180.0), (-179.996, -179.996)])
def test_measure_just_below_minus_180_is_shown_as_180(tmp_path, capsys, monkeypatch, medida, no_json):
    """Se a releitura der quase -180° (o mesmo ângulo que 180°), a tela mostra 180.00 e o JSON nunca -180."""
    real = T.rotated_xyz

    def near(*args, **kwargs):
        text, done = real(*args, **kwargs)
        done[0]["depois_graus"] = medida
        return text, done

    monkeypatch.setattr(T, "rotated_xyz", near)
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=180") == 0
    assert "→ 180.00°" in capsys.readouterr().out
    record = json.loads((tmp_path / "girado.origem.json").read_text(encoding="utf-8"))
    assert record["diedros"][0]["depois_graus"] == no_json


def test_json_output(tmp_path, capsys):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _girar(tmp_path, xyz, f"{_b1(S_C_C_S)}=-90", extra=("--json",)) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True and doc["diedros"][0]["depois_graus"] == pytest.approx(-90, abs=1e-6)


# --------------------------------------------------------------------------- leitura do XYZ


@pytest.mark.parametrize("text, trecho", [
    ("", "contagem"),
    ("dois\nx\nC 0 0 0\n", "contagem"),
    ("٢\nx\nC 0 0 0\nC 1.5 0 0\n", "contagem"),
    ("9999999\nx\n", "contagem"),
    ("0\nx\n", "de 1 a"),
    ("10001\nx\n", "de 1 a"),
    ("3\nx\nC 0 0 0\nC 1.5 0 0\n", "incompleto"),
    ("2\nx\nC 0 0 0\nXx 1.5 0 0\n", "elemento"),
    ("2\nx\nC 0 0 0\nC 1.5 nan 0\n", "três coordenadas"),
    ("2\nx\nC 0 0 0\nC 1.5 0 inf\n", "três coordenadas"),
    ("2\nx\nC 0 0 0\nC 1.5 0\n", "três coordenadas"),
    ("2\nx\nC 0 0 0\n", "diz 2 átomos e há 1 linha de átomo"),
    ("1\nx\n", "diz 1 átomo e há 0 linhas de átomo"),
    ("2\nx\nC 0 0 0\nC 1.5 0 0\n2\ny\nC 0 0 0\nC 1.6 0 0\n", "linha 5: há texto depois da última linha de átomo"),
    ("1\nx\nC 0 0 0\n\n  \nfim\n", "linha 6: há texto depois"),
    ("2\nx\nC 0 0 0\nC 0.49 0 0\n", "linhas 3 e 4: átomos sobrepostos"),
])
def test_bad_xyz_is_refused(text, trecho):
    with pytest.raises(T.TorsionError, match=trecho):
        T.read_xyz(text.encode())


def test_blank_lines_after_the_atoms_are_fine():
    geo = T.read_xyz(b"2\nx\nC 0 0 0\nC 0.5 0 0\n\n   \n")
    assert geo.symbols == ["C", "C"] and geo.adj == [{1}, {0}]


def test_overlapping_atoms_are_refused_fast():
    """XYZ forjado com tudo no mesmo ponto: recusado logo, sem as n²/2 ligações."""
    text = "\n".join(["2000", "forjado", *["C 0 0 0"] * 2000]) + "\n"
    start = time.perf_counter()
    with pytest.raises(T.TorsionError, match="sobrepostos"):
        T.read_xyz(text.encode())
    assert time.perf_counter() - start < 1


def _crowd(k: int, center: int) -> bytes:
    """Um C (na posição ``center``) com k vizinhos C numa esfera de 1,5 Å (Fibonacci): todos ligados a ele, nenhum
    sobreposto."""
    ring = []
    for i in range(k):
        z = 1 - 2 * (i + 0.5) / k
        r, t = math.sqrt(1 - z * z), math.pi * (3 - math.sqrt(5)) * i
        ring.append(f"C {1.5 * r * math.cos(t):.6f} {1.5 * r * math.sin(t):.6f} {1.5 * z:.6f}")
    rows = [*ring[:center], "C 0 0 0", *ring[center:]]
    return ("\n".join([str(k + 1), "esfera", *rows]) + "\n").encode()


@pytest.mark.parametrize("where", ["primeiro", "meio", "último"])
def test_atom_with_too_many_bonds_is_refused(where):
    """O teto vale para as ligações vindas de antes, de depois e das duas juntas (centro no meio: 8 + 9)."""
    k = T.MAX_NEIGHBORS
    center = {"primeiro": 0, "meio": k // 2, "último": k}[where]
    assert len(T.read_xyz(_crowd(k, min(center, k))).adj[center]) == k
    center = {"primeiro": 0, "meio": k // 2, "último": k + 1}[where]
    with pytest.raises(T.TorsionError, match=f"linha {center + 3}: átomo com mais de {k} ligações"):
        T.read_xyz(_crowd(k + 1, center))


def test_xyz_file_guards(tmp_path, capsys):
    xyz = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    make_symlink(tmp_path / "l.xyz", xyz)
    assert cli_main(["estudo", "tabela-torcoes", str(tmp_path / "l.xyz"), "--base", "1"]) == 1
    assert "link simbólico" in capsys.readouterr().err
    assert cli_main(["estudo", "tabela-torcoes", str(tmp_path / "nao.xyz"), "--base", "1"]) == 1
    _write(tmp_path, "ruim.xyz", "2\nx\nC 0 0 0\n")
    assert cli_main(["estudo", "tabela-torcoes", str(tmp_path / "ruim.xyz"), "--base", "1"]) == 1
    assert "ruim.xyz" in capsys.readouterr().err


def test_bonds_of_a_large_molecule_stay_fast():
    """10 000 átomos numa grade (o teto): as ligações saem linha a linha, sem matriz n × n."""
    grid = [f"C {1.5 * (i % 100):.1f} {1.5 * (i // 100):.1f} 0" for i in range(T.MAX_ATOMS)]
    start = time.perf_counter()
    geo = T.read_xyz(("\n".join([str(T.MAX_ATOMS), "grade", *grid]) + "\n").encode())
    T.bridges(geo.adj)
    assert time.perf_counter() - start < 30
    assert sum(len(a) for a in geo.adj) == 2 * 2 * 99 * 100


# --------------------------------------------------------------------------- tabela


def _tabela(*args: str) -> int:
    return cli_main(["estudo", "tabela-torcoes", *args])


def _rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def test_table_columns_and_order(tmp_path, capsys):
    b = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    t = _write(tmp_path, "t.xyz", _xyz(TERTIOFENO))
    assert _girar(tmp_path, b, f"{_b1(S_C_C_S)}=-147.5") == 0
    girado = tmp_path / "girado.xyz"
    assert _tabela(str(t), str(girado), "--base", "1", "--saida", str(tmp_path / "tab.csv")) == 0, capsys.readouterr()
    assert "Tabela: 3 torções de 2 arquivos em" in capsys.readouterr().out
    text = (tmp_path / "tab.csv").read_text(encoding="utf-8")
    assert text.splitlines()[0] == ",".join(COLUNAS)
    assert list(T.CSV_COLUMNS) == COLUNAS, "colunas e ordem estáveis"
    rows = _rows(tmp_path / "tab.csv")
    assert [r["arquivo"] for r in rows] == ["t.xyz", "t.xyz", "girado.xyz"], "só o nome, na ordem dada"
    assert [r["parte"] for r in rows] == ["esqueleto"] * 3
    last = rows[-1]
    assert (last["atomo_a"], last["atomo_b"], last["atomo_c"], last["atomo_d"]) == ("5", "4", "6", "10")
    assert last["elementos"] == "S-C-C-S" and last["base_indices"] == "1"
    assert last["phi_graus"] == "-147.50" and last["abs_phi_graus"] == "147.50"
    assert last["desvio_do_plano_graus"] == "32.50" and last["quadrante"] == "anti"
    assert last["sha256_xyz"] == hashlib.sha256(girado.read_bytes()).hexdigest()
    assert [[r[f"atomo_{k}"] for k in "abcd"] for r in rows[:2]] == [["5", "4", "6", "10"], ["10", "9", "11", "15"]], \
        "torções do esqueleto na ordem do caminho, de anel em anel"
    assert _tabela(str(t), str(girado), "--base", "1", "--saida", str(tmp_path / "tab2.csv")) == 0
    assert (tmp_path / "tab2.csv").read_bytes() == (tmp_path / "tab.csv").read_bytes(), "mesma entrada, mesmo CSV"


def test_skeleton_starts_at_the_end_with_lower_indices(tmp_path, capsys):
    """Tiofeno central escrito primeiro: o caminho vai da ponta de menores índices até a outra, passando pelo centro."""
    x = _write(tmp_path, "c.xyz", _xyz("c1(-c2cccs2)ccc(s1)-c1cccs1"))
    assert _tabela(str(x), "--base", "0") == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert [(r["atomo_b"], r["atomo_c"]) for r in rows] == [("1", "0"), ("8", "10")]


def test_table_base_zero_and_stdout(tmp_path, capsys):
    b = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    assert _tabela(str(b), "--base", "0") == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert [(r["atomo_a"], r["atomo_b"], r["atomo_c"], r["atomo_d"], r["base_indices"]) for r in rows] == \
        [("4", "3", "5", "9", "0")]
    assert _tabela(str(b), "--base", "1", "--json") == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["colunas"] == COLUNAS and doc["linhas"][0]["atomo_a"] == 5


def test_table_quadrant_from_the_printed_value(tmp_path, capsys):
    b = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    for k, alvo in enumerate((90.004, -90.006, 0.001, -0.001)):
        assert _girar(tmp_path, b, f"{_b1(S_C_C_S)}={alvo}", saida=f"g{k}.xyz") == 0
    capsys.readouterr()
    assert _tabela(*(str(tmp_path / f"g{k}.xyz") for k in range(4)), "--base", "1") == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert [(r["phi_graus"], r["quadrante"]) for r in rows] == \
        [("90.00", "syn"), ("-90.01", "anti"), ("0.00", "syn"), ("0.00", "syn")]


def test_side_chains_and_fused_rings(tmp_path, capsys):
    """Alquila não entra; anéis fundidos (naftila) são um sistema só; anel ligado por ponte de carbono não é torção
    entre anéis (sai a nota no stderr)."""
    files = [_write(tmp_path, f"{k}.xyz", _xyz(s)) for k, s in enumerate((HEXIL_BITIOFENO, NAFTIL_TIOFENO, ESTILBENO))]
    assert _tabela(*map(str, files), "--base", "1") == 0
    out = capsys.readouterr()
    rows = list(csv.DictReader(io.StringIO(out.out)))
    assert [r["arquivo"] for r in rows] == ["0.xyz", "1.xyz"]
    assert rows[0]["elementos"] == "S-C-C-S" and rows[1]["elementos"].endswith("C-C-S")
    assert f"Sem torção entre anéis: {files[2]}" in out.err
    assert _tabela(*map(str, files), "--base", "1", "--json") == 0
    assert json.loads(capsys.readouterr().out)["sem_torcao"] == ["2.xyz"]


def test_lateral_rings_only_on_request(tmp_path, capsys):
    """1,3,5-trifenilbenzeno: o esqueleto é fenila–centro–fenila; a 3ª fenila é lateral."""
    x = _write(tmp_path, "tpb.xyz", _xyz(TRIFENILBENZENO))
    assert _tabela(str(x), "--base", "1") == 0
    assert [r["parte"] for r in csv.DictReader(io.StringIO(capsys.readouterr().out))] == ["esqueleto"] * 2
    assert _tabela(str(x), "--base", "1", "--incluir-laterais") == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert [r[f"atomo_{k}"] for k in "abcd" for r in rows[:1]] == ["3", "4", "7", "8"], \
        "vizinhos de mesmo elemento: o de menor índice"
    assert [(r["parte"], r["atomo_b"], r["atomo_c"]) for r in rows] == \
        [("esqueleto", "4", "7"), ("esqueleto", "11", "13"), ("lateral", "9", "19")], \
        "empate entre as pontas: fica o anel de menores índices; laterais depois do esqueleto"


def test_table_formula_protection(tmp_path, capsys, monkeypatch):
    """Nome de arquivo que a planilha leria como fórmula ganha o ' (proteção do #78); números ficam como estão."""
    x = _write(tmp_path, "=1+1.xyz", _xyz(BITIOFENO))
    _write(tmp_path, "-2.xyz", _xyz(BITIOFENO))
    out = tmp_path / "t.csv"
    monkeypatch.chdir(tmp_path)
    assert _tabela("--base", "1", "--saida", str(out), "--", "=1+1.xyz", "-2.xyz") == 0, capsys.readouterr()
    rows = _rows(out)
    assert [r["arquivo"] for r in rows] == ["'=1+1.xyz", "'-2.xyz"]
    assert rows[0]["phi_graus"].lstrip("-")[0].isdigit(), "ângulo negativo não ganha o '"
    assert x.exists()


def test_table_output_rules(tmp_path, capsys):
    b = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    out = tmp_path / "t.csv"
    assert _tabela(str(b), "--base", "1", "--saida", str(out)) == 0
    assert "Tabela: 1 torção de 1 arquivo em" in capsys.readouterr().out
    assert _tabela(str(b), "--base", "1", "--saida", str(out)) == 1
    assert "--sobrescrever" in capsys.readouterr().err
    assert _tabela(str(b), "--base", "1", "--saida", str(out), "--sobrescrever") == 0


def test_torsion_commands_do_not_open_the_database(tmp_path, capsys):
    b = _write(tmp_path, "b.xyz", _xyz(BITIOFENO))
    home = tmp_path / "home"
    assert cli_main(["estudo", "--home", str(home), "tabela-torcoes", str(b), "--base", "1"]) == 0
    assert cli_main(["estudo", "--home", str(home), "girar-diedros", str(b), "--base", "1", "--diedro", "5,4,6,10=5",
                     "--saida", str(tmp_path / "g.xyz")]) == 0
    assert not home.exists()


def test_describe():
    assert T.describe(-147.5) == {"abs_phi_graus": 147.5, "desvio_do_plano_graus": 32.5, "quadrante": "anti"}
    assert T.describe(90.0)["quadrante"] == "syn" and T.describe(90.01)["quadrante"] == "anti"
    assert T.describe(12.0)["desvio_do_plano_graus"] == 12.0
    assert math.isclose(T._wrap(-180.0), 180.0) and math.isclose(T._wrap(540.0), 180.0)
