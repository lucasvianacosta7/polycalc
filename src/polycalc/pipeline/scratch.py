"""Estimativa do disco temporário (scratch) do ORCA e conferência do espaço livre antes do envio.

A estimativa é um **piso grosseiro**, sem calibração: conta só as matrizes N×N, pelo tamanho da base. O número de
funções de base N vem da geometria inicial
do pacote e da tabela pública ``catalogs/funcoes_de_base.json`` (Basis Set Exchange, harmônicas esféricas, que é o que
o ORCA usa). Uma matriz N×N em dupla precisão ocupa ``8·N²`` bytes. O scratch é contado em matrizes:

- SCF: ``SCF_MATRICES`` matrizes (orbitais, densidades, Fock e temporários do SCF direto);
- frequências analíticas (``Freq``): mais ``FREQ_MATRICES_PER_COORD`` matrizes por coordenada nuclear (3 por átomo),
  das respostas do CP-SCF. ``NumFreq`` repete o SCF e não soma nada;
- TD-DFT/CIS (Davidson): mais ``TDDFT_MATRICES_PER_ROOT`` matrizes por raiz (o dobro de raízes com
  ``triplets true``, que calcula singletos e tripletos). Cada vetor tem ``ocupados × virtuais`` ≤ N²/4 números, e o
  espaço do Davidson guarda vários vetores e seus produtos por raiz.

Fica de fora o que cresce mais rápido que N²: com RI (o ``RIJCOSX`` padrão), o TD-DFT e a Hessiana analítica guardam
integrais de 3 índices (ia|P), que crescem com ocupados × virtuais × base auxiliar (≈ N³) e, num oligômero grande,
podem passar dos termos N×N por várias ordens de grandeza. Também não entram os arquivos por processo paralelo.
Então a estimativa só garante o mínimo: espaço livre abaixo dela bloqueia com segurança, mas espaço acima dela não
prova que o cálculo cabe.

O ``fator_scratch`` de ``checagem_envio.json`` (local, fora do git) multiplica a estimativa para o laboratório
calibrar com as próprias saídas. Base sem tabela (métodos compostos como os "-3c", base fora do catálogo) ou elemento
fora da tabela: sem estimativa, com aviso.
"""

from __future__ import annotations

import functools
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

from ..chem.vibmode import SYMBOLS

CATALOG = Path(__file__).with_name("catalogs") / "funcoes_de_base.json"
ESTIMATE_FILE = ".polycalc_scratch_mb"  # ao lado do .inp: o run.sh confere o disco do nó antes de usá-lo

SCF_MATRICES = 10
FREQ_MATRICES_PER_COORD = 3
TDDFT_MATRICES_PER_ROOT = 10
DEFAULT_FACTOR = 1.0
FREE_MARGIN = 2.0  # menos que o dobro da estimativa livre: aviso (a estimativa é um piso)
XYZ_MAX_BYTES = 2 * 1024 * 1024

# Só ``[ \t]`` como espaço: ``\s`` atravessaria linhas e deixaria a busca quadrática em input com muitas linhas vazias.
_BANG = re.compile(r"^[ \t]*!(.*)$", re.MULTILINE)
_NROOTS = re.compile(r"^[ \t]*nroots[ \t]+(\d{1,6})\b", re.IGNORECASE | re.MULTILINE)
_TRIPLETS = re.compile(r"^[ \t]*triplets[ \t]+true\b", re.IGNORECASE | re.MULTILINE)
_TDDFT_START = re.compile(r"[ \t]*%(?:tddft|cis)\b(.*)$", re.IGNORECASE)
_SIMPLIFIED = re.compile(r"^[ \t]*mode[ \t]+s?(tda|tddft)\b", re.IGNORECASE | re.MULTILINE)
_XYZFILE = re.compile(r"^[ \t]*\*[ \t]*xyzfile[ \t]+-?\d+[ \t]+\d+[ \t]+(\S+)[ \t]*$", re.IGNORECASE | re.MULTILINE)


@functools.lru_cache(maxsize=1)
def basis_table() -> dict[str, dict[str, int]]:
    """Base (nome em minúsculas) → funções contraídas por elemento."""
    doc = json.loads(CATALOG.read_text(encoding="utf-8"))
    return {name.lower(): counts for name, counts in doc["bases"].items()}


def basis_in_keywords(text: str) -> str | None:
    """A base da linha ``!`` do input (a última reconhecida na tabela), ou ``None``."""
    table = basis_table()
    found = None
    for line in _BANG.findall(text):
        for word in line.split():
            if word.lower() in table:
                found = word
    return found


def count_basis_functions(elements: list[str], basis: str) -> int | None:
    """Soma das funções de base dos átomos; ``None`` se a base ou algum elemento não está na tabela."""
    counts = basis_table().get(basis.lower())
    if counts is None:
        return None
    total = 0
    for symbol in elements:
        n = counts.get(symbol)
        if n is None:
            return None
        total += n
    return total


