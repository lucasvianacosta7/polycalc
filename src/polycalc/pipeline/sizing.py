"""Checagem de memória e de nó antes do envio de um job (ORCA em fila PBS/Torque ou Slurm, ou máquina avulsa).

Três partes, todas sem rede (quem chama entrega os textos):

1. **Pedido do input** — ``%pal nprocs`` (ou ``! PALn``) e ``%maxcore`` do ORCA → memória total pedida
   (``nprocs × (maxcore + folga por processo)``).
2. **Script de fila** — ``#PBS -l nodes=1:ppn=…``/``mem=``/``pmem=`` ou ``#SBATCH --ntasks``/``--mem``/
   ``--mem-per-cpu``. Precisa bater com o input: a fila reserva pelo menos os processos e a memória pedidos.
3. **Estado dos nós** — saída de ``pbsnodes -a``, ``sinfo -N -h -o "%N %c %m %T"``, ``scontrol show node`` ou
   ``free``. Nó down/offline/drenado (ou em estado desconhecido) e nó da lista de exclusão local são recusados;
   o pedido não pode passar do limite (padrão 75 %) da RAM do nó.

Com um número de passadas (o mesmo cálculo repetido no job) e o tempo de uma passada, avisa quando o limite de tempo
do script de fila (``walltime``/``--time``) não cobre todas.

A lista de exclusão e o limite ficam num arquivo local, fora do git (``$POLYCALC_HOME/checagem_envio.json``)::

    {"limite_ram": 0.75, "folga_mb_por_processo": 0, "nos_excluidos": ["nome-do-no", "prefixo*"], "fator_scratch": 1}

O ``fator_scratch`` multiplica a estimativa do disco temporário do ORCA (:mod:`.scratch`), conferida contra o espaço
livre da pasta do pacote no cluster.

O limite de 75 % já é a folga recomendada pelo manual do ORCA (``%maxcore`` ≈ 75 % da memória física por núcleo),
por isso a folga extra por processo começa em zero e só sobe quando o programa precisar de mais.
"""

from __future__ import annotations

import fnmatch
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..services.errors import ServiceError
from . import scratch as scratch_mod

DEFAULT_LIMIT = 0.75
CONFIG_NAME = "checagem_envio.json"
CONFIG_MAX_BYTES = 256 * 1024
MAX_EXCLUSIONS = 10_000

# Estados que aceitam job novo. Qualquer outro (down, offline, drain, fail, maint, unknown, …) é recusado:
# na dúvida, não envia.
_FREE_STATES = {"free", "idle"}
_BUSY_STATES = {"job-exclusive", "job-sharing", "busy", "alloc", "allocated", "mix", "mixed", "completing", "comp"}
# Sufixos do sinfo: * = não responde (recusado), ~ # % ! = energia/reinício (recusado), $ @ ^ - + = só anotação.
_SLURM_BAD_SUFFIX = set("*~#%!")
_SLURM_NOTE_SUFFIX = set("$@^-+")

_MB_PER = {"b": 1 / 2**20, "k": 1 / 1024, "m": 1.0, "g": 1024.0, "t": 1024.0**2}


class PreflightError(ServiceError):
    """Envio bloqueado: a mensagem diz o motivo; ``detail`` traz o resumo de dimensionamento."""


# --------------------------------------------------------------------------- #
# Unidades
# --------------------------------------------------------------------------- #

_MEM_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(?:([kmgt])(?:i?b|i)?|(b))?\s*$", re.IGNORECASE)


