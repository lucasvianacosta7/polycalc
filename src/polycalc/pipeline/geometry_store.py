"""Geometrias de partida do estudo: proveniência, reutilização e conferência entre máquinas.

A semente fixa do ETKDG repete o embedding só na mesma plataforma. Em arm64 e x86_64, mesmo com RDKit, numpy e Python
idênticos, os binários compilados diferem e a mesma semente pode dar outro confôrmero. Por isso o PolyCalc guarda,
por estudo e por receita, a unidade embutida e o XYZ de partida de cada N, cada um com um registro de proveniência,
e reaproveita o que está guardado ao montar um pacote.

Arquivo: ``<home>/geometrias/<PRJ-…>/<chave>.json``. A chave é o SHA-256 (16 primeiros caracteres hexadecimais) da
receita: o SMILES com ``[*:1]``/``[*:2]`` da unidade e os parâmetros da pré-otimização que mudam a geometria.

Hash das coordenadas (``sha256``): uma linha por átomo, ``"<símbolo> <x> <y> <z>"``, com as coordenadas em Å
arredondadas a 4 casas (``%.4f``; ``-0.0000`` vira ``0.0000``), linhas unidas por ``\\n``, em UTF-8. Duas
geometrias com o mesmo hash são iguais até 0,0001 Å em cada coordenada.

Formato só JSON (nada de pickle ou eval), conferido campo a campo ao ler, inclusive o que vem de outra máquina.
"""

from __future__ import annotations

import hashlib
import json
import math
import platform as py_platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import __version__
from ..files import atomic_write_text

FORMAT = "polycalc-geometrias"
VERSION = 1
ROUND_DECIMALS = 4
RMSD_TOLERANCE_A = 0.01  # abaixo disso, hash diferente é ruído numérico; acima, é outra geometria
MAX_ATOMS = 20000
MAX_COORD_A = 1.0e4
MAX_BUNDLE_BYTES = 50 * 1024 * 1024
KEY_RE = re.compile(r"^[0-9a-f]{16}$")
ELEMENT_RE = re.compile(r"^[A-Z][a-z]?$")
RECIPE_FIELDS = ("template", "builder", "method", "fallback_uff", "dihedral", "dihedral_table", "same_unit_conformer",
                 "n_conformers", "max_iters", "seed")
# Só entram na chave quando existem: a chave das receitas de sempre não muda. ``rotated_from``: padrão da geometria
# que foi girada (só o diedro entre unidades) em vez de construir a conformação do zero.
OPTIONAL_RECIPE_FIELDS = ("rotated_from",)


class GeometryStoreError(ValueError):
    """Arquivo de geometrias inválido ou que não corresponde ao que se espera."""


# --------------------------------------------------------------------------- #
# Hash, ambiente e receita
# --------------------------------------------------------------------------- #

def _fmt(value: float) -> str:
    text = f"{float(value):.{ROUND_DECIMALS}f}"
    return "0." + "0" * ROUND_DECIMALS if text == "-0." + "0" * ROUND_DECIMALS else text


def coords_sha256(symbols: list[str], coords: list) -> str:
    lines = [f"{s} {_fmt(x)} {_fmt(y)} {_fmt(z)}" for s, (x, y, z) in zip(symbols, coords)]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def read_xyz(xyz: str) -> tuple[list[str], list[tuple[float, float, float]]]:
    from ..parsers.geometry import read_xyz_block

    try:
        symbols, coords = read_xyz_block(xyz)
    except (ValueError, IndexError) as exc:
        raise GeometryStoreError(f"XYZ ilegível: {exc}") from exc
    if not symbols:
        raise GeometryStoreError("XYZ sem átomos.")
    return symbols, coords


def xyz_sha256(xyz: str) -> str:
    return coords_sha256(*read_xyz(xyz))


def environment() -> dict:
    """Onde a geometria foi gerada: versões e plataforma (a arquitetura é o que costuma mudar o embedding)."""
    import numpy

    from ..chem import rdkit_version

    return {"polycalc": __version__, "rdkit": rdkit_version(), "numpy": numpy.__version__,
            "python": py_platform.python_version(), "system": py_platform.system(), "machine": py_platform.machine(),
            "platform": py_platform.platform(terse=True), "byteorder": sys.byteorder}


