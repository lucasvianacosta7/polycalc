#!/usr/bin/env python3
"""Comparação do job 0 do portão de reprodutibilidade (pedido 0830, item 1).

Este arquivo é copiado como está para ``job0/comparar.py`` no pacote e roda no computador de cálculo com o ``python3``
do sistema: só biblioteca padrão, sem importar o PolyCalc, e compatível com Python 3.6 (clusters antigos).

    python3 comparar.py ref.out esperado.json portao.json

Lê a saída do ORCA do cálculo de referência, compara com o resultado conhecido (``esperado.json``) e grava o veredito
em ``portao.json`` e ``portao.txt``. Sai com 0 se passou e 1 se não passou (o lote, que depende deste job com
``afterok``, só começa com 0); 2 para uso errado.

O que é comparado, cada item com a sua tolerância (``tolerancias`` no ``esperado.json``):

- energia: |E − E_ref| da última ``FINAL SINGLE POINT ENERGY`` (Eh);
- geometria: RMSD (Å) da última ``CARTESIAN COORDINATES (ANGSTROEM)`` contra a de referência, depois do melhor
  alinhamento (método do quatérnio de Horn, equivalente ao de Kabsch), com os mesmos elementos na mesma ordem;
- frequências: maior |ν − ν_ref| (cm⁻¹) entre as frequências não nulas da última ``VIBRATIONAL FREQUENCIES``, na
  ordem crescente, com a mesma quantidade de modos.

Item ausente do ``esperado.json`` não é conferido e vai para "não cobre" no relatório.
"""

import json
import math
import os
import re
import sys
from typing import Any, Dict, List, Optional

FORMAT = 1
DEFAULT_TOLERANCES = {"energia_Eh": 1e-5, "rmsd_A": 0.01, "frequencia_cm1": 2.0}
MAX_OUTPUT_BYTES = 200 * 1024 * 1024  # saída do ORCA maior que isso não é de um cálculo de referência pequeno
ZERO_FREQ = 0.005  # cm⁻¹: o ORCA escreve 0.00 nos modos de translação e rotação

_VERSION = re.compile(r"Program Version\s+([\d.]+)")
_ENERGY = re.compile(r"FINAL SINGLE POINT ENERGY\s+(-?\d+\.\d+)")
_FREQ = re.compile(r"^\s*(\d+):\s+(-?\d+\.\d+)\s+cm\*\*-1")

Atoms = List[Any]  # [elemento, x, y, z] em Å


def parse_orca(text: str) -> Dict[str, Any]:
    """Versão, término normal, energia final, última geometria (Å) e frequências não nulas de uma saída do ORCA."""
    lines = text.splitlines()
    atoms = []  # type: Atoms
    for i, line in enumerate(lines):
        if line.strip() == "CARTESIAN COORDINATES (ANGSTROEM)":
            block = []  # type: Atoms
            for row in lines[i + 2:]:
                parts = row.split()
                if len(parts) != 4:
                    break
                try:
                    block.append((parts[0].rstrip("0123456789"), float(parts[1]), float(parts[2]), float(parts[3])))
                except ValueError:
                    break
            if block:
                atoms = block
    freqs = []  # type: List[float]
    starts = [i for i, line in enumerate(lines) if "VIBRATIONAL FREQUENCIES" in line]
    if starts:
        for line in lines[starts[-1]:]:
            m = _FREQ.match(line)
            if m:
                value = float(m.group(2))
                if abs(value) >= ZERO_FREQ:
                    freqs.append(value)
            elif "NORMAL MODES" in line:
                break
    version = _VERSION.search(text)
    energies = _ENERGY.findall(text)
    return {
        "versao": version.group(1) if version else None,
        "terminou_normalmente": "ORCA TERMINATED NORMALLY" in text.upper(),
        "energia_Eh": float(energies[-1]) if energies else None,
        "geometria": [list(a) for a in atoms] or None,
        "frequencias_cm1": sorted(freqs) or None,
    }