def mem_to_mb(value: str | float | int | None, default_unit: str = "m") -> float | None:
    """Converte ``64gb``, ``32000mb``, ``16G``, ``62Gi``, ``65901036kb`` ou um número (na unidade padrão) para MB
    (base 1024, como PBS, Slurm e ``free``). Valor inválido, negativo ou não finito → ``None``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number, unit = float(value), default_unit.lower()
    else:
        m = _MEM_RE.match(str(value))
        if not m:
            return None
        number, unit = float(m.group(1)), (m.group(2) or m.group(3) or default_unit).lower()
    if not math.isfinite(number) or number < 0 or unit not in _MB_PER:
        return None
    return number * _MB_PER[unit]


def _fmt_mb(mb: float | None) -> str:
    if mb is None:
        return "?"
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"


# --------------------------------------------------------------------------- #
# Input do ORCA
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class JobRequest:
    """O que um input pede: processos e memória por processo (MB). ``maxcore_mb`` ``None`` = não declarado."""

    nprocs: int
    maxcore_mb: float | None
    source: str = ""

    def total_mb(self, overhead_mb_per_proc: float = 0.0) -> float | None:
        if self.maxcore_mb is None:
            return None
        return self.nprocs * (self.maxcore_mb + overhead_mb_per_proc)


_PAL_INLINE = re.compile(r"%pal\b(.*?)\bend\b", re.IGNORECASE | re.DOTALL)
_NPROCS = re.compile(r"\bnprocs\s+([0-9]+)\b", re.IGNORECASE)
_PAL_KEYWORD = re.compile(r"(?<![A-Za-z0-9])PAL([0-9]+)(?![A-Za-z0-9])", re.IGNORECASE)
_MAXCORE = re.compile(r"^\s*%maxcore\s+([0-9]+(?:\.[0-9]+)?)\s*$", re.IGNORECASE | re.MULTILINE)


def _strip_orca_comments(text: str) -> str:
    # No ORCA, '#' comenta até o fim da linha (ou até o próximo '#').
    return "\n".join(re.sub(r"#.*$", "", line) for line in text.splitlines())


def parse_orca_resources(text: str, source: str = "") -> JobRequest | None:
    """Lê ``%pal nprocs`` (bloco numa linha ou em várias), ``! PALn`` e ``%maxcore`` de um input do ORCA.

    Devolve ``None`` se o texto não parece input do ORCA (sem linha ``!`` nem ``%pal``/``%maxcore``), como os
    inputs de detalhes do xtb. ``nprocs`` sem ``%pal`` nem ``PALn`` é 1 (ORCA serial)."""
    clean = _strip_orca_comments(text)
    has_bang = any(line.lstrip().startswith("!") for line in clean.splitlines())
    pal_blocks = list(_PAL_INLINE.finditer(clean))
    pal_block = pal_blocks[-1] if pal_blocks else None
    maxcores = _MAXCORE.findall(clean)
    bang_lines = " ".join(line for line in clean.splitlines() if line.lstrip().startswith("!"))
    pal_keywords = _PAL_KEYWORD.findall(bang_lines)
    if not (has_bang or pal_block or maxcores):
        return None
    nprocs = 1
    if pal_block:
        found = _NPROCS.findall(pal_block.group(1))
        if not found:
            raise ServiceError(f"{source or 'input'}: bloco %pal sem 'nprocs N'.")
        nprocs = int(found[-1])
    elif pal_keywords:
        nprocs = int(pal_keywords[-1])
    if nprocs < 1:
        raise ServiceError(f"{source or 'input'}: nprocs precisa ser pelo menos 1.")
    maxcore = float(maxcores[-1]) if maxcores else None
    if maxcore is not None and (not math.isfinite(maxcore) or maxcore <= 0):
        raise ServiceError(f"{source or 'input'}: %maxcore precisa ser positivo.")
    return JobRequest(nprocs=nprocs, maxcore_mb=maxcore, source=source)


# --------------------------------------------------------------------------- #
# Script de fila
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class QueueRequest:
    """O que o script de fila reserva. ``None`` = não declarado no script."""

    scheduler: str  # "pbs" ou "slurm"
    slots: int | None = None
    mem_mb: float | None = None
    mem_per_proc_mb: float | None = None
    source: str = ""
    mem_all_node: bool = False
    walltime_s: float | None = None


def _pbs_resources(lines: list[str]) -> dict[str, str]:
    """Junta os ``-l`` das diretivas ``#PBS`` em ``{recurso: valor}`` (``nodes=1:ppn=8,mem=32gb`` e ``select=…``)."""
    out: dict[str, str] = {}
    for line in lines:
        for chunk in re.findall(r"-l\s+(\S+)", line):
            for item in chunk.split(","):
                key, sep, value = item.partition("=")
                if not sep:
                    continue
                key = key.strip().lower()
                if key in ("nodes", "select"):  # o resto (ppn, ncpus, mem…) vem separado por ':'
                    head, *extras = value.split(":")
                    out[key] = head
                    for extra in extras:
                        k2, sep2, v2 = extra.partition("=")
                        if sep2:
                            out[k2.strip().lower()] = v2.strip()
                else:
                    out[key] = value.strip()
    return out


def _int_or_none(value: str | None) -> int | None:
    if value is None or not re.fullmatch(r"[0-9]+", value.strip()):
        return None
    return int(value)


def _strict_mem(value: str | None, default_unit: str, what: str, source: str) -> float | None:
    if value is None:
        return None
    mb = mem_to_mb(value, default_unit)
    if mb is None:
        raise ServiceError(f"{source or 'script de fila'}: {what} ilegível: {value!r}.")
    return mb


_DURATION = re.compile(r"(?:(\d{1,9})-)?(\d{1,9})(?::(\d{1,9}))?(?::(\d{1,9}))?")  # teto: número absurdo → None


def duration_s(value: str | None, *, bare: str = "min") -> float | None:
    """Duração em segundos: ``D-HH[:MM[:SS]]``, ``HH:MM:SS``, ``MM:SS`` ou número puro (``bare``: ``min`` como no
    Slurm, ``s`` como no PBS). Ilegível, zero ou sem limite (``UNLIMITED``) → ``None``."""
    m = _DURATION.fullmatch(str(value or "").strip())
    if not m:
        return None
    days, a, b, c = (int(x) if x else None for x in m.groups())
    assert a is not None  # o grupo do meio é obrigatório
    if days is not None:
        total = days * 86400 + a * 3600 + (b or 0) * 60 + (c or 0)
    elif c is not None:
        total = a * 3600 + (b or 0) * 60 + c
    elif b is not None:
        total = a * 60 + b
    else:
        total = a if bare == "s" else a * 60
    return float(total) or None


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}"