def recipe(template: str, ff_params: dict) -> dict:
    """O que define a geometria de partida de um polímero (o N entra por oligômero, não na receita)."""
    prm = ff_params or {}
    return {"template": template, "builder": prm.get("builder"), "method": prm.get("method"),
            "fallback_uff": bool(prm.get("fallback_uff")), "dihedral": prm.get("dihedral") or "none",
            "dihedral_table": prm.get("dihedral_table") or "", "same_unit_conformer": bool(prm.get("same_unit_conformer", True)),
            "n_conformers": int(prm.get("n_conformers") or 0), "max_iters": int(prm.get("max_iters") or 0),
            "seed": int(prm.get("seed") or 0)}


def recipe_key(rec: dict) -> str:
    fields = (*RECIPE_FIELDS, *(k for k in OPTIONAL_RECIPE_FIELDS if rec.get(k) is not None))
    canonical = json.dumps({k: rec.get(k) for k in fields}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def provenance(
    geo: Any,
    rec: dict,
    n_units: int,
    *,
    source: str | None = None,
    env: dict | None = None,
    unit_sha256: str | None = None,
    origin: dict | None = None,
    parent_sha256: str | None = None,
    parent_n_units: int | None = None,
    derived_meta: dict[str, Any] | None = None,
) -> dict:
    """Registro de uma geometria de partida (vai para ``00_ff/geom_provenance.json`` e para o arquivo do estudo)."""
    unit = getattr(geo, "unit", None)
    resolved_unit_sha = coords_sha256(unit["symbols"], unit["coords"]) if unit else unit_sha256
    src = source or getattr(geo, "source", "gerada")
    doc: dict[str, Any] = {
        "format": FORMAT, "version": VERSION, "key": recipe_key(rec), "n_units": int(n_units),
        "source": src, "origem": src,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": env or environment(),
        "builder": getattr(geo, "builder", None), "method": rec.get("method"), "method_used": getattr(geo, "method_used", None),
        "seed": rec.get("seed"), "n_conformers": rec.get("n_conformers"), "max_iters": rec.get("max_iters"),
        "unit_conformer_id": getattr(geo, "unit_conformer_id", None),
        "unit_conformer_requested": getattr(geo, "unit_conformer_requested", None),
        "unit_conformer_switched": bool(getattr(geo, "unit_conformer_switched", False)),
        "dihedral_mode": getattr(geo, "dihedral_mode", None) or rec.get("dihedral"),
        "coords_sha256": xyz_sha256(geo.xyz),
        "unit_sha256": resolved_unit_sha,
        "hash_rule": f"sha256 de '<símbolo> x y z' por átomo, coordenadas em Å com {ROUND_DECIMALS} casas",
    }
    if origin:
        doc["origin_created"] = origin.get("origin_created") or origin.get("created")
        doc["origin_environment"] = origin.get("origin_environment") or origin.get("environment")
    p_sha = parent_sha256 or (derived_meta.get("parent_sha256") if derived_meta else None)
    p_n = parent_n_units if parent_n_units is not None else (derived_meta.get("parent_n_units") if derived_meta else None)
    if p_sha is not None:
        doc["parent_sha256"] = p_sha
    if p_n is not None:
        doc["parent_n_units"] = int(p_n)
    if derived_meta:
        for extra in ("end", "cap", "dihedral_target"):
            if derived_meta.get(extra) is not None:
                doc[extra] = derived_meta[extra]
    return doc


# --------------------------------------------------------------------------- #
# Comparação
# --------------------------------------------------------------------------- #

def rmsd(xyz_a: str, xyz_b: str) -> float | None:
    """RMSD (Å) depois do melhor alinhamento (Kabsch), com os átomos na mesma ordem; None se não forem a mesma molécula."""
    import numpy as np

    sa, ca = read_xyz(xyz_a)
    sb, cb = read_xyz(xyz_b)
    if sa != sb:
        return None
    a, b = np.array(ca, float), np.array(cb, float)
    a -= a.mean(0)
    b -= b.mean(0)
    u, _, vt = np.linalg.svd(a.T @ b)
    d = np.sign(np.linalg.det(u @ vt))
    rot = u @ np.diag([1.0, 1.0, d]) @ vt
    return float(np.sqrt(((a @ rot - b) ** 2).sum(1).mean()))


def compare(saved: dict, xyz: str, env: dict | None = None) -> dict:
    """Geometria nova contra a salva: mesmo hash? RMSD? Onde cada uma nasceu."""
    now = env or environment()
    before = (saved.get("provenance") or {}).get("environment") or {}
    new_hash = xyz_sha256(xyz)
    same = new_hash == saved.get("sha256")
    value = 0.0 if same else rmsd(saved["xyz"], xyz)
    return {"same_hash": same, "rmsd_A": None if value is None else round(value, 4),
            "divergent": not same and (value is None or value > RMSD_TOLERANCE_A),
            "saved_sha256": saved.get("sha256"), "new_sha256": new_hash,
            "saved_platform": f"{before.get('system', '?')}/{before.get('machine', '?')}",
            "current_platform": f"{now.get('system', '?')}/{now.get('machine', '?')}"}


def divergence_message(label: str, cmp: dict) -> str:
    size = "átomos diferentes" if cmp["rmsd_A"] is None else f"RMSD {cmp['rmsd_A']:.3f} Å"
    return (f"{label}: a geometria de partida regerada difere da salva ({size}; salva em {cmp['saved_platform']}, "
            f"regerada em {cmp['current_platform']}). A semente fixa não garante a mesma geometria em outra plataforma; "
            "para partir da mesma, gere o pacote reutilizando as geometrias salvas.")


# --------------------------------------------------------------------------- #
# Validação (tudo o que é lido passa por aqui, inclusive o que vem de outra máquina)
# --------------------------------------------------------------------------- #

def _check_atoms(symbols: Any, coords: Any, what: str) -> None:
    if not isinstance(symbols, list) or not isinstance(coords, list) or not symbols or len(symbols) != len(coords):
        raise GeometryStoreError(f"{what}: símbolos e coordenadas ausentes ou de tamanhos diferentes.")
    if len(symbols) > MAX_ATOMS:
        raise GeometryStoreError(f"{what}: mais de {MAX_ATOMS} átomos.")
    for s in symbols:
        if not isinstance(s, str) or not ELEMENT_RE.fullmatch(s):
            raise GeometryStoreError(f"{what}: símbolo de elemento inválido: {str(s)[:10]!r}.")
    for row in coords:
        if not isinstance(row, list) or len(row) != 3:
            raise GeometryStoreError(f"{what}: cada coordenada precisa de x, y e z.")
        for v in row:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > MAX_COORD_A:
                raise GeometryStoreError(f"{what}: coordenada inválida.")


def _check_xyz(xyz: Any, what: str) -> None:
    if not isinstance(xyz, str) or len(xyz) > MAX_ATOMS * 80:
        raise GeometryStoreError(f"{what}: XYZ ausente ou grande demais.")
    lines = xyz.splitlines()
    if len(lines) < 3:
        raise GeometryStoreError(f"{what}: XYZ incompleto.")
    try:
        declared_n = int(lines[0].strip())
    except ValueError as exc:
        raise GeometryStoreError(f"{what}: contagem de átomos inválida no XYZ.") from exc
    symbols, coords = read_xyz(xyz)
    if len(symbols) != declared_n or any(line.strip() for line in lines[2 + declared_n:]):
        raise GeometryStoreError(f"{what}: número de átomos ou linhas extras incompatíveis no XYZ.")
    _check_atoms(symbols, [list(c) for c in coords], what)


def validate_entry(doc: Any) -> dict:
    """Confere uma entrada (uma receita). Devolve a própria entrada; recusa qualquer coisa fora do formato."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or doc.get("version") != VERSION:
        raise GeometryStoreError(f"Não é um registro de geometrias do PolyCalc (format={FORMAT}, version={VERSION}).")
    rec = doc.get("recipe")
    if not isinstance(rec, dict) or not isinstance(rec.get("template"), str) or not rec["template"]:
        raise GeometryStoreError("Registro sem receita (SMILES da unidade e parâmetros).")
    key = doc.get("key")
    if not isinstance(key, str) or not KEY_RE.fullmatch(key) or key != recipe_key(rec):
        raise GeometryStoreError("A chave do registro não confere com a receita.")
    unit = doc.get("unit")
    if unit is not None:
        if not isinstance(unit, dict):
            raise GeometryStoreError("Unidade salva inválida.")
        _check_atoms(unit.get("symbols"), unit.get("coords"), "unidade")
        if unit.get("sha256") != coords_sha256(unit["symbols"], unit["coords"]):
            raise GeometryStoreError("O hash da unidade salva não confere com as coordenadas.")
        cid = unit.get("conformer_id")
        if cid is not None and (isinstance(cid, bool) or not isinstance(cid, int)):
            raise GeometryStoreError("Índice do confôrmero da unidade inválido.")
    oligomers = doc.get("oligomers")
    if not isinstance(oligomers, dict):
        raise GeometryStoreError("Registro sem a lista de oligômeros.")
    for n, item in oligomers.items():
        if not isinstance(n, str) or not n.isdigit() or not 1 <= int(n) <= 50 or not isinstance(item, dict):
            raise GeometryStoreError(f"Oligômero inválido no registro: N={str(n)[:6]!r}.")
        _check_xyz(item.get("xyz"), f"N={n}")
        if item.get("sha256") != xyz_sha256(item["xyz"]):
            raise GeometryStoreError(f"N={n}: o hash não confere com as coordenadas.")
        if not isinstance(item.get("provenance"), dict) or not isinstance(item.get("report", {}), dict):
            raise GeometryStoreError(f"N={n}: registro de proveniência ausente.")
    prev = doc.get("previous_oligomers")
    if prev is not None:
        if not isinstance(prev, dict):
            raise GeometryStoreError("Histórico de geometrias anteriores inválido.")
        for n, history in prev.items():
            if not isinstance(n, str) or not n.isdigit() or not 1 <= int(n) <= 50 or not isinstance(history, list):
                raise GeometryStoreError(f"Histórico inválido para N={str(n)[:6]!r}.")
            for idx, item in enumerate(history):
                if not isinstance(item, dict):
                    raise GeometryStoreError(f"Versão anterior inválida em N={n}[{idx}].")
                _check_xyz(item.get("xyz"), f"N={n} anterior[{idx}]")
                if item.get("sha256") != xyz_sha256(item["xyz"]):
                    raise GeometryStoreError(f"N={n} anterior[{idx}]: o hash não confere com as coordenadas.")
                if not isinstance(item.get("provenance"), dict) or not isinstance(item.get("report", {}), dict):
                    raise GeometryStoreError(f"N={n} anterior[{idx}]: registro de proveniência ausente.")
    return doc


# --------------------------------------------------------------------------- #
# Arquivo do estudo
# --------------------------------------------------------------------------- #

def study_dir(home: Path, project_uid: str) -> Path:
    if not re.fullmatch(r"PRJ-[A-Za-z0-9]{4,40}", project_uid or ""):
        raise GeometryStoreError("Código de estudo inválido.")
    return Path(home) / "geometrias" / project_uid


def new_entry(rec: dict) -> dict:
    return {"format": FORMAT, "version": VERSION, "key": recipe_key(rec), "recipe": rec, "unit": None, "oligomers": {}}


def load_entry(home: Path, project_uid: str, key: str) -> dict | None:
    if not KEY_RE.fullmatch(key or ""):
        raise GeometryStoreError("Chave de receita inválida.")
    path = study_dir(home, project_uid) / f"{key}.json"
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GeometryStoreError(f"Registro de geometrias ilegível ({path.name}): {exc}") from exc
    return validate_entry(doc)


def save_entry(home: Path, project_uid: str, entry: dict) -> Path:
    validate_entry(entry)
    folder = study_dir(home, project_uid)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{entry['key']}.json"
    atomic_write_text(path, json.dumps(entry, ensure_ascii=False, indent=1))
    return path


def set_unit(entry: dict, unit: dict) -> None:
    entry["unit"] = {"symbols": list(unit["symbols"]), "coords": [list(map(float, c)) for c in unit["coords"]],
                     "conformer_id": unit.get("conformer_id"), "sha256": coords_sha256(unit["symbols"], unit["coords"])}


def set_oligomer(entry: dict, n_units: int, geo: Any, prov: dict) -> None:
    entry["oligomers"][str(int(n_units))] = {"xyz": geo.xyz, "sha256": prov["coords_sha256"], "provenance": prov,
                                             "report": geo.report()}


def set_oligomer_preserve(entry: dict, n_units: int, geo: Any, prov: dict) -> dict | None:
    """Atualiza o oligômero preservando explicitamente a geometria anterior em ``previous_oligomers`` (nunca sobrescreve)."""
    key = str(int(n_units))
    previous = entry["oligomers"].get(key)
    new_prov = dict(prov)
    if previous is not None:
        entry.setdefault("previous_oligomers", {}).setdefault(key, []).append(previous)
        new_prov["previous_sha256"] = previous["sha256"]
    entry["oligomers"][key] = {
        "xyz": geo.xyz,
        "sha256": new_prov["coords_sha256"],
        "provenance": new_prov,
        "report": geo.report(),
    }
    return previous


def write_derived_output(out_dir: Path, stem: str, geo: Any, prov: dict) -> dict[str, Any]:
    """Grava ``geom.xyz`` e ``geom_provenance.json`` em um subdiretório versionado ``<stem>_v<k>``, sem sobrescrever."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", stem or ""):
        raise GeometryStoreError(f"Nome de saída inválido: {stem!r}.")
    base = Path(out_dir).expanduser()
    if base.is_symlink() or (base.exists() and not base.is_dir()):
        raise GeometryStoreError(f"A pasta de saída precisa ser um diretório comum: {base}")
    base.mkdir(parents=True, exist_ok=True)
    base = base.resolve()

    version = 1
    while True:
        target = base / f"{stem}_v{version}"
        if not target.exists() and not target.is_symlink():
            break
        version += 1
        if version > 9999:
            raise GeometryStoreError(f"Limite de versões atingido em {base} para '{stem}'.")
    target.mkdir(parents=False, exist_ok=False)
    xyz_path = target / "geom.xyz"
    prov_path = target / "geom_provenance.json"
    atomic_write_text(xyz_path, geo.xyz)
    atomic_write_text(prov_path, json.dumps(prov, ensure_ascii=False, indent=2))
    return {
        "dir": str(target),
        "xyz": str(xyz_path),
        "provenance": str(prov_path),
        "version": version,
    }


