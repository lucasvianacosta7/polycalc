"""Andamento do Davidson do TD-DFT do ORCA 6 e estimativa do que falta (pedido 2012, item 2).

Lê uma saída do ORCA, terminada ou ainda sendo escrita, e acha os blocos ``DAVIDSON-DIAGONALIZATION`` (TDA) e
``RPA-DIAGONALIZATION`` (RPA). Com ``triplets true`` o TDA roda dois blocos seguidos (singletos e tripletos). Em cada
iteração o ORCA imprime ``Time for iteration : TOTAL=…`` (segundos; não se sabe se é tempo de parede ou de CPU, daí
"tempo informado pelo ORCA"), ``Size of expansion space``, ``Maximum Energy change`` e, quase sempre,
``Maximum residual norm``. Não há carimbo de hora nem acumulado: o tempo até aqui é a soma dos ``TOTAL``.

O custo não sai só da iteração 0, que processa mais vetores (3 × raízes) que as outras. Conta-se o número de vetores
processados em cada iteração:

- iteração 0: o ``Size`` inteiro;
- logo depois de ``Rebuilding the expansion space`` (o espaço chegou ao máximo e volta a 2 × raízes), ou quando o
  ``Size`` cai sem esse aviso: o ``Size`` inteiro;
- nas outras: o aumento do ``Size`` (sem aumento, a iteração não entra no custo).

O custo por vetor (``TOTAL`` ÷ vetores) vem das iterações ≥ 1 (o teto); a iteração 0 entra só no piso.
Quantas iterações faltam: a queda do log do resíduo e da maior variação de energia nas últimas iterações (a faixa
cobre os dois critérios), extrapolada até a tolerância do cabeçalho e limitada pelo ``Maximum number of iterations``. As
iterações futuras crescem ``raízes`` vetores cada e, se o espaço for passar do máximo, a reconstrução entra no custo.
O resultado é sempre uma faixa (mínimo–máximo), uma estimativa grosseira.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

_ITER = re.compile(r"^[ \t]*\*{4}Iteration[ \t]+(\d{1,6})\*{4}[ \t]*$")
_TIME = re.compile(r"^[ \t]*Time for iteration[ \t]*:[ \t]*TOTAL=[ \t]*(\d{1,9}(?:\.\d{1,6})?)(?:[ \t]|$)")
_SIZE = re.compile(r"^[ \t]*Size of expansion space[ \t]*:[ \t]*(\d{1,9})[ \t]*$")
_ECHANGE = re.compile(r"^[ \t]*Maximum Energy change[ \t]*:[ \t]*(\d{1,4}\.\d{1,16}(?:[eE][-+]?\d{1,3})?)")
_RESID = re.compile(r"^[ \t]*Maximum residual norm[ \t]*:[ \t]*(\d{1,4}\.\d{1,16}(?:[eE][-+]?\d{1,3})?)")
_HEADER = re.compile(r"^(Number of roots to be determined|Maximum size of the expansion space|"
                     r"Maximum number of iterations|Convergence tolerance for the residual|"
                     r"Convergence tolerance for the energies)[ \t]*\.\.\.[ \t]*(\S{1,32})[ \t]*$")
_TDA = re.compile(r"^Tamm-Dancoff approximation[ \t]*\.\.\.[ \t]*(\S{1,32})")
_TRIPLETS = re.compile(r"^Generation of triplets[ \t]*\.\.\.[ \t]*(\S{1,32})")
_CONVERGED = re.compile(r"\*\*\* CONVERGENCE OF (RESIDUAL NORM|ENERGIES) REACHED \*\*\*")
_TOTAL_BLOCK = re.compile(r"^Total time for solving the (?:CIS|RPA) problem:[ \t]*(\d{1,12}(?:\.\d{1,6})?)[ \t]*sec")
_STORING = re.compile(r"^Storing the converged CI vectors[ \t]*\.\.\.[ \t]*\S*\.cis3[ \t]*$")
_HEADER_KEYS = {"Number of roots to be determined": "nroots", "Maximum size of the expansion space": "maxdim",
                "Maximum number of iterations": "maxiter", "Convergence tolerance for the residual": "tol_residual",
                "Convergence tolerance for the energies": "tol_energy"}
RESIDUAL_WINDOW = 4   # últimas iterações usadas na queda do resíduo
# Acima disso a extrapolação não tem base (resíduo quase parado, tolerância absurda): vira "sem estimativa" e nenhum
# laço passa daqui, nem com um Maximum number of iterations enorme no arquivo.
MAX_STEPS = 10_000
MAX_HEADER_COUNT = 1_000_000   # raízes, tamanho do espaço e limite de iterações acima disso são ignorados


@dataclass
class Iteration:
    k: int
    total_s: float | None = None
    size: int | None = None
    energy_change: float | None = None
    residual: float | None = None
    rebuilt_after: bool = False   # "Rebuilding the expansion space" depois desta iteração
    vectors: int | None = None

    @property
    def complete(self) -> bool:
        return self.total_s is not None and self.size is not None


@dataclass
class Block:
    kind: str   # "TDA" ou "RPA"
    header: dict = field(default_factory=dict)
    iterations: list[Iteration] = field(default_factory=list)
    converged_by: str | None = None   # "resíduo" ou "energias"
    done: bool = False   # *** DAVIDSON DONE ***
    failed: bool = False   # "did not converge"
    total_block_s: float | None = None
    triplets: bool = False   # bloco dos tripletos (2º com triplets true, ou vetores gravados em .cis3)


def _number(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse(lines: Iterable[str]) -> dict:
    """Blocos do Davidson de uma saída do ORCA (pode estar pela metade). Devolve ``blocos``, ``tda``, ``tripletos``
    (``triplets true`` no cabeçalho), ``erro_terminacao`` e ``terminou_normal``."""
    blocks: list[Block] = []
    tda: bool | None = None
    triplets = False
    error = normal = False
    cur: Block | None = None
    it: Iteration | None = None
    for raw in lines:
        line = raw.rstrip("\r\n")
        stripped = line.strip()
        if stripped in ("DAVIDSON-DIAGONALIZATION", "RPA-DIAGONALIZATION"):
            kind = "RPA" if stripped.startswith("RPA") or tda is False else "TDA"
            cur, it = Block(kind=kind, triplets=triplets and bool(blocks) and blocks[-1].done), None
            blocks.append(cur)
            continue
        if (m := _TDA.match(stripped)):
            tda = m.group(1).lower() != "deactivated"
            continue
        if (m := _TRIPLETS.match(stripped)):
            triplets = m.group(1).lower() not in ("off", "false", "no")
            continue
        if "error termination" in line:
            error = True
        elif "****ORCA TERMINATED NORMALLY****" in line:
            normal = True
        if cur is None:
            continue
        if (m := _HEADER.match(stripped)) and not cur.iterations:
            value = _number(m.group(2))
            if value is not None:
                key = _HEADER_KEYS[m.group(1)]
                if key in ("nroots", "maxdim", "maxiter"):   # fora de 1 a 10^6 não é um valor do ORCA: ignora
                    if 1 <= value <= MAX_HEADER_COUNT:
                        cur.header[key] = int(value)
                else:
                    cur.header[key] = value
            continue
        if (m := _ITER.match(line)):
            it = Iteration(k=int(m.group(1)))
            cur.iterations.append(it)
            continue
        if it is not None:
            if (m := _TIME.match(line)):
                it.total_s = _number(m.group(1))
                continue
            if (m := _SIZE.match(line)):
                it.size = int(m.group(1))
                continue
            if (m := _ECHANGE.match(line)):
                it.energy_change = _number(m.group(1))
                continue
            if (m := _RESID.match(line)):
                it.residual = _number(m.group(1))
                continue
            if stripped == "Rebuilding the expansion space":
                it.rebuilt_after = True
                continue
        if (m := _CONVERGED.search(line)):
            cur.converged_by = "resíduo" if m.group(1) == "RESIDUAL NORM" else "energias"
        elif "*** DAVIDSON DONE ***" in line:
            cur.done = True
        elif "did not converge" in line:
            cur.failed = True
        elif _STORING.match(stripped):
            cur.triplets = True
        elif (m := _TOTAL_BLOCK.match(stripped)):
            # Com triplets true, no arquivo lido, a linha só vem depois do 1º bloco: vale para o último bloco aberto.
            cur.total_block_s = _number(m.group(1))
    for block in blocks:
        _count_vectors(block)
    return {"blocos": blocks, "tda": tda, "tripletos": triplets, "erro_terminacao": error, "terminou_normal": normal}


def _count_vectors(block: Block) -> None:
    prev: Iteration | None = None
    for it in block.iterations:
        size = it.size
        if size is None or it.total_s is None:
            continue
        if prev is None or prev.rebuilt_after or (prev.size is not None and size < prev.size):
            it.vectors = size
        elif prev.size is not None and size > prev.size:
            it.vectors = size - prev.size
        prev = it


def _ls_slope(points: list[tuple[int, float]]) -> float | None:
    """Inclinação de mínimos quadrados de ``(k, log10 v)``; ``None`` com menos de 2 iterações distintas."""
    if len(points) < 2:
        return None
    mean_k = sum(k for k, _ in points) / len(points)
    mean_y = sum(y for _, y in points) / len(points)
    den = sum((k - mean_k) ** 2 for k, _ in points)
    return sum((k - mean_k) * (y - mean_y) for k, y in points) / den if den > 0 else None


def _steps_to(values: list[tuple[int, float]], tol: float | None) -> tuple[int | None, int | None]:
    """Iterações até ``tol`` pela queda do log10 nas últimas iterações: (mínimo, máximo). O mínimo vem da maior queda
    entre duas iterações seguidas; o máximo, da menor queda ou da tendência (mínimos quadrados) da janela, a mais lenta,
    então uma subida isolada não o apaga. ``None`` sem como saber: menos de 2 valores, sem queda, tendência que não cai
    (máximo) ou mais de ``MAX_STEPS`` iterações."""
    if tol is None or tol <= 0 or not values:
        return None, None
    last = values[-1][1]
    if last <= tol:
        return 0, 0
    window = values[-RESIDUAL_WINDOW:]
    slopes = [(math.log10(b) - math.log10(a)) / (kb - ka) for (ka, a), (kb, b) in zip(window, window[1:])
              if a > 0 and b > 0 and kb > ka]
    falling = [s for s in slopes if s < 0]
    if not falling:
        return None, None
    gap = math.log10(tol) - math.log10(last)   # negativo
    fastest = math.ceil(gap / min(falling) - 1e-9)
    trend = _ls_slope([(k, math.log10(v)) for k, v in window if v > 0])
    # Máximo: a queda mais lenta entre as que caem ou a tendência, a mais lenta das duas; sem tendência de queda, None.
    slowest = (math.ceil(gap / max(max(falling), trend) - 1e-9) if trend is not None and trend < 0 else None)
    if fastest > MAX_STEPS:
        return None, None
    if slowest is not None:
        slowest = max(slowest, fastest) if slowest <= MAX_STEPS else None
    return fastest, slowest


def _future_vectors(n: int, size: int, rebuilt: bool, nroots: int, maxdim: int | None) -> tuple[int, int]:
    """Vetores das próximas ``n`` iterações (``nroots`` por iteração; o espaço inteiro de 2 × raízes depois de cada
    reconstrução) e quantas reconstruções houve."""
    total = rebuilds = 0
    for _ in range(n):
        if rebuilt:
            size = vec = 2 * nroots
        else:
            vec = nroots
            size += nroots
        total += vec
        rebuilt = maxdim is not None and size >= maxdim
        rebuilds += rebuilt
    return total, rebuilds


def estimate(block: Block) -> dict:
    """Tempo até aqui e faixa do que falta num bloco. Campos ``None`` quando não dá para saber."""
    done = [it for it in block.iterations if it.complete]
    elapsed = sum(it.total_s or 0.0 for it in done)
    out: dict = {"iteracoes_lidas": len(done), "iteracao_em_curso": bool(block.iterations and
                                                                         not block.iterations[-1].complete),
                 "tempo_informado_s": round(elapsed, 1), "custo_por_vetor_s": None, "faltam_iteracoes": None,
                 "faltam_s": None, "reconstrucoes_previstas": None, "limite_de_iteracoes": False, "sem_teto": False}
    if block.done or block.converged_by or block.failed or not done:
        return out
    nroots = block.header.get("nroots")
    costs = [it.total_s / it.vectors for it in done[1:] if it.vectors and it.total_s is not None]
    last = done[-1]
    if not costs:
        return out
    # Teto: o custo por vetor das iterações ≥ 1. Piso: o menor delas ou o da iteração 0 (que processa 3 × raízes de uma
    # vez e, nas saídas lidas, sai mais barata por vetor; a reconstrução também).
    first = done[0].total_s / done[0].vectors if done[0].vectors and done[0].total_s is not None else None
    low_cost, high_cost = min(costs + ([first] if first is not None else [])), max(costs)
    out["custo_por_vetor_s"] = [round(low_cost, 3), round(high_cost, 3)]
    resid = [(it.k, it.residual) for it in done if it.residual is not None]
    energy = [(it.k, it.energy_change) for it in done if it.energy_change is not None]
    # (o RPA lido trouxe a última iteração sem a linha do resíduo)
    r_min, r_max = _steps_to(resid, block.header.get("tol_residual"))
    e_min, e_max = _steps_to(energy, block.header.get("tol_energy"))
    mins = [v for v in (r_min, e_min) if v is not None]
    maxs = [v for v in (r_max, e_max) if v is not None]
    # Qual critério fecha o bloco não é garantido (TDA lido: resíduo; RPA lido: energias): a faixa cobre os dois.
    n_min = min(mins) if mins else None
    n_max = max(maxs) if len(maxs) == len(mins) and maxs else None
    maxiter = block.header.get("maxiter")
    if maxiter is not None and n_min is not None:   # o ORCA para no limite: corta a faixa quando ela passa dele
        cap = max(0, maxiter - (last.k + 1))
        if n_min >= cap:
            n_min = n_max = cap
            out["limite_de_iteracoes"] = True
        elif (n_max is None and cap <= MAX_STEPS) or (n_max is not None and n_max > cap):
            n_max = cap   # sem tendência de queda, o limite é o teto
            out["limite_de_iteracoes"] = True
    if n_min is None or not nroots or last.size is None:
        out["faltam_iteracoes"] = [n_min, n_max]
        return out
    if out["iteracao_em_curso"]:   # a iteração cortada no meio ainda vai rodar
        n_min = max(n_min, 1)
    maxdim = block.header.get("maxdim")
    v_min, _ = _future_vectors(n_min, last.size, last.rebuilt_after, nroots, maxdim)
    t_min = round(v_min * low_cost, 1)
    if n_max is None:   # sem tendência de queda: só o piso; o máximo não dá para estimar
        out.update({"faltam_iteracoes": [n_min, None], "faltam_s": [t_min, None], "sem_teto": True})
        return out
    n_max = max(n_max, n_min)
    v_max, rebuilds = _future_vectors(n_max, last.size, last.rebuilt_after, nroots, maxdim)
    out.update({"faltam_iteracoes": [n_min, n_max], "faltam_s": [t_min, round(v_max * high_cost, 1)],
                "reconstrucoes_previstas": rebuilds})
    return out


def status(parsed: dict) -> dict:
    """Estado do Davidson na saída, com o bloco atual (1º ou 2º, singletos ou tripletos) e a estimativa do bloco em
    andamento. Estados: ``convergiu``, ``nao_convergiu`` ("did not converge"), ``interrompido`` (``error termination``
    com o bloco aberto), ``em_andamento`` e ``sem_davidson``."""
    blocks: list[Block] = parsed["blocos"]
    if not blocks:
        return {"estado": "sem_davidson"}
    expected = 2 if parsed["tripletos"] else 1
    cur = blocks[-1]
    all_converged = all(b.converged_by for b in blocks)
    if any(b.failed for b in blocks):
        state = "nao_convergiu"
    elif all_converged and (len(blocks) >= expected or parsed["terminou_normal"]):
        state = "convergiu"
    elif parsed["erro_terminacao"]:
        state = "interrompido"
    else:
        state = "em_andamento"
    waiting_second = state == "em_andamento" and all_converged
    return {"estado": state, "metodo": cur.kind, "raizes": cur.header.get("nroots"), "bloco": len(blocks),
            "blocos_esperados": max(expected, len(blocks)), "tipo_do_bloco": "tripletos" if cur.triplets else "singletos",
            "aguardando_proximo_bloco": waiting_second, "convergencia": cur.converged_by,
            "tempo_informado_total_s": round(sum(sum(it.total_s or 0.0 for it in b.iterations if it.complete)
                                                 for b in blocks), 1),
            "tempo_do_bloco_impresso_s": [b.total_block_s for b in blocks],
            "ultima_iteracao": _last(cur), "tolerancias": {k: cur.header.get(k) for k in ("tol_residual", "tol_energy")},
            "limite_de_iteracoes": cur.header.get("maxiter"),
            "estimativa": estimate(cur) if state == "em_andamento" and not waiting_second else None}


def _last(block: Block) -> dict | None:
    done = [it for it in block.iterations if it.complete]
    if not done:
        return None
    it = done[-1]
    return {"iteracao": it.k, "tamanho_do_espaco": it.size, "residuo": it.residual, "variacao_energia": it.energy_change,
            "tempo_s": it.total_s, "vetores": it.vectors, "reconstruiu_depois": it.rebuilt_after}