def parse_queue_script(text: str, source: str = "") -> QueueRequest | None:
    """Lê as diretivas ``#PBS``/``#SBATCH``. Sem nenhuma das duas → ``None``."""
    lines = text.splitlines()
    pbs = [line for line in lines if line.lstrip().startswith("#PBS")]
    slurm = [line for line in lines if line.lstrip().startswith("#SBATCH")]
    if pbs and slurm:
        raise ServiceError(f"{source or 'script de fila'}: mistura #PBS e #SBATCH; use um escalonador só.")
    if pbs:
        res = _pbs_resources(pbs)
        nodes = _int_or_none(res.get("nodes") or res.get("select")) or 1
        per_node = _int_or_none(res.get("mpiprocs") or res.get("ppn") or res.get("ncpus"))
        slots = per_node * nodes if per_node is not None else None
        mem = _strict_mem(res.get("mem"), "b", "mem=", source)  # PBS sem unidade = bytes
        if mem is not None and res.get("select") is not None:
            mem *= nodes  # no select, mem é por bloco
        pmem = _strict_mem(res.get("pmem") or res.get("pvmem"), "b", "pmem=", source)
        return QueueRequest("pbs", slots, mem, pmem, source, walltime_s=duration_s(res.get("walltime"), bare="s"))
    if slurm:
        short_map = {"-n": "--ntasks", "-N": "--nodes", "-c": "--cpus-per-task", "-t": "--time"}
        opts: dict[str, str] = {}
        for line in slurm:
            body = line.lstrip()[len("#SBATCH"):].strip()
            body = body.split(" #", 1)[0].strip()
            tokens = body.split()
            i = 0
            while i < len(tokens):
                tok = tokens[i]
                if tok.startswith("--"):
                    key, sep, val = tok.partition("=")
                    if sep:
                        opts[key] = val
                    elif i + 1 < len(tokens) and not tokens[i + 1].startswith("-"):
                        opts[key] = tokens[i + 1]
                        i += 1
                    else:
                        opts[key] = ""
                elif re.fullmatch(r"-[a-zA-Z]", tok) and i + 1 < len(tokens):
                    opts[short_map.get(tok, tok)] = tokens[i + 1]
                    i += 1
                elif re.fullmatch(r"-[nNc][0-9]+|-t[0-9][0-9:-]*", tok):
                    opts[short_map[tok[:2]]] = tok[2:]
                i += 1
        nodes = _int_or_none((opts.get("--nodes") or "").split("-")[0]) or 1
        ntasks = _int_or_none(opts.get("--ntasks"))
        per_node = _int_or_none(opts.get("--ntasks-per-node"))
        slots = ntasks if ntasks is not None else (per_node * nodes if per_node is not None else None)
        if slots is None:
            slots = _int_or_none(opts.get("--cpus-per-task"))
        mem_raw = _strict_mem(opts.get("--mem"), "m", "--mem", source)  # Slurm sem unidade = MB
        mem_all_node = mem_raw == 0.0  # no Slurm, --mem=0 pede toda a RAM do nó
        mem = None if mem_all_node else (mem_raw * nodes if mem_raw is not None else None)
        per_cpu = _strict_mem(opts.get("--mem-per-cpu"), "m", "--mem-per-cpu", source)
        return QueueRequest("slurm", slots, mem, per_cpu, source, mem_all_node=mem_all_node,
                            walltime_s=duration_s(opts.get("--time")))
    return None


# --------------------------------------------------------------------------- #
# Estado dos nós
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class NodeInfo:
    name: str
    state: str  # como o escalonador escreveu
    status: str  # "livre", "ocupado" ou "fora" (down/offline/drenado/desconhecido)
    cores: int | None
    ram_mb: float | None


def _classify(raw_state: str) -> str:
    parts = [p for p in re.split(r"[,+\s]+", raw_state.strip().lower()) if p]
    if not parts:
        return "fora"
    if all(p in _FREE_STATES for p in parts):
        return "livre"
    if all(p in _FREE_STATES or p in _BUSY_STATES for p in parts):
        return "ocupado"
    return "fora"


def _classify_slurm(raw_state: str) -> str:
    state = raw_state.strip()
    suffixes = set()
    while state and state[-1] in _SLURM_BAD_SUFFIX | _SLURM_NOTE_SUFFIX:
        suffixes.add(state[-1])
        state = state[:-1]
    if suffixes & _SLURM_BAD_SUFFIX:
        return "fora"
    return _classify(state)


def _parse_pbsnodes(text: str) -> list[NodeInfo]:
    nodes: list[NodeInfo] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [line for line in block.splitlines() if line.strip()]
        if not lines or lines[0].startswith((" ", "\t")):
            continue
        name = lines[0].strip()
        attrs: dict[str, str] = {}
        for line in lines[1:]:
            key, sep, value = line.partition("=")
            if sep:
                attrs[key.strip().lower()] = value.strip()
        status: dict[str, str] = {}
        for item in attrs.get("status", "").split(","):
            key, sep, value = item.partition("=")
            if sep:
                status[key.strip().lower()] = value.strip()
        ram = mem_to_mb(status.get("physmem") or status.get("totmem") or attrs.get("resources_available.mem"), "k")
        cores = _int_or_none(attrs.get("resources_available.ncpus") or attrs.get("np") or attrs.get("pcpus")
                             or status.get("ncpus"))
        state = attrs.get("state", "")
        nodes.append(NodeInfo(name, state, _classify(state), cores, ram))
    return nodes


def _parse_sinfo(text: str) -> list[NodeInfo]:
    """``sinfo -N -h -o "%N %c %m %T"``: nome, CPUs, memória (MB) e estado; nó repetido em várias partições vira um."""
    nodes: dict[str, NodeInfo] = {}
    for line in text.splitlines():
        cols = line.split()
        if not cols or cols[0].upper() in ("NODELIST", "HOSTNAMES"):
            continue
        if len(cols) != 4:
            raise ServiceError(f"Linha do sinfo fora do formato '%N %c %m %T': {line.strip()[:80]!r}.")
        name, cpus, mem, state = cols
        info = NodeInfo(name, state, _classify_slurm(state), _int_or_none(cpus), mem_to_mb(mem.rstrip("+"), "m"))
        prev = nodes.get(name)
        if prev and prev.status == "fora":
            continue  # se alguma linha diz que está fora, fica fora
        nodes[name] = info
    return list(nodes.values())


def _parse_scontrol(text: str) -> list[NodeInfo]:
    nodes: list[NodeInfo] = []
    for chunk in re.split(r"(?=NodeName=)", text):
        if not chunk.strip().startswith("NodeName="):
            continue
        attrs: dict[str, str] = {m.group(1): m.group(2) for m in re.finditer(r"([A-Za-z]+)=(\S*)", chunk)}
        state = attrs.get("State", "")
        nodes.append(NodeInfo(attrs.get("NodeName", "?"), state, _classify_slurm(state),
                              _int_or_none(attrs.get("CPUTot")), mem_to_mb(attrs.get("RealMemory"), "m")))
    return nodes


def _parse_free(text: str, unit: str, name: str, cores: int | None) -> list[NodeInfo]:
    for line in text.splitlines():
        cols = line.split()
        if cols and cols[0].lower() in ("mem:", "mem.:", "mem"):
            if len(cols) < 2:
                break
            ram = mem_to_mb(cols[1].replace(",", "."), unit)
            if ram is None or not math.isfinite(ram) or ram <= 0:
                raise ServiceError(f"Total de memória ilegível na saída do free: {cols[1]!r}.")
            return [NodeInfo(name, "free", "livre", cores, ram)]
    raise ServiceError("Saída do free sem a linha 'Mem:'.")