def list_entries(home: Path, project_uid: str) -> list[dict]:
    folder = study_dir(home, project_uid)
    if not folder.is_dir():
        return []
    return [e for e in (load_entry(home, project_uid, p.stem) for p in sorted(folder.glob("*.json")) if KEY_RE.fullmatch(p.stem))
            if e is not None]


def export_bundle(home: Path, project_uid: str) -> dict:
    return {"format": FORMAT + "-pacote", "version": VERSION, "estudo_origem": project_uid,
            "exported": datetime.now(timezone.utc).isoformat(timespec="seconds"), "environment": environment(),
            "entries": list_entries(home, project_uid)}


def read_bundle(path: Path) -> dict:
    """Lê um arquivo exportado (só JSON, tamanho limitado) e confere todas as entradas antes de devolver."""
    if path.is_symlink():
        raise GeometryStoreError(f"Arquivo de geometrias não pode ser link simbólico: {path}")
    if not path.is_file():
        raise GeometryStoreError(f"Arquivo não encontrado ou não é um arquivo: {path}")
    if path.stat().st_size > MAX_BUNDLE_BYTES:
        raise GeometryStoreError(f"Arquivo maior que {MAX_BUNDLE_BYTES // (1024 * 1024)} MB.")
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GeometryStoreError(f"Arquivo de geometrias ilegível: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("format") != FORMAT + "-pacote" or doc.get("version") != VERSION:
        raise GeometryStoreError("Não é um arquivo de geometrias exportado pelo PolyCalc.")
    entries = doc.get("entries")
    if not isinstance(entries, list):
        raise GeometryStoreError("Arquivo sem a lista de geometrias.")
    seen_keys: set[str] = set()
    for entry in entries:
        validate_entry(entry)
        key = entry["key"]
        if key in seen_keys:
            raise GeometryStoreError(f"Chave duplicada no arquivo de geometrias: {key}.")
        seen_keys.add(key)
    return doc


def import_bundle(home: Path, project_uid: str, doc: dict, *, replace: bool = False) -> dict:
    """Grava as entradas no estudo. Sem ``replace``, uma geometria salva diferente da importada faz recusar tudo."""
    seen_keys: set[str] = set()
    for entry in doc["entries"]:
        key = entry["key"]
        if key in seen_keys:
            raise GeometryStoreError(f"Chave duplicada no arquivo de geometrias: {key}.")
        seen_keys.add(key)
    plan: list[dict] = []
    conflicts: list[str] = []
    same = 0
    for entry in doc["entries"]:
        current = load_entry(home, project_uid, entry["key"])
        if current is None:
            plan.append(entry)
            continue
        merged = dict(current)
        merged["oligomers"] = dict(current["oligomers"])
        changed = False
        for n, item in entry["oligomers"].items():
            mine = current["oligomers"].get(n)
            if mine is not None and mine["sha256"] == item["sha256"]:
                same += 1
                continue
            if mine is not None and not replace:
                conflicts.append(f"{entry['key']} N={n}")
                continue
            merged["oligomers"][n] = item
            changed = True
        unit = entry.get("unit")
        if unit is not None and (current.get("unit") is None or replace):
            changed = changed or (current.get("unit") or {}).get("sha256") != unit["sha256"]
            merged["unit"] = unit
        elif unit is not None and current["unit"]["sha256"] != unit["sha256"]:
            conflicts.append(f"{entry['key']} unidade")
        if changed:
            plan.append(merged)
    if conflicts:
        raise GeometryStoreError("O estudo já tem geometrias diferentes destas (use --substituir para trocar): "
                                 + ", ".join(conflicts))
    for entry in plan:
        save_entry(home, project_uid, entry)
    return {"receitas": len(plan), "oligomeros": sum(len(e["oligomers"]) for e in plan), "iguais": same}


def check_package(home: Path, project_uid: str, root: Path) -> list[dict]:
    """Cada ``00_ff/geom.xyz`` do pacote contra o arquivo do estudo (pela chave registrada no manifest.json)."""
    root = Path(root).resolve()
    manifest_path = root / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file() or manifest_path.stat().st_size > MAX_BUNDLE_BYTES:
        raise GeometryStoreError("manifest.json ausente, link ou grande demais.")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GeometryStoreError(f"manifest.json ilegível: {exc}") from exc
    geometries = manifest.get("geometries") if isinstance(manifest, dict) else None
    if not isinstance(geometries, dict) or not geometries:
        raise GeometryStoreError("Este pacote não registra as geometrias de partida (gerado antes desta versão?).")
    out = []
    for mol_dir, info in sorted(geometries.items()):
        if not isinstance(info, dict) or not isinstance(info.get("key"), str) or not isinstance(info.get("n_units"), int):
            raise GeometryStoreError(f"Registro de geometria inválido no manifest.json: {str(mol_dir)[:60]}")
        row: dict[str, Any] = {"oligomero": mol_dir, "n_units": info["n_units"], "chave": info["key"]}
        mol_path = (root / str(mol_dir)).resolve()
        geom = root / str(mol_dir) / "00_ff" / "geom.xyz"
        try:
            geom_resolved = geom.resolve()
        except OSError:
            row.update(situacao="sem_geometria")
            out.append(row)
            continue
        if (mol_path.parent != root or geom.is_symlink() or not geom.is_file()
                or not geom_resolved.is_relative_to(root) or geom.stat().st_size > MAX_ATOMS * 80):
            row.update(situacao="sem_geometria")
            out.append(row)
            continue
        xyz = geom.read_text(encoding="utf-8", errors="replace")
        entry = load_entry(home, project_uid, info["key"])
        saved = (entry or {}).get("oligomers", {}).get(str(info["n_units"]))
        if saved is None:
            row.update(situacao="sem_registro", sha256=xyz_sha256(xyz))
        else:
            cmp = compare(saved, xyz)
            row.update(situacao="igual" if cmp["same_hash"] else ("divergente" if cmp["divergent"] else "quase_igual"),
                       **{k: cmp[k] for k in ("rmsd_A", "saved_sha256", "new_sha256", "saved_platform")})
        out.append(row)
    return out