def _jacobi_max_eigenvalue(m: List[List[float]]) -> float:
    """Maior autovalor de uma matriz simétrica pequena (rotações de Jacobi)."""
    a = [row[:] for row in m]
    n = len(a)
    for _sweep in range(100):
        off = sum(a[i][j] ** 2 for i in range(n) for j in range(n) if i != j)
        if off < 1e-22:
            break
        for p in range(n - 1):
            for q in range(p + 1, n):
                if abs(a[p][q]) < 1e-30:
                    continue
                theta = (a[q][q] - a[p][p]) / (2.0 * a[p][q])
                t = (1.0 if theta >= 0 else -1.0) / (abs(theta) + math.sqrt(theta * theta + 1.0))
                c = 1.0 / math.sqrt(t * t + 1.0)
                s = t * c
                for k in range(n):
                    akp, akq = a[k][p], a[k][q]
                    a[k][p], a[k][q] = c * akp - s * akq, s * akp + c * akq
                for k in range(n):
                    apk, aqk = a[p][k], a[q][k]
                    a[p][k], a[q][k] = c * apk - s * aqk, s * apk + c * aqk
    return max(a[i][i] for i in range(n))


def rmsd(a: Atoms, b: Atoms) -> Optional[float]:
    """RMSD (Å) depois do melhor alinhamento rígido; None se os elementos ou a ordem dos átomos diferirem."""
    if not a or len(a) != len(b) or [x[0] for x in a] != [x[0] for x in b]:
        return None
    n = len(a)
    ca = [sum(p[k] for p in a) / n for k in (1, 2, 3)]
    cb = [sum(p[k] for p in b) / n for k in (1, 2, 3)]
    pa = [[p[k + 1] - ca[k] for k in range(3)] for p in a]
    pb = [[p[k + 1] - cb[k] for k in range(3)] for p in b]
    s = [[sum(u[i] * v[j] for u, v in zip(pa, pb)) for j in range(3)] for i in range(3)]
    (sxx, sxy, sxz), (syx, syy, syz), (szx, szy, szz) = s
    horn = [
        [sxx + syy + szz, syz - szy, szx - sxz, sxy - syx],
        [syz - szy, sxx - syy - szz, sxy + syx, szx + sxz],
        [szx - sxz, sxy + syx, -sxx + syy - szz, syz + szy],
        [sxy - syx, szx + sxz, syz + szy, -sxx - syy + szz],
    ]
    lam = _jacobi_max_eigenvalue(horn)
    ga = sum(x * x for p in pa for x in p)
    gb = sum(x * x for p in pb for x in p)
    return math.sqrt(max(0.0, (ga + gb - 2.0 * lam) / n))


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _num(value: Any) -> Optional[float]:
    return float(value) if _finite(value) else None


def tolerances(expected: Dict[str, Any]) -> Dict[str, float]:
    given = expected.get("tolerancias") or {}
    out = dict(DEFAULT_TOLERANCES)
    if isinstance(given, dict):
        for key in out:
            value = _num(given.get(key))
            if value is not None and value > 0:
                out[key] = value
    return out


