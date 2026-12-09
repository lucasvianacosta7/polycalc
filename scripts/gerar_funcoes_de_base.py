"""Gera ``src/polycalc/pipeline/catalogs/funcoes_de_base.json``: funções de base contraídas por elemento (H–Kr).

Fonte: Basis Set Exchange (https://www.basissetexchange.org, API pública ``/api/basis/<nome>/format/json``), contadas
em harmônicas esféricas (2l+1 por camada), que é o que o ORCA usa. Duas famílias do catálogo não estão no BSE e são
derivadas, como o ORCA as define:

- ``def2-TZVP(-f)``: def2-TZVP sem as funções f dos elementos de grupo principal (os metais de transição as mantêm);
- ``ma-def2-*``: a def2 correspondente mais uma função s e uma p difusas em todo átomo exceto o H (+4 funções).

Uso (precisa de rede; não roda nos testes)::

    python scripts/gerar_funcoes_de_base.py            # baixa e grava o catálogo
    python scripts/gerar_funcoes_de_base.py --cache c.json   # reaproveita/grava as camadas baixadas
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORCA_CATALOG = ROOT / "src/polycalc/pipeline/catalogs/orca-6.1.json"
OUT = ROOT / "src/polycalc/pipeline/catalogs/funcoes_de_base.json"
API = "https://www.basissetexchange.org/api/basis/"
SYMBOLS = ("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br "
           "Kr").split()
TRANSITION = set(range(21, 31))
# Nome do ORCA → nome no BSE (Pople com a notação de asteriscos)
ALIAS = {"6-31G(d)": "6-31G*", "6-31G(d,p)": "6-31G**", "6-31+G(d)": "6-31+G*", "6-31+G(d,p)": "6-31+G**",
         "6-31++G(d,p)": "6-31++G**", "6-311G(d)": "6-311G*", "6-311G(d,p)": "6-311G**",
         "6-311+G(d,p)": "6-311+G**", "6-311++G(d,p)": "6-311++G**"}


def _get(name: str, elements: str):
    url = API + urllib.parse.quote(name.lower(), safe="") + f"/format/json/?elements={elements}"
    for _ in range(5):
        try:
            with urllib.request.urlopen(url, timeout=120) as resp:  # noqa: S310 - URL fixa do BSE
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
        except (OSError, ValueError):
            pass
        time.sleep(3)
    raise RuntimeError(f"BSE não respondeu para {name} ({elements})")


def _shells(doc: dict) -> dict[str, list[int]]:
    """Z → um l por função contraída (camada sp conta como uma s e uma p)."""
    out: dict[str, list[int]] = {}
    for z, element in doc["elements"].items():
        ls: list[int] = []
        for shell in element.get("electron_shells", []):
            am = shell["angular_momentum"]
            ls += am * len(shell["coefficients"]) if len(am) == 1 else am
        if ls:
            out[z] = ls
    return out


def download(name: str) -> dict[str, list[int]]:
    doc = _get(name, f"1-{len(SYMBOLS)}")
    if doc is not None:
        return _shells(doc)
    out: dict[str, list[int]] = {}  # a base não cobre a faixa inteira: elemento por elemento
    for z in range(1, len(SYMBOLS) + 1):
        one = _get(name, str(z))
        if one is not None:
            out.update(_shells(one))
    return out


def count(shells: dict[str, list[int]], *, drop_f_main_group: bool = False, extra_heavy: int = 0) -> dict[str, int]:
    out = {}
    for z, ls in sorted(shells.items(), key=lambda kv: int(kv[0])):
        zi = int(z)
        kept = [lv for lv in ls if not (drop_f_main_group and lv == 3 and zi not in TRANSITION)]
        out[SYMBOLS[zi - 1]] = sum(2 * lv + 1 for lv in kept) + (extra_heavy if zi > 1 else 0)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, help="JSON com as camadas já baixadas (lido e atualizado)")
    args = ap.parse_args(argv)
    cache: dict[str, dict[str, list[int]]] = {}
    if args.cache and args.cache.exists():
        cache = {k: v["z"] if "z" in v else v for k, v in json.loads(args.cache.read_text()).items()}
    names = [b for group in json.loads(ORCA_CATALOG.read_text())["basis_sets"].values() for b in group]
    bases: dict[str, dict[str, int]] = {}
    for name in names:
        if name == "def2-TZVP(-f)" or name.startswith("ma-def2-"):
            continue
        bse = ALIAS.get(name, name)
        if bse not in cache:
            cache[bse] = download(bse)
            if args.cache:
                args.cache.write_text(json.dumps(cache))
        if cache[bse]:
            bases[name] = count(cache[bse])
    bases["def2-TZVP(-f)"] = count(cache["def2-TZVP"], drop_f_main_group=True)
    for name in names:
        if name.startswith("ma-def2-"):
            bases[name] = count(cache[name.removeprefix("ma-")], extra_heavy=4)
    missing = [n for n in names if n not in bases]
    doc = {"fonte": "Basis Set Exchange (basissetexchange.org); harmônicas esféricas, como no ORCA. "
                    "def2-TZVP(-f) e ma-def2-* derivadas (ver scripts/gerar_funcoes_de_base.py).",
           "bases": {n: bases[n] for n in names if n in bases}}
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(doc['bases'])} bases gravadas em {OUT.relative_to(ROOT)}; sem dados: {missing or 'nenhuma'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
