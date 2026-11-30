"""Guarda de valência: acha átomos subcoordenados num XYZ, só pela geometria.

Existe por causa de um erro real. Os geradores de XYZ antigos trocavam ``[*:1]``/``[*:2]`` por átomos marcadores
e os descartavam sem pôr H no lugar: todo oligômero saía com dois carbonos terminais de valência livre. Faltavam
*dois* H, o número de elétrons continuava par, e os programas quânticos rodavam sem reclamar.

De propósito, a guarda não usa a biblioteca de quimioinformática nem o grafo da molécula: ela olha só as
coordenadas, do jeito que o programa quântico vai recebê-las. Dois átomos são vizinhos quando a distância é menor
que ``BOND_FACTOR`` vezes a soma dos raios covalentes.

Limite conhecido: carbono sp (alquino, nitrila) tem 2 vizinhos e nitrogênio de nitrila tem 1, então seriam
acusados. Polímeros com ligação tripla ficam fora desta checagem.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

BOND_FACTOR = 1.2
# Mínimo de vizinhos para o átomo não estar com valência livre.
MIN_NEIGHBORS = {"C": 3, "N": 2, "O": 1, "S": 1}
# Raios covalentes em Å (Cordero et al., Dalton Trans. 2008, 2832); carbono sp3.
COVALENT_RADII = {"H": 0.31, "B": 0.84, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57, "Si": 1.11, "P": 1.07, "S": 1.05,
                  "Cl": 1.02, "Ge": 1.20, "As": 1.19, "Se": 1.20, "Br": 1.20, "Sn": 1.39, "Te": 1.38, "I": 1.39}
ATOMIC_NUMBERS = {"H": 1, "B": 5, "C": 6, "N": 7, "O": 8, "F": 9, "Si": 14, "P": 15, "S": 16, "Cl": 17, "Ge": 32,
                  "As": 33, "Se": 34, "Br": 35, "Sn": 50, "Te": 52, "I": 53}
UNKNOWN_RADIUS = 1.5  # elemento fora da tabela: raio generoso, para nunca acusar um vizinho dele por engano
# Símbolos que só aparecem como marcador de ponto de conexão (o construtor por unidades usa Fr e Cs).
MARKERS = {"Fr", "Cs", "*", "Du"}


class ValenceError(RuntimeError):
    """A geometria tem átomo com valência livre e não pode seguir para o cálculo."""


@dataclass
class ValenceReport:
    formula: str
    n_atoms: int
    n_electrons: int | None  # para carga 0; ``None`` se houver elemento fora da tabela
    even_electrons: bool | None
    undercoordinated: list[dict] = field(default_factory=list)  # {"index" (a partir de 1), "symbol", "neighbors", "minimum"}
    unknown_elements: list[str] = field(default_factory=list)
    markers: list[dict] = field(default_factory=list)  # marcador de conexão esquecido: {"index", "symbol"}

    @property
    def ok(self) -> bool:
        return not self.undercoordinated and not self.markers

    def as_dict(self) -> dict:
        return {"ok": self.ok, **asdict(self)}

    def message(self) -> str:
        if self.ok:
            return f"{self.formula}: nenhum átomo com valência livre."
        parts = []
        if self.undercoordinated:
            atoms = ", ".join(f"{a['symbol']}{a['index']} ({a['neighbors']} vizinho(s), mínimo {a['minimum']})"
                              for a in self.undercoordinated)
            parts.append(f"{atoms}. Faltam átomos (em geral os H das pontas da cadeia) ou há ligações rompidas.")
        if self.markers:
            atoms = ", ".join(f"{a['symbol']}{a['index']}" for a in self.markers)
            parts.append(f"marcador de ponto de conexão no lugar de um átomo real: {atoms}.")
        return f"Geometria com valência livre ({self.formula}, {self.n_atoms} átomos): " + " Também há ".join(parts)


def _hill(counts: Counter) -> str:
    order = (["C"] + (["H"] if "H" in counts else []) + sorted(s for s in counts if s not in ("C", "H"))
             if "C" in counts else sorted(counts))
    return "".join(s + (str(counts[s]) if counts[s] > 1 else "") for s in order)


def _read(xyz: str) -> tuple[list[str], np.ndarray]:
    lines = xyz.splitlines()
    try:
        n = int(lines[0].split()[0])
        rows = [line.split() for line in lines[2:2 + n]]
        symbols = [r[0].capitalize() for r in rows]
        coords = np.array([[float(v) for v in r[1:4]] for r in rows], dtype=float)
    except (IndexError, ValueError) as exc:
        raise ValueError("Bloco XYZ inválido.") from exc
    if n < 1 or len(symbols) != n or coords.shape != (n, 3):
        raise ValueError("Bloco XYZ inválido: número de átomos não confere.")
    return symbols, coords


def check_valence(xyz: str, factor: float = BOND_FACTOR) -> ValenceReport:
    """Fórmula, paridade dos elétrons (carga 0) e átomos com menos vizinhos que o mínimo."""
    symbols, coords = _read(xyz)
    radii = np.array([COVALENT_RADII.get(s, UNKNOWN_RADIUS) for s in symbols])
    distance = np.linalg.norm(coords[:, None, :] - coords[None, :, :], axis=-1)
    bonded = distance < factor * (radii[:, None] + radii[None, :])
    np.fill_diagonal(bonded, False)
    neighbors = bonded.sum(axis=1)
    under = [{"index": i + 1, "symbol": s, "neighbors": int(neighbors[i]), "minimum": MIN_NEIGHBORS[s]}
             for i, s in enumerate(symbols) if s in MIN_NEIGHBORS and neighbors[i] < MIN_NEIGHBORS[s]]
    markers = [{"index": i + 1, "symbol": s} for i, s in enumerate(symbols) if s in MARKERS]
    unknown = sorted({s for s in symbols if s not in ATOMIC_NUMBERS})
    electrons = None if unknown else sum(ATOMIC_NUMBERS[s] for s in symbols)
    return ValenceReport(formula=_hill(Counter(symbols)), n_atoms=len(symbols), n_electrons=electrons,
                         even_electrons=None if electrons is None else electrons % 2 == 0,
                         undercoordinated=under, unknown_elements=unknown, markers=markers)


def assert_valence(xyz: str, label: str = "") -> ValenceReport:
    """Como ``check_valence``, mas levanta ``ValenceError`` dizendo qual átomo falhou."""
    report = check_valence(xyz)
    if not report.ok:
        raise ValenceError((f"{label}: " if label else "") + report.message())
    return report


def valence_report_for_file(path: str | Path) -> ValenceReport | None:
    """Relatório de um arquivo XYZ; ``None`` se o arquivo não existe ou não é um XYZ legível."""
    try:
        return check_valence(Path(path).read_text(errors="replace"))
    except (OSError, ValueError):
        return None


def valence_warnings(path: str | Path) -> list[str]:
    """Avisos para a importação: lista vazia se a geometria está íntegra ou não pôde ser lida (nunca bloqueia)."""
    report = valence_report_for_file(path)
    if report is None or report.ok:
        return []
    return [f"{Path(path).name}: {report.message()} Os resultados deste cálculo podem ser de um birradical; "
            "confira antes de usar."]