def read_xyz_elements(path: Path) -> list[str] | None:
    """Símbolos de um .xyz (1ª linha = número de átomos). Arquivo ausente, link, grande demais ou malformado → None."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > XYZ_MAX_BYTES:
        return None
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        n = int(lines[0].split()[0])
    except (IndexError, ValueError):
        return None
    atoms = lines[2:2 + n]
    if n <= 0 or len(atoms) < n:
        return None
    out = []
    for line in atoms:
        parts = line.split()
        symbol = parts[0].capitalize() if parts else ""
        if symbol not in SYMBOLS:
            return None
        out.append(symbol)
    return out


@dataclass(frozen=True)
class ScratchEstimate:
    source: str
    basis: str | None
    n_atoms: int | None
    n_basis: int | None
    mb: float | None
    reason: str = ""  # por que não estimou


def tddft_block(text: str) -> str | None:
    """Corpo do 1º bloco ``%tddft``/``%cis``: da linha de abertura até a próxima linha ``end`` (ou ``end`` no fim da
    própria linha de abertura, como em ``%tddft nroots 8 end``). Lido linha a linha, em tempo linear; ``None`` sem
    bloco."""
    lines = iter(text.splitlines())
    for line in lines:
        start = _TDDFT_START.match(line)
        if start is None:
            continue
        first = start.group(1).split()
        if first and first[-1].lower() == "end":
            return " ".join(first[:-1])
        body = [start.group(1)]
        for inner in lines:
            words = inner.split()
            if words and words[0].lower() == "end":
                break
            body.append(inner)
        return "\n".join(body)
    return None


def matrices(text: str, n_atoms: int) -> int:
    """Quantas matrizes N×N o cálculo do input guarda no scratch (ver o docstring do módulo)."""
    words = {w.lower() for line in _BANG.findall(text) for w in line.split()}
    total = SCF_MATRICES
    if words & {"freq", "anfreq"}:
        total += FREQ_MATRICES_PER_COORD * 3 * n_atoms
    block = tddft_block(text)
    if block is not None and not _SIMPLIFIED.search(block):
        roots = _NROOTS.search(block)
        n_roots = int(roots.group(1)) if roots else 1
        if _TRIPLETS.search(block):
            n_roots *= 2  # singletos e tripletos
        total += TDDFT_MATRICES_PER_ROOT * n_roots
    return total


def estimate_input(inp: Path, rel: str, *, factor: float = DEFAULT_FACTOR) -> ScratchEstimate:
    """Estimativa para um .inp do pacote. A geometria é a do ``* xyzfile`` na pasta do input ou, como no run.sh (que a
    copia da etapa anterior na hora), a geometria inicial do oligômero em ``../00_ff/geom.xyz``."""
    text = inp.read_text(encoding="utf-8", errors="replace")
    basis = basis_in_keywords(text)
    if basis is None:
        return ScratchEstimate(rel, None, None, None, None, "base sem tabela de funções")
    xyz = _XYZFILE.search(text)
    name = Path(xyz.group(1)).name if xyz else "geom.xyz"
    elements = read_xyz_elements(inp.parent / name)
    if elements is None:
        elements = read_xyz_elements(inp.parent.parent / "00_ff" / "geom.xyz")
    if elements is None:
        return ScratchEstimate(rel, basis, None, None, None, "geometria inicial não encontrada")
    n_bf = count_basis_functions(elements, basis)
    if n_bf is None:
        return ScratchEstimate(rel, basis, len(elements), None, None, f"elemento fora da tabela da base {basis}")
    mb = factor * matrices(text, len(elements)) * 8.0 * n_bf**2 / 2**20
    return ScratchEstimate(rel, basis, len(elements), n_bf, mb)


def package_estimates(root: Path, inputs: list[Path], *, factor: float = DEFAULT_FACTOR) -> list[ScratchEstimate]:
    return [estimate_input(p, p.relative_to(root).as_posix(), factor=factor) for p in inputs]


def write_estimates(root: Path, estimates: list[ScratchEstimate]) -> None:
    """Grava a estimativa (MB, inteiro arredondado para cima) ao lado de cada .inp, para o run.sh conferir o disco
    do nó antes de usar o ``POLYCALC_SCRATCH``. Sem estimativa, apaga um arquivo antigo. Grava num arquivo novo e troca
    pelo nome: nunca escreve através de um link (simbólico ou físico) que esteja no lugar."""
    for est in estimates:
        target = Path(root) / Path(est.source).parent / ESTIMATE_FILE
        if est.mb is None:
            target.unlink(missing_ok=True)
            continue
        tmp = target.with_name(f".{target.name}.tmp")
        tmp.unlink(missing_ok=True)
        with open(tmp, "x", encoding="utf-8") as fh:
            fh.write(f"{math.ceil(est.mb)}\n")
        os.replace(tmp, target)


def free_space_command(path: str) -> str:
    """Espaço livre (KB) da pasta, ou da primeira pasta acima dela que existe (o pacote ainda não foi enviado)."""
    import shlex

    return (f"d={shlex.quote(path)}; while [ ! -d \"$d\" ] && [ \"$d\" != / ]; do d=$(dirname -- \"$d\"); done; "
            "df -Pk -- \"$d\"")


def parse_df_free_mb(text: str) -> float | None:
    """MB livres na saída de ``df -Pk`` (coluna "Available" da última linha); ilegível → None."""
    lines = [line for line in (text or "").splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    parts = lines[-1].split()
    if len(parts) < 6 or not parts[3].isdigit():
        return None
    return int(parts[3]) / 1024