def compare(observed: Dict[str, Any], expected: Dict[str, Any]) -> Dict[str, Any]:
    """Veredito: cada checagem com valor, tolerância e resultado; ``passou`` só com todas as conferidas dentro."""
    tol = tolerances(expected)
    checks = []  # type: List[Dict[str, Any]]
    reasons = []  # type: List[str]
    if not observed.get("terminou_normalmente"):
        reasons.append("o ORCA não terminou normalmente no cálculo de referência")

    def add(name: str, value: Optional[float], limit: float, unit: str, missing: str) -> None:
        if value is None:
            checks.append({"nome": name, "valor": None, "tolerancia": limit, "unidade": unit, "passou": False})
            reasons.append(missing)
            return
        ok = value <= limit
        checks.append({"nome": name, "valor": value, "tolerancia": limit, "unidade": unit, "passou": ok})
        if not ok:
            reasons.append("{}: diferença {:.3g} {} acima da tolerância {:.3g} {}".format(name, value, unit, limit, unit))

    e_ref, e_obs = _num(expected.get("energia_Eh")), _num(observed.get("energia_Eh"))
    add("energia", abs(e_obs - e_ref) if e_obs is not None and e_ref is not None else None,
        tol["energia_Eh"], "Eh", "energia: a saída não traz FINAL SINGLE POINT ENERGY")
    if expected.get("geometria"):
        geo_obs = observed.get("geometria") or []
        value = rmsd([tuple(r) for r in geo_obs],
                     [tuple(r) for r in expected["geometria"]])
        add("geometria (RMSD)", value, tol["rmsd_A"], "Å",
            "geometria: sem geometria na saída ou átomos diferentes dos da referência" if geo_obs
            else "geometria: a saída não traz CARTESIAN COORDINATES (ANGSTROEM)")
    if expected.get("frequencias_cm1"):
        ref = sorted(float(v) for v in expected["frequencias_cm1"])
        obs = [float(v) for v in observed.get("frequencias_cm1") or []]
        value = max(abs(x - y) for x, y in zip(obs, ref)) if obs and len(obs) == len(ref) else None
        add("frequências (maior diferença)", value, tol["frequencia_cm1"], "cm⁻¹",
            "frequências: {} modos na saída, {} na referência".format(len(obs), len(ref)))
    return {
        "formato": FORMAT,
        "passou": not reasons,
        "versao_programa": observed.get("versao"),
        "versao_referencia": expected.get("versao_referencia"),
        "terminou_normalmente": bool(observed.get("terminou_normalmente")),
        "checagens": checks,
        "motivos": reasons,
        "cobre": expected.get("cobre") or [],
        "nao_cobre": expected.get("nao_cobre") or [],
    }


def report_text(verdict: Dict[str, Any]) -> str:
    lines = ["Portão de reprodutibilidade (job 0): " + ("PASSOU" if verdict.get("passou") else "NÃO PASSOU")]
    if verdict.get("versao_programa"):
        lines.append("ORCA desta máquina: {} (referência: {})".format(
            verdict["versao_programa"], verdict.get("versao_referencia") or "não informada"))
    for c in verdict.get("checagens") or []:
        value = "sem valor" if c["valor"] is None else "{:.3g} {}".format(c["valor"], c["unidade"])
        lines.append("- {}: {} (tolerância {:.3g} {}) {}".format(
            c["nome"], value, c["tolerancia"], c["unidade"], "ok" if c["passou"] else "FORA"))
    for reason in verdict.get("motivos") or []:
        lines.append("Motivo: " + str(reason))
    if verdict.get("cobre"):
        lines.append("Cobre: " + "; ".join(verdict["cobre"]))
    if verdict.get("nao_cobre"):
        lines.append("Não cobre: " + "; ".join(verdict["nao_cobre"]))
    return "\n".join(lines) + "\n"


def main(argv: List[str]) -> int:
    if len(argv) != 3:
        sys.stderr.write("uso: python3 comparar.py ref.out esperado.json portao.json\n")
        return 2
    out_path, expected_path, verdict_path = argv
    with open(expected_path, encoding="utf-8") as fh:
        expected = json.load(fh)
    try:
        with open(out_path, "rb") as fh:
            raw = fh.read(MAX_OUTPUT_BYTES + 1)
        text = raw[:MAX_OUTPUT_BYTES].decode("utf-8", "replace")
    except OSError:
        text = ""
    verdict = compare(parse_orca(text), expected)
    if not text:
        verdict["motivos"] = ["a saída do cálculo de referência não existe (o ORCA rodou?)"] + list(
            verdict["motivos"])
        verdict["passou"] = False
    txt = verdict_path[:-5] + ".txt" if verdict_path.endswith(".json") else verdict_path + ".txt"
    _write_atomic(txt, report_text(verdict))
    _write_atomic(verdict_path, json.dumps(verdict, ensure_ascii=False, indent=2))
    return 0 if verdict["passou"] else 1


def _write_atomic(path: str, text: str) -> None:
    """Grava num ``.tmp`` ao lado e troca de uma vez: quem lê (o nó de entrada, por um sistema de arquivos de rede)
    vê o arquivo antigo ou o novo inteiro, nunca a metade."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