NODE_FORMATS = ("auto", "pbsnodes", "sinfo", "scontrol", "free")


def detect_format(text: str) -> str:
    if "NodeName=" in text:
        return "scontrol"
    if re.search(r"^\s*Mem\.?:", text, re.MULTILINE):
        return "free"
    if re.search(r"^\s+state\s*=", text, re.MULTILINE):
        return "pbsnodes"
    return "sinfo"


def parse_node_states(text: str, fmt: str = "auto", *, free_unit: str = "k", local_name: str = "maquina",
                      local_cores: int | None = None) -> list[NodeInfo]:
    """Lê a saída de ``pbsnodes -a``, ``sinfo -N -h -o "%N %c %m %T"``, ``scontrol show node`` ou ``free``.

    ``free`` sem opção mostra KiB (``free_unit='k'``); ``free -m`` → ``'m'``; ``free -h`` traz a unidade no valor."""
    if fmt not in NODE_FORMATS:
        raise ServiceError(f"Formato de estado dos nós desconhecido: {fmt}. Use um de {', '.join(NODE_FORMATS)}.")
    if free_unit not in _MB_PER:
        raise ServiceError("Unidade do free: use b, k, m ou g.")
    fmt = detect_format(text) if fmt == "auto" else fmt
    if fmt == "pbsnodes":
        nodes = _parse_pbsnodes(text)
    elif fmt == "sinfo":
        nodes = _parse_sinfo(text)
    elif fmt == "scontrol":
        nodes = _parse_scontrol(text)
    else:
        nodes = _parse_free(text, free_unit, local_name, local_cores)
    return nodes


# --------------------------------------------------------------------------- #
# Configuração local (fora do git)
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class LocalConfig:
    limit: float = DEFAULT_LIMIT
    overhead_mb_per_proc: float = 0.0
    excluded: tuple[str, ...] = ()
    scratch_factor: float = scratch_mod.DEFAULT_FACTOR
    max_local: int = 1                 # admissão do lançador local (pedido 0830, item 3a)
    max_temp_C: float = 90.0


def validate_limit(value: Any) -> float:
    if isinstance(value, bool):
        raise ServiceError(f"Limite de RAM inválido: {value!r}. Use uma fração entre 0 e 1 (ex.: 0.75).")
    try:
        limit = float(value)
    except (TypeError, ValueError):
        raise ServiceError(f"Limite de RAM inválido: {value!r}. Use uma fração entre 0 e 1 (ex.: 0.75).") from None
    if not math.isfinite(limit) or not 0 < limit <= 1:
        raise ServiceError(f"Limite de RAM inválido: {value!r}. Use uma fração entre 0 e 1 (ex.: 0.75).")
    return limit


def validate_overhead(value: Any) -> float:
    if isinstance(value, bool):
        raise ServiceError(f"Folga por processo inválida: {value!r} (MB, número ≥ 0).")
    try:
        overhead = float(value)
    except (TypeError, ValueError):
        raise ServiceError(f"Folga por processo inválida: {value!r} (MB, número ≥ 0).") from None
    if not math.isfinite(overhead) or overhead < 0:
        raise ServiceError(f"Folga por processo inválida: {value!r} (MB, número ≥ 0).")
    return overhead


def validate_scratch_factor(value: Any) -> float:
    message = f"Fator do scratch inválido: {value!r} (número > 0; 1 = estimativa sem ajuste)."
    if isinstance(value, bool):
        raise ServiceError(message)
    try:
        factor = float(value)
    except (TypeError, ValueError):
        raise ServiceError(message) from None
    if not math.isfinite(factor) or not 0 < factor <= 1000:
        raise ServiceError(message)
    return factor


def parse_exclusions(text: str) -> tuple[str, ...]:
    """Um nome (ou padrão com ``*``/``?``) por linha; ``#`` comenta."""
    out = []
    for raw in text.splitlines():
        item = raw.split("#", 1)[0].strip()
        if item:
            out.append(item)
    if len(out) > MAX_EXCLUSIONS:
        raise ServiceError(f"Lista de exclusão grande demais (máx. {MAX_EXCLUSIONS} nomes).")
    return tuple(out)


def _reject_constant(value: str) -> Any:
    raise ValueError(f"valor não aceito: {value}")


def load_local_config(home: Path) -> LocalConfig:
    """Lê ``checagem_envio.json`` da pasta de dados (fora do git). Ausente → padrões; malformado → erro (não envia)."""
    path = Path(home) / CONFIG_NAME
    if path.is_symlink():
        raise ServiceError(f"{CONFIG_NAME} precisa ser um arquivo comum (não link nem pasta).")
    if not path.exists():
        return LocalConfig()
    if not path.is_file():
        raise ServiceError(f"{CONFIG_NAME} precisa ser um arquivo comum (não link nem pasta).")
    if path.stat().st_size > CONFIG_MAX_BYTES:
        raise ServiceError(f"{CONFIG_NAME} maior que {CONFIG_MAX_BYTES // 1024} KB.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ServiceError(f"{CONFIG_NAME} ilegível: {exc}") from exc
    if not isinstance(data, dict):
        raise ServiceError(f"{CONFIG_NAME} precisa ser um objeto JSON.")
    unknown = set(data) - {"limite_ram", "folga_mb_por_processo", "nos_excluidos", "fator_scratch", "max_locais",
                           "temperatura_max_C"}
    if unknown:
        raise ServiceError(f"{CONFIG_NAME}: chave(s) desconhecida(s): {', '.join(sorted(unknown))}.")
    excluded = data.get("nos_excluidos", [])
    if not isinstance(excluded, list) or not all(isinstance(x, str) and x.strip() for x in excluded):
        raise ServiceError(f"{CONFIG_NAME}: 'nos_excluidos' precisa ser uma lista de nomes.")
    if len(excluded) > MAX_EXCLUSIONS:
        raise ServiceError(f"{CONFIG_NAME}: lista de exclusão grande demais (máx. {MAX_EXCLUSIONS} nomes).")
    return LocalConfig(limit=validate_limit(data.get("limite_ram", DEFAULT_LIMIT)),
                       overhead_mb_per_proc=validate_overhead(data.get("folga_mb_por_processo", 0)),
                       excluded=tuple(x.strip() for x in excluded),
                       scratch_factor=validate_scratch_factor(data.get("fator_scratch", scratch_mod.DEFAULT_FACTOR)),
                       max_local=validate_max_local(data.get("max_locais", 1)),
                       max_temp_C=validate_max_temp(data.get("temperatura_max_C", 90.0)))


def validate_max_local(value: Any) -> int:
    """Cálculos locais ao mesmo tempo: inteiro de 1 a 64."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 64:
        raise ServiceError(f"{CONFIG_NAME}: 'max_locais' inválido: {value!r} (inteiro de 1 a 64).")
    return value


def validate_max_temp(value: Any) -> float:
    """Temperatura máxima para começar um cálculo local, em °C: de 40 a 120."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not 40 <= value <= 120:
        raise ServiceError(f"{CONFIG_NAME}: 'temperatura_max_C' inválida: {value!r} (°C, de 40 a 120).")
    return float(value)


def is_excluded(name: str, patterns: tuple[str, ...] | list[str]) -> bool:
    short = name.split(".", 1)[0]  # aceita o nome curto para um nó listado com domínio
    return any(fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(short, p) for p in patterns)


# --------------------------------------------------------------------------- #
# Avaliação e resumo
# --------------------------------------------------------------------------- #

@dataclass
class SizingReport:
    nprocs: int | None = None
    maxcore_mb: float | None = None
    overhead_mb_per_proc: float = 0.0
    total_mb: float | None = None
    limit: float = DEFAULT_LIMIT
    queue: dict | None = None
    target: str | None = None
    node_ram_mb: float | None = None
    node_fraction: float | None = None
    apt_nodes: list[dict] = field(default_factory=list)
    refused_nodes: list[dict] = field(default_factory=list)
    inputs: list[dict] = field(default_factory=list)
    passes: dict | None = None
    scratch: dict | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {"apto": self.ok, "nucleos": self.nprocs, "memoria_por_nucleo_mb": self.maxcore_mb,
                "folga_mb_por_processo": self.overhead_mb_per_proc, "memoria_total_mb": self.total_mb,
                "limite_ram": self.limit, "fila": self.queue, "no_alvo": self.target,
                "ram_no_alvo_mb": self.node_ram_mb, "fracao_ram_no_alvo": self.node_fraction,
                "nos_aptos": self.apt_nodes, "nos_recusados": self.refused_nodes, "entradas": self.inputs,
                "passadas": self.passes, "scratch": self.scratch, "erros": self.errors, "avisos": self.warnings}

    def lines(self) -> list[str]:
        out = ["Dimensionamento do envio:"]
        if self.nprocs is not None:
            out.append(f"  núcleos (nprocs): {self.nprocs}")
            out.append(f"  memória por núcleo (%maxcore): {_fmt_mb(self.maxcore_mb)}"
                       + (f" + folga {_fmt_mb(self.overhead_mb_per_proc)}" if self.overhead_mb_per_proc else ""))
            out.append(f"  total pedido: {_fmt_mb(self.total_mb)}")
        if self.queue:
            qmem = "toda a RAM do nó" if self.queue.get("memoria_toda_ram") else _fmt_mb(self.queue["memoria_mb"])
            out.append(f"  fila ({self.queue['escalonador']}): {self.queue['processos'] or '?'} processos, "
                       f"memória {qmem}")
        if self.target:
            pct = f"{100 * self.node_fraction:.0f} %" if self.node_fraction is not None else "?"
            out.append(f"  nó alvo {self.target}: RAM {_fmt_mb(self.node_ram_mb)}, uso {pct} "
                       f"(limite {100 * self.limit:.0f} %)")
        elif self.node_ram_mb is not None:
            pct = f"{100 * self.node_fraction:.0f} %" if self.node_fraction is not None else "?"
            out.append(f"  RAM do nó: {_fmt_mb(self.node_ram_mb)}, uso {pct} (limite {100 * self.limit:.0f} %)")
        if self.apt_nodes or self.refused_nodes:
            aptos = ", ".join(
                f"{n['no']} ({100 * n['fracao_ram']:.0f} %)" if n["fracao_ram"] is not None else str(n["no"])
                for n in self.apt_nodes
            ) or "nenhum"
            out.append(f"  nós aptos: {aptos}")
            for n in self.refused_nodes:
                out.append(f"  recusado {n['no']}: {n['motivo']}")
        if self.passes:
            p = self.passes
            out.append(f"  passadas: {p['passadas']} × {fmt_duration(p['tempo_por_passada_s'])} = "
                       f"{fmt_duration(p['tempo_total_s'])} (limite do job {fmt_duration(p['limite_s'])})")
        if self.scratch and self.scratch.get("estimativa_mb") is not None:
            sc = self.scratch
            where = (f"; livre em {sc['pasta']}: {_fmt_mb(sc['livre_mb'])}" if sc.get("livre_mb") is not None else "")
            out.append(f"  scratch estimado (piso, maior input): {_fmt_mb(sc['estimativa_mb'])} ({sc['arquivo']}: "
                       f"{sc['funcoes_de_base']} funções de base, {sc['base']}){where}")
        out += [f"  AVISO: {w}" for w in self.warnings]
        out += [f"  BLOQUEIO: {e}" for e in self.errors]
        ok = "apto para envio" + {0: "", 1: " (com aviso)"}.get(len(self.warnings), " (com avisos)")
        out.append("  resultado: " + (ok if self.ok else "envio bloqueado"))
        return out


def _aggregate(jobs: list[JobRequest], overhead: float, report: SizingReport) -> None:
    """Inputs rodam um depois do outro: vale o pico (maior total) e o maior nprocs."""
    for job in jobs:
        report.inputs.append({"arquivo": job.source, "nprocs": job.nprocs, "maxcore_mb": job.maxcore_mb,
                              "total_mb": job.total_mb(overhead)})
        if job.maxcore_mb is None:
            report.errors.append(f"{job.source or 'input'}: sem %maxcore; declare a memória por núcleo (MB).")
    known = [j for j in jobs if j.maxcore_mb is not None]
    if not jobs:
        report.errors.append("Nenhum input do ORCA com %pal/%maxcore para checar.")
        return
    report.nprocs = max(j.nprocs for j in jobs)
    if known:
        peak = max(known, key=lambda j: j.total_mb(overhead) or 0.0)
        report.maxcore_mb = peak.maxcore_mb
        report.total_mb = max(j.total_mb(overhead) or 0.0 for j in known)


def _queue_dict(queue: QueueRequest) -> dict:
    doc: dict[str, Any] = {"escalonador": queue.scheduler, "processos": queue.slots, "memoria_mb": queue.mem_mb,
                           "memoria_por_processo_mb": queue.mem_per_proc_mb, "arquivo": queue.source}
    if queue.mem_all_node:
        doc["memoria_toda_ram"] = True
    if queue.walltime_s is not None:
        doc["tempo_limite_s"] = queue.walltime_s
    return doc


def _check_passes(report: SizingReport, queue: QueueRequest | None, passes: int, pass_s: float | None) -> None:
    """Avisa (não bloqueia) quando o limite de tempo do job não cobre as passadas pedidas."""
    limit_s = queue.walltime_s if queue is not None else None
    total = passes * pass_s if pass_s is not None else None
    report.passes = {"passadas": passes, "tempo_por_passada_s": pass_s, "tempo_total_s": total, "limite_s": limit_s}
    many = passes != 1
    count = f"{passes} passada{'s' if many else ''}"
    if total is None:
        report.warnings.append(f"Sem o tempo de cada passada ({count}): limite de tempo do job não conferido.")
    elif limit_s is None:
        what = "Script de fila sem limite de tempo legível" if queue is not None else "Sem script de fila (--fila)"
        report.warnings.append(f"{what}: não deu para conferir se {'as ' if many else 'a '}{count} "
                               f"{'cabem' if many else 'cabe'} no job.")
    elif total > limit_s:
        report.warnings.append(f"O limite de tempo do job ({fmt_duration(limit_s)}) não cobre {count} de "
                               f"{fmt_duration(pass_s)} (total {fmt_duration(total)}).")


def _check_queue(queue: QueueRequest, report: SizingReport, jobs: list[JobRequest], overhead: float) -> None:
    report.queue = _queue_dict(queue)
    label = "ppn/ncpus" if queue.scheduler == "pbs" else "--ntasks"
    mem_label = "mem=" if queue.scheduler == "pbs" else "--mem"
    if queue.slots is None:
        report.errors.append(f"Script de fila sem número de processos ({label}).")
    for job in jobs:
        name = job.source or "input"
        if queue.slots is not None and job.nprocs > queue.slots:
            report.errors.append(f"{name}: %pal nprocs {job.nprocs} passa dos {label}={queue.slots} reservados no "
                                 "script de fila.")
        elif queue.slots is not None and job.nprocs < queue.slots:
            report.warnings.append(f"{name}: %pal nprocs {job.nprocs} usa menos que os {label}={queue.slots} "
                                   "reservados (núcleos ociosos).")
        total = job.total_mb(overhead)
        if total is not None and queue.mem_mb is not None and total > queue.mem_mb:
            report.errors.append(f"{name}: pede {_fmt_mb(total)} ({job.nprocs} × {_fmt_mb(job.maxcore_mb)}"
                                 + (" + folga" if overhead else "") + f") e a fila reserva só {_fmt_mb(queue.mem_mb)} "
                                 f"({mem_label}).")
        per_proc = (job.maxcore_mb + overhead) if job.maxcore_mb is not None else None
        if per_proc is not None and queue.mem_per_proc_mb is not None and per_proc > queue.mem_per_proc_mb:
            per_label = "pmem=" if queue.scheduler == "pbs" else "--mem-per-cpu"
            report.errors.append(f"{name}: %maxcore {_fmt_mb(per_proc)} por processo passa do {per_label} "
                                 f"({_fmt_mb(queue.mem_per_proc_mb)}).")
    if queue.mem_mb is None and queue.mem_per_proc_mb is None and not queue.mem_all_node:
        report.warnings.append(f"Script de fila sem memória declarada ({mem_label}); vale o padrão da fila, "
                               "que costuma ser pequeno.")


def _node_fraction(total: float | None, ram: float | None) -> float | None:
    if total is None or ram is None or not math.isfinite(ram) or ram <= 0:
        return None
    return total / ram


def _evaluate_nodes(report: SizingReport, nodes: list[NodeInfo], *, total: float | None, need_cores: int | None,
                    excluded: tuple[str, ...] | list[str], limit: float, target: str | None = None,
                    check_ram: bool = True) -> None:
    if not nodes:
        report.errors.append("Nenhum nó lido na saída do estado dos nós.")
    for node in nodes:
        reason = None
        frac = _node_fraction(total, node.ram_mb) if check_ram else None
        if node.status == "fora":
            reason = f"estado '{node.state or '?'}' (fora do ar, drenado ou desconhecido)"
        elif is_excluded(node.name, excluded):
            reason = "na lista de exclusão local"
        elif check_ram and (node.ram_mb is None or not math.isfinite(node.ram_mb) or node.ram_mb <= 0):
            reason = "RAM desconhecida ou inválida"
        elif need_cores is not None and node.cores is not None and node.cores < need_cores:
            reason = f"{node.cores} núcleos, menos que os {need_cores} pedidos"
        elif check_ram and frac is not None and frac > limit:
            reason = (f"pedido {_fmt_mb(total)} = {100 * frac:.0f} % da RAM ({_fmt_mb(node.ram_mb)}), "
                      f"acima do limite de {100 * limit:.0f} %")
        if check_ram and (node.name == target or (target is None and len(nodes) == 1)):
            report.node_ram_mb, report.node_fraction = node.ram_mb, frac
        if reason:
            report.refused_nodes.append({"no": node.name, "estado": node.state, "motivo": reason})
        else:
            report.apt_nodes.append({"no": node.name, "estado": node.status, "nucleos": node.cores,
                                     "ram_mb": node.ram_mb, "fracao_ram": frac})
    if target is not None:
        match = [n for n in nodes if n.name == target]
        if not match:
            report.errors.append(f"Nó alvo {target} não aparece na saída do estado dos nós.")
        else:
            refused = [r for r in report.refused_nodes if r["no"] == target]
            if refused:
                report.errors.append(f"Nó alvo {target} recusado: {refused[0]['motivo']}.")
    elif nodes and not report.apt_nodes:
        report.errors.append("Nenhum nó apto: todos estão fora do ar, excluídos ou pequenos demais para o pedido.")


def evaluate(jobs: list[JobRequest], *, queue: QueueRequest | None = None, nodes: list[NodeInfo] | None = None,
             target: str | None = None, node_ram_mb: float | None = None, excluded: tuple[str, ...] | list[str] = (),
             limit: float = DEFAULT_LIMIT, overhead_mb_per_proc: float = 0.0,
             require_node_info: bool = True, passes: int | None = None, pass_s: float | None = None) -> SizingReport:
    """Junta tudo e devolve o resumo com ``errors`` (bloqueiam o envio) e ``warnings``.

    Com ``target``, só aquele nó conta; sem ele, basta um nó apto (no ar, fora da lista de exclusão, com núcleos
    suficientes e com o pedido dentro do limite da RAM). Com ``passes``, avisa se o limite de tempo do job não cobre
    ``passes × pass_s`` segundos."""
    limit = validate_limit(limit)
    overhead = validate_overhead(overhead_mb_per_proc)
    report = SizingReport(limit=limit, overhead_mb_per_proc=overhead, target=target)
    _aggregate(jobs, overhead, report)
    if queue is not None:
        _check_queue(queue, report, jobs, overhead)
    total = report.total_mb
    need_cores = report.nprocs or 1
    if nodes is not None:
        _evaluate_nodes(report, nodes, total=total, need_cores=need_cores, excluded=excluded, limit=limit,
                        target=target, check_ram=True)
    elif node_ram_mb is not None:
        if not math.isfinite(node_ram_mb) or node_ram_mb <= 0:
            report.errors.append("RAM do nó inválida.")
        else:
            report.node_ram_mb = node_ram_mb
            report.node_fraction = _node_fraction(total, node_ram_mb)
            if report.node_fraction is not None and report.node_fraction > limit:
                report.errors.append(f"Pedido {_fmt_mb(total)} = {100 * report.node_fraction:.0f} % da RAM do nó "
                                     f"({_fmt_mb(node_ram_mb)}), acima do limite de {100 * limit:.0f} %.")
            if target and is_excluded(target, excluded):
                report.errors.append(f"Nó alvo {target} está na lista de exclusão local.")
    elif require_node_info:
        report.errors.append("Informe o estado dos nós ou a RAM do nó para comparar a memória.")
    else:
        report.warnings.append("Estado dos nós indisponível: memória não comparada com a RAM do nó.")
    if passes is not None:
        _check_passes(report, queue, passes, pass_s)
    return report


# --------------------------------------------------------------------------- #
# Pacote do PolyCalc (usado antes do envio ao cluster)
# --------------------------------------------------------------------------- #

INPUT_MAX_BYTES = 2 * 1024 * 1024
MAX_INPUTS = 10_000


def package_jobs(root: Path) -> list[JobRequest]:
    """Inputs do ORCA do pacote (links simbólicos e arquivos grandes demais são ignorados)."""
    jobs: list[JobRequest] = []
    for path in sorted(Path(root).rglob("*.inp"))[:MAX_INPUTS]:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > INPUT_MAX_BYTES:
            continue
        rel = path.relative_to(root).as_posix()
        job = parse_orca_resources(path.read_text(encoding="utf-8", errors="replace"), rel)
        if job is not None:
            jobs.append(job)
    return jobs


def node_state_command(scheduler: str, partition: str | None = None) -> str | None:
    """Comando fixo (sem dado do usuário além da partição já validada e citada) que lista os nós."""
    import shlex

    if scheduler == "pbs":
        return "pbsnodes -a"
    if scheduler == "slurm":
        part = f" -p {shlex.quote(partition)}" if partition else ""
        return f"sinfo -N -h{part} -o '%N %c %m %T'"
    return "free -k"


def check_scratch(report: SizingReport, estimates: list[scratch_mod.ScratchEstimate], *, free_text: str | None,
                  free_path: str | None, node_scratch: bool) -> None:
    """Scratch estimado × espaço livre da pasta do pacote (``df -Pk``).

    Sem ``POLYCALC_SCRATCH`` o ORCA escreve os temporários na pasta da etapa: espaço livre menor que a estimativa
    bloqueia, menor que ``FREE_MARGIN`` vezes ela avisa. Com ``POLYCALC_SCRATCH`` (``node_scratch``) os temporários vão
    para o disco do nó, que o run.sh confere na hora; aqui só avisa, porque a pasta da etapa é o plano B. A estimativa
    é um piso (só os termos N×N, ver :mod:`.scratch`): abaixo dela bloqueia com segurança, acima dela não prova nada."""
    known = [e for e in estimates if e.mb is not None]
    missing = [e for e in estimates if e.mb is None]
    if missing:
        listed = "; ".join(f"{e.source} ({e.reason})" for e in missing[:3])
        more = f" e mais {len(missing) - 3}" if len(missing) > 3 else ""
        which = "desse input" if len(missing) == 1 else "desses inputs"
        report.warnings.append(f"Scratch (disco temporário) não estimado: {listed}{more}; o espaço em disco {which} "
                               "não foi conferido.")
    if not known:
        return
    peak = max(known, key=lambda e: e.mb or 0.0)
    free = scratch_mod.parse_df_free_mb(free_text) if free_text else None
    report.scratch = {"estimativa_mb": peak.mb, "arquivo": peak.source, "base": peak.basis,
                      "funcoes_de_base": peak.n_basis, "atomos": peak.n_atoms, "pasta": free_path, "livre_mb": free,
                      "disco_do_no": node_scratch}
    mb = peak.mb
    if mb is None:
        return
    # sem artigo: cada frase põe o seu ("os", "dos")
    need = (f"{_fmt_mb(mb)} de scratch (disco temporário) estimados para o {peak.source} ({peak.n_basis} funções de "
            f"base em {peak.basis})")
    if free is None:
        report.warnings.append(f"Espaço livre da pasta do pacote não conferido; confira à mão que há pelo menos os "
                               f"{need}.")
    elif free < mb and not node_scratch:
        report.errors.append(f"Espaço livre em {free_path} ({_fmt_mb(free)}) menor que os {need}. Libere espaço, "
                             "escolha outra pasta remota com mais disco ou ponha POLYCALC_SCRATCH (disco local do nó) "
                             "no perfil. Se a estimativa parecer alta demais, ajuste fator_scratch no "
                             "checagem_envio.json.")
    elif free < mb:
        report.warnings.append(f"Espaço livre em {free_path} ({_fmt_mb(free)}) menor que os {need}; se o disco do nó "
                               "também não couber, o ORCA não tem onde escrever os temporários.")
    elif free < scratch_mod.FREE_MARGIN * mb:
        report.warnings.append(f"Espaço livre em {free_path} ({_fmt_mb(free)}) é menos que o dobro dos {need}; a "
                               "estimativa é um piso (não conta as integrais RI do TD-DFT e da Hessiana), então o "
                               "espaço pode não bastar.")


def check_package(root: Path, scheduler: str, *, node_text: str | None, config: LocalConfig,
                  free_text: str | None = None, free_path: str | None = None,
                  node_scratch: bool = False) -> SizingReport:
    """Checagem de um pacote do PolyCalc antes de ``qsub``/``sbatch``/``nohup``.

    Coerência input × script de fila sempre; memória × RAM e nós down/excluídos quando o estado dos nós veio
    (``node_text``). Sem estado dos nós (comando indisponível no cluster) → só aviso. Com ``free_text`` (saída de
    ``df -Pk`` da pasta do pacote), confere o scratch estimado de cada input do ORCA (:func:`check_scratch`) e grava a
    estimativa ao lado do input para o run.sh conferir o disco do nó."""
    report = _check_package(root, scheduler, node_text=node_text, config=config)
    inps = [Path(root) / i["arquivo"] for i in report.inputs if i.get("arquivo")]
    estimates = scratch_mod.package_estimates(Path(root), inps, factor=config.scratch_factor)
    scratch_mod.write_estimates(Path(root), estimates)
    check_scratch(report, estimates, free_text=free_text, free_path=free_path, node_scratch=node_scratch)
    return report


def _check_package(root: Path, scheduler: str, *, node_text: str | None, config: LocalConfig) -> SizingReport:
    jobs = package_jobs(root)
    queue = None
    if scheduler in ("pbs", "slurm"):
        script = Path(root) / f"submit_{scheduler}.sh"
        if script.is_symlink():
            raise ServiceError(f"{script.name} não pode ser um link simbólico.")
        if script.is_file():
            if script.stat().st_size > INPUT_MAX_BYTES:
                raise ServiceError(f"{script.name} grande demais (máx. {INPUT_MAX_BYTES // (1024 * 1024)} MB).")
            queue = parse_queue_script(script.read_text(encoding="utf-8", errors="replace"), script.name)
    nodes = None
    if node_text and node_text.strip():
        fmt = {"pbs": "pbsnodes", "slurm": "sinfo"}.get(scheduler, "free")
        try:
            nodes = parse_node_states(node_text, fmt)
        except ServiceError:
            nodes = None
    if not jobs:  # só xtb/sTDA: não há %pal/%maxcore, mas estado dos nós e lista de exclusão continuam valendo
        report = SizingReport(limit=validate_limit(config.limit),
                              overhead_mb_per_proc=validate_overhead(config.overhead_mb_per_proc))
        if queue is not None:
            report.queue = _queue_dict(queue)
        report.warnings.append("Pacote sem input do ORCA: checagem de memória não se aplica.")
        if nodes:
            _evaluate_nodes(report, nodes, total=None, need_cores=queue.slots if queue else None,
                            excluded=config.excluded, limit=report.limit, check_ram=False)
        elif node_text and node_text.strip():
            report.warnings.append("Saída do estado dos nós ilegível: estado dos nós não conferido.")
        return report
    report = evaluate(jobs, queue=queue, nodes=nodes or None, excluded=config.excluded, limit=config.limit,
                      overhead_mb_per_proc=config.overhead_mb_per_proc, require_node_info=False)
    if nodes is None and node_text:
        report.warnings.append("Saída do estado dos nós ilegível: memória não comparada com a RAM do nó.")
    return report
