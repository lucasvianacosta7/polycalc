"""Estágio 7 do pipeline de produção: espectro alargado em energia, descritores, sobreposição com LED, extrapolação em n
e calibração contra o UV-vis (diretrizes de 30/11/2026).

- Espectro: soma de gaussianas em energia, A(E) = Σ f·exp[−(E − Eᵢ)²/2σ²], FWHM = 2√(2 ln 2)·σ, uma largura só para
  todos os polímeros e métodos (padrão 0,40 eV).
- Descritores da banda de menor energia: máximo, início (10% do máximo no lado vermelho), largura a meia altura e
  área entre 380 e 780 nm do espectro normalizado ao máximo. Ao lado, o S₁ (estado de menor energia), a lista dos
  máximos locais e a bandeira de bandas empatadas: dois máximos de altura parecida (a segunda maior ≥ limiar × a maior),
  quando o máximo global pode trocar de banda entre tamanhos (o máximo da banda de menor energia segue a regra dos 10%).
  Uma subida que só termina na borda da grade (estado acima de 7 eV) não é máximo: as alturas são relativas ao maior
  máximo local interno.
- Distância ao S₁ (pedido 1621): todo máximo da curva alargada (o da banda de menor energia, o global e, com janela, o
  da janela), em toda linha de toda série (polímero, variante, protocolo/geometria, tamanho), sai com (máximo − S₁) e
  uma bandeira |máximo − S₁| > limite. O limite não tem padrão: vem da opção ou do pacote de padrões local
  (``spectral_flags.s1_distance_limit_eV``); sem ele, a distância sai e a bandeira fica vazia.
- Janela (opcional, sem padrão): o máximo do espectro alargado dentro de uma faixa de energia escolhida por quem usa,
  a transição dominante na mesma faixa (maior força do oscilador ali, não entre todas as raízes), a diferença entre o
  máximo e o S₁ e, se houver limite, a bandeira de máximo longe do S₁ (``far_from_s1``). A janela é uma só para o espectro e para os
  estados (``in_window``). Também a razão entre o 2º e o 1º máximo local dentro da janela (quase empate) e, entre
  tamanhos vizinhos da mesma série, a variação de (máximo da janela − S₁), com bandeira de troca de banda acima de um
  limiar escolhido por quem usa.
- LED: Φ(λ) = E_λ(λ)·λ/(hc) (irradiância espectral → fluxo de fótons) e J = ∫a(λ)Φ(λ)dλ / ∫Φ(λ)dλ, com a(λ) o espectro
  normalizado ao máximo. A escala da irradiância cancela; se o arquivo já for fluxo de fótons, use ``photon_flux``.
- Extrapolação: reta em 1/n para n ≥ n_min e, ao lado, uma forma que satura, E(n) = E∞ + A·exp(−(n − 1)/n₀). A diferença
  entre os dois limites é a incerteza da extrapolação. n₀ no limite da grade: E∞ da forma que satura "não determinado";
  erro-padrão pela pseudo-inversa só com a matriz bem condicionada.
- Calibração: E_exp = a + b·E_calc, com leave-one-out (um polímero de cada vez fora) e intervalo de 95% por bootstrap.

Só cálculo: nada aqui grava no banco.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from ..constants import HC_EV_NM
from ..files import spreadsheet_rows, write_spreadsheet_header
from . import provenance as PROV

VIS = (380.0, 780.0)
DEFAULT_FWHM_EV = 0.40
DEFAULT_TIE_RATIO = 0.90   # bandas empatadas: a segunda maior altura chega a 90% da maior


# --------------------------------------------------------------------------- #
# Espectro e descritores
# --------------------------------------------------------------------------- #

def _integrate(y: np.ndarray, x: np.ndarray) -> float:
    """Regra do trapézio (independe da versão do NumPy)."""
    y, x = np.asarray(y, dtype=float), np.asarray(x, dtype=float)
    return float(np.sum((y[1:] + y[:-1]) * np.diff(x)) / 2.0)


def broaden_energy(states: list[dict], fwhm_eV: float = DEFAULT_FWHM_EV, e_min: float = 0.5, e_max: float = 7.0,
                   step: float = 0.002) -> tuple[np.ndarray, np.ndarray]:
    if fwhm_eV <= 0:
        raise ValueError("A largura (FWHM) precisa ser positiva.")
    grid = np.arange(e_min, e_max + step / 2, step)
    sigma = fwhm_eV / (2 * math.sqrt(2 * math.log(2)))
    spectrum = np.zeros_like(grid)
    for st in states:
        e, f = st.get("energy_eV"), st.get("oscillator_strength")
        if e is None or f is None or not math.isfinite(e) or f < 0:
            continue
        spectrum += f * np.exp(-0.5 * ((grid - e) / sigma) ** 2)
    return grid, spectrum


def _crossing(x: np.ndarray, y: np.ndarray, level: float, start: int, direction: int) -> float | None:
    """Primeiro ponto, a partir de ``start`` e andando em ``direction``, onde y cruza ``level`` (interpolação linear)."""
    i = start
    while 0 <= i + direction < len(y):
        j = i + direction
        if (y[i] - level) * (y[j] - level) <= 0 and y[i] != y[j]:
            return float(x[i] + (level - y[i]) * (x[j] - x[i]) / (y[j] - y[i]))
        i = j
    return None


def _check_tie_ratio(tie_ratio: float) -> None:
    if isinstance(tie_ratio, bool) or not (isinstance(tie_ratio, (int, float)) and math.isfinite(tie_ratio)
                                           and 0 < tie_ratio <= 1):
        raise ValueError("O limiar de bandas empatadas precisa estar entre 0 (exclusive) e 1.")


def band_descriptors(energy: np.ndarray, spectrum: np.ndarray, min_rel_height: float = 0.10,
                     tie_ratio: float = DEFAULT_TIE_RATIO) -> dict:
    """Banda de menor energia: o primeiro máximo local (do vermelho para o azul) com ao menos 10% do maior máximo local.

    Só contam máximos internos: se o espectro ainda sobe na borda da grade (um estado acima de ``e_max``), aquele ponto
    não é um máximo, e alturas e ``global_max_eV`` são relativos ao maior máximo local interno. Também a lista dos
    máximos locais (energia e altura relativa ao maior, do vermelho para o azul) e ``tied_bands``: a segunda maior altura
    chega a ``tie_ratio`` × a maior, e o máximo global (``global_max_eV``) pode trocar de banda entre tamanhos; o
    máximo da banda de menor energia (``band_max_eV``) segue a regra dos 10%."""
    _check_tie_ratio(tie_ratio)
    out: dict = {k: None for k in ("band_max_eV", "band_max_nm", "band_height", "onset_eV", "onset_nm", "band_fwhm_eV",
                                   "area_vis_norm", "global_max_eV", "n_local_maxima", "local_maxima", "tied_bands")}
    if spectrum.max() <= 0:
        return out
    internal = [i for i in range(1, len(spectrum) - 1) if spectrum[i] >= spectrum[i - 1] and spectrum[i] > spectrum[i + 1]]
    top = max((float(spectrum[i]) for i in internal), default=0.0)
    peaks = [i for i in internal if spectrum[i] >= min_rel_height * top]
    heights = sorted((float(spectrum[i]) for i in peaks), reverse=True)
    out.update(n_local_maxima=len(peaks),
               local_maxima="; ".join(f"{float(energy[i]):.3f} eV ({float(spectrum[i]) / top:.2f})" for i in peaks),
               tied_bands=len(heights) >= 2 and heights[1] >= tie_ratio * heights[0])
    if not peaks:
        return out
    out["global_max_eV"] = float(energy[max(peaks, key=lambda i: float(spectrum[i]))])
    k = peaks[0]
    e_max, height = float(energy[k]), float(spectrum[k])
    onset = _crossing(energy, spectrum, 0.10 * height, k, -1)
    left, right = _crossing(energy, spectrum, 0.5 * height, k, -1), _crossing(energy, spectrum, 0.5 * height, k, +1)
    out.update(band_max_eV=e_max, band_max_nm=HC_EV_NM / e_max, band_height=height, onset_eV=onset,
               onset_nm=None if not onset else HC_EV_NM / onset,
               band_fwhm_eV=None if left is None or right is None else right - left)
    lam, a = to_wavelength(energy, spectrum, np.arange(VIS[0], VIS[1] + 0.5, 1.0))
    out["area_vis_norm"] = float(_integrate(a, lam))
    return out


def to_wavelength(energy: np.ndarray, spectrum: np.ndarray, grid_nm: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Troca o eixo para λ = hc/E e reamostra na grade pedida; normaliza ao máximo do espectro inteiro."""
    top = spectrum.max()
    if top <= 0:
        return grid_nm, np.zeros_like(grid_nm, dtype=float)
    e_of = HC_EV_NM / np.asarray(grid_nm, dtype=float)
    order = np.argsort(energy)
    values = np.interp(e_of, energy[order], spectrum[order], left=0.0, right=0.0)
    return np.asarray(grid_nm, dtype=float), values / top


# --------------------------------------------------------------------------- #
# LED e AM1.5G
# --------------------------------------------------------------------------- #

def _split(line: str) -> list[str]:
    if ";" in line:
        return line.split(";")
    if "\t" in line:
        return line.split("\t")
    if "," in line and "." in line:
        return line.split(",")
    if "," in line and " " in line:
        return line.split()  # espaço separa, vírgula é decimal
    if "," in line:
        return line.split(",")
    return line.split()


def read_spectrum_csv(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    """Duas colunas (λ em nm, valor). Aceita cabeçalho, comentário com #, vírgula decimal e separador ; , tab ou espaço."""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = _split(line)
        try:
            lam, val = (float(p.strip().replace(",", ".")) for p in parts[:2])
        except ValueError:
            continue
        rows.append((lam, val))
    if len(rows) < 3:
        raise ValueError(f"{Path(path).name}: menos de 3 linhas numéricas (λ, valor).")
    arr = np.array(sorted(rows))
    return arr[:, 0], arr[:, 1]


def overlap_J(energy: np.ndarray, spectrum: np.ndarray, source_nm: np.ndarray, source_values: np.ndarray,
              kind: str = "irradiance") -> float | None:
    """Fração dos fótons da fonte que cai na banda: J = ∫a·Φ dλ / ∫Φ dλ (0 a 1)."""
    lam = np.asarray(source_nm, dtype=float)
    phi = np.asarray(source_values, dtype=float) * (lam if kind == "irradiance" else 1.0)  # hc cancela na razão
    if not np.any(phi > 0):
        return None
    _, a = to_wavelength(energy, spectrum, lam)
    return float(_integrate(a * phi, lam) / _integrate(phi, lam))


# --------------------------------------------------------------------------- #
# Extrapolação em n
# --------------------------------------------------------------------------- #

# Grade de n₀ da forma que satura e teto do número de condição da matriz de projeto (pedido 0320, item 11). Com n₀ no
# limite da grade, o mínimo do ajuste não foi achado (a série não satura dentro da grade): E∞ sai "não determinado".
# Acima do teto, as colunas são quase iguais e o erro-padrão não tem sentido: sai None, nunca um "±" pequeno.
N0_GRID = np.geomspace(0.2, 30.0, 400)
COND_MAX = 1e8


def _lstsq(basis: np.ndarray, y: np.ndarray, extra_dof: int = 0
           ) -> tuple[np.ndarray, np.ndarray, list[float] | None]:
    """Coeficientes pela pseudo-inversa e erro-padrão de cada um, s²·(XᵀX)⁺ com s² = RSS/(m − p − ``extra_dof``); erro
    None sem grau de liberdade sobrando ou com a matriz mal condicionada (número de condição acima de ``COND_MAX``).
    ``extra_dof``: parâmetros ajustados fora da matriz (o n₀ escolhido na grade conta 1)."""
    coef = np.linalg.pinv(basis) @ y
    res = y - basis @ coef
    m, p = basis.shape
    p += extra_dof
    cond = float(np.linalg.cond(basis))
    if m <= p or not math.isfinite(cond) or cond > COND_MAX:
        return coef, res, None
    cov = float(res @ res) / (m - p) * np.linalg.pinv(basis.T @ basis)
    return coef, res, [math.sqrt(max(float(v), 0.0)) for v in np.diag(cov)]


def _br(v: float) -> str:
    """Número para texto lido por gente: vírgula decimal ("0,2")."""
    return f"{v:g}".replace(".", ",")


def extrapolate(ns: list[int], ys: list[float], n_min_linear: int = 5) -> dict:
    """Reta em 1/n (n ≥ ``n_min_linear``) e forma que satura, E(n) = E∞ + A·exp(−(n − 1)/n₀), com n₀ na grade.

    ``*_inf_fit_error``: erro do ajuste, o erro-padrão de E∞ pela pseudo-inversa; na forma que satura, com n₀ fixo no
    melhor valor da grade, que conta como parâmetro (s² = RSS/(m − 3); erro só com m ≥ 4). Não é a incerteza do limite (essa é a diferença entre as formas). n₀ no limite da grade:
    ``saturating_inf`` None e ``saturating_note`` com o motivo.
    """
    pts = sorted((int(n), float(y)) for n, y in zip(ns, ys) if y is not None and math.isfinite(y))
    out: dict = {"n_points": len(pts), "linear_inf": None, "linear_inf_fit_error": None, "linear_r2": None, "linear_n": 0,
                 "saturating_inf": None, "saturating_inf_fit_error": None, "saturating_n0": None, "saturating_rmse": None,
                 "saturating_note": None, "difference": None, "n_max_value": None}
    if not pts:
        return out
    out["n_max_value"] = pts[-1][1]
    lin = [(n, y) for n, y in pts if n >= n_min_linear]
    if len(lin) >= 3:
        x = np.array([1.0 / n for n, _ in lin])
        y = np.array([v for _, v in lin])
        coef, res, se = _lstsq(np.column_stack([np.ones_like(x), x]), y)
        tot = float(np.sum((y - y.mean()) ** 2))
        out.update(linear_inf=float(coef[0]), linear_inf_fit_error=None if se is None else se[0],
                   linear_r2=1.0 - float(res @ res) / tot if tot > 0 else 1.0, linear_n=len(lin))
    if len(pts) >= 3:
        n = np.array([p[0] for p in pts], dtype=float)
        y = np.array([p[1] for p in pts])
        best: tuple[float, float, int, list[float] | None] | None = None
        with np.errstate(over="ignore", invalid="ignore"):                       # entrada degenerada: sai None, sem aviso
            for k, n0 in enumerate(N0_GRID):
                basis = np.column_stack([np.ones_like(n), np.exp(-(n - 1) / n0)])
                if not np.all(np.isfinite(basis)):                               # n fora da faixa: exp estoura
                    continue
                coef, res, se = _lstsq(basis, y, extra_dof=1)
                rmse = float(np.sqrt(np.mean(res ** 2)))
                if math.isfinite(rmse) and (best is None or rmse < best[0]):
                    best = (rmse, float(coef[0]), k, se)
        if best is None:
            out["saturating_note"] = "não determinado: valores fora da faixa do ajuste"
            return out
        rmse, inf, k, se = best
        out.update(saturating_n0=float(N0_GRID[k]), saturating_rmse=rmse)
        if k == 0:
            out["saturating_note"] = (f"não determinado: n₀ abaixo de {_br(N0_GRID[0])}; a série só muda no primeiro n "
                                      "(já satura)")
        elif k == len(N0_GRID) - 1:
            out["saturating_note"] = (f"não determinado: n₀ acima de {_br(N0_GRID[-1])}; a série não satura nesse "
                                      "intervalo")
        else:
            out.update(saturating_inf=inf, saturating_inf_fit_error=None if se is None else se[0])
    if out["linear_inf"] is not None and out["saturating_inf"] is not None:
        out["difference"] = out["linear_inf"] - out["saturating_inf"]
    return out


# --------------------------------------------------------------------------- #
# Calibração contra o experimento
# --------------------------------------------------------------------------- #

def _spearman(x: np.ndarray, y: np.ndarray) -> float | None:
    if len(x) < 3:
        return None
    rx, ry = np.argsort(np.argsort(x)), np.argsort(np.argsort(y))
    if rx.std() == 0 or ry.std() == 0:
        return None
    return float(np.corrcoef(rx, ry)[0, 1])


def calibrate(x_calc: list[float], y_exp: list[float], n_boot: int = 2000, seed: int = 42) -> dict | None:
    """E_exp = a + b·E_calc. LOO: cada polímero previsto pela reta ajustada sem ele. Bootstrap: IC de 95% de a e b."""
    x, y = np.asarray(x_calc, dtype=float), np.asarray(y_exp, dtype=float)
    if len(x) < 4 or x.std() == 0:
        return None
    b, a = np.polyfit(x, y, 1)
    loo = []
    for i in range(len(x)):
        keep = np.arange(len(x)) != i
        bi, ai = np.polyfit(x[keep], y[keep], 1)
        loo.append(ai + bi * x[i])
    err = np.array(loo) - y
    rng = np.random.default_rng(seed)
    boots = []
    for _ in range(n_boot):
        idx = rng.integers(0, len(x), len(x))
        if np.unique(x[idx]).size < 2:
            continue
        bb, ab = np.polyfit(x[idx], y[idx], 1)
        boots.append((ab, bb))
    ci = np.percentile(np.array(boots), [2.5, 97.5], axis=0) if boots else None
    raw = x - y
    return {"n": int(len(x)), "a": float(a), "b": float(b),
            "a_ci95": None if ci is None else [float(ci[0][0]), float(ci[1][0])],
            "b_ci95": None if ci is None else [float(ci[0][1]), float(ci[1][1])],
            "loo_mae": float(np.mean(np.abs(err))), "loo_rmse": float(np.sqrt(np.mean(err ** 2))),
            "raw_mae": float(np.mean(np.abs(raw))), "raw_bias": float(np.mean(-raw)),
            "spearman": _spearman(x, y), "n_boot": len(boots)}


def write_csv(rows: list[dict], path: str | Path) -> Path:
    path = Path(path)
    keys: list[str] = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=keys or ["vazio"])
        write_spreadsheet_header(writer)
        writer.writerows(spreadsheet_rows(rows))  # nomes de estudo e de fonte vêm de fora: nada vira fórmula
    return path


# --------------------------------------------------------------------------- #
# Relatório do projeto (CLI: polycalc estagio7)
# --------------------------------------------------------------------------- #

def lowest_state(states: list[dict]) -> dict:
    """S₁: o estado de menor energia (eV, nm e força do oscilador), sejam quais forem as forças dos outros."""
    valid = [st for st in states if isinstance(st.get("energy_eV"), (int, float)) and math.isfinite(st["energy_eV"])
             and st["energy_eV"] > 0]
    if not valid:
        return {"s1_eV": None, "s1_nm": None, "s1_f": None}
    s1 = min(valid, key=lambda st: st["energy_eV"])
    f = s1.get("oscillator_strength")
    return {"s1_eV": float(s1["energy_eV"]), "s1_nm": HC_EV_NM / float(s1["energy_eV"]),
            "s1_f": float(f) if isinstance(f, (int, float)) and math.isfinite(f) else None}


def _finite(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_s1_limit(s1_limit_eV: float | None) -> None:
    """Limite da distância ao S₁: opcional, sem padrão; quando dado, um número em eV, zero ou maior."""
    if s1_limit_eV is not None and (not _finite(s1_limit_eV) or s1_limit_eV < 0):
        raise ValueError("O limite de distância ao S₁ precisa ser um número em eV, zero ou maior.")


def check_window(window_eV: tuple[float, float] | None, s1_limit_eV: float | None = None,
                 switch_limit_eV: float | None = None) -> None:
    """Janela em eV (mínimo < máximo, ambos positivos), limite da distância ao S₁ (≥ 0) e limiar de troca de banda entre
    tamanhos vizinhos (≥ 0). Todos são opcionais e não têm padrão: quem usa escolhe. O limite ao S₁ vale também sem
    janela (máximos da banda e global); o limiar de troca sem janela é recusado (não há o que comparar)."""
    if window_eV is not None:
        if len(window_eV) != 2 or not all(_finite(v) for v in window_eV) or not 0 < window_eV[0] < window_eV[1]:
            raise ValueError("A janela precisa de dois valores em eV, positivos, o primeiro menor que o segundo.")
    check_s1_limit(s1_limit_eV)
    if switch_limit_eV is not None:
        if window_eV is None:
            raise ValueError("O limiar de troca de banda (--limiar-troca-eV) só vale com uma janela (--janela-eV).")
        if not _finite(switch_limit_eV) or switch_limit_eV < 0:
            raise ValueError("O limiar de troca de banda precisa ser um número em eV, zero ou maior.")


# Cada máximo da curva alargada que ``band_descriptors`` devolve; o da janela tem as suas colunas (``WINDOW_KEYS``).
BROADENED_MAXIMA = ("band_max", "global_max")
S1_KEYS = ("s1_limit_eV", *(f"{m}_{k}" for m in BROADENED_MAXIMA for k in ("minus_s1_eV", "far_from_s1")))


def s1_distances(row: dict, s1_limit_eV: float | None = None) -> dict:
    """Para cada máximo da curva alargada (``band_max_eV``, ``global_max_eV``): ``<máximo>_minus_s1_eV`` = máximo − S₁
    e, só com ``s1_limit_eV``, ``<máximo>_far_from_s1`` = |máximo − S₁| > limite. Sem S₁ ou sem o máximo, os dois ficam
    vazios; sem limite, a distância sai e a bandeira fica vazia. ``s1_limit_eV`` vai junto, para a tabela dizer qual
    limite marcou."""
    check_s1_limit(s1_limit_eV)
    out: dict = {"s1_limit_eV": s1_limit_eV}
    s1 = row.get("s1_eV")
    for name in BROADENED_MAXIMA:
        peak = row.get(f"{name}_eV")
        diff = float(peak) - float(s1) if isinstance(peak, (int, float)) and isinstance(s1, (int, float)) \
            and _finite(peak) and _finite(s1) else None
        out[f"{name}_minus_s1_eV"] = diff
        out[f"{name}_far_from_s1"] = None if diff is None or s1_limit_eV is None else abs(diff) > s1_limit_eV
    return out


# Folga de arredondamento da borda: a grade (0,5 + k·0,002 eV) não cai exatamente em 2,4 etc.; sem ela, um estado em
# cima da borda entraria e o ponto da grade na mesma energia ficaria de fora. Muito menor que o passo da grade.
WINDOW_EDGE_TOL_EV = 1e-9


def in_window(values: np.ndarray, window_eV: tuple[float, float]) -> np.ndarray:
    """Única regra de pertencer à janela, usada no espectro alargado e nos estados: lo ≤ E ≤ hi, bordas incluídas, com a
    mesma folga de arredondamento (``WINDOW_EDGE_TOL_EV``) nos dois."""
    lo, hi = float(window_eV[0]), float(window_eV[1])
    values = np.asarray(values, dtype=float)
    return (values >= lo - WINDOW_EDGE_TOL_EV) & (values <= hi + WINDOW_EDGE_TOL_EV)


WINDOW_KEYS = ("window_lo_eV", "window_hi_eV", "window_max_eV", "window_max_nm", "window_max_at_edge", "dominant_state",
               "dominant_eV", "dominant_nm", "dominant_f", "window_max_minus_s1_eV", "far_from_s1", "window_n_maxima",
               "window_peak_ratio")


def window_descriptors(energy: np.ndarray, spectrum: np.ndarray, states: list[dict], window_eV: tuple[float, float],
                       s1_eV: float | None, s1_limit_eV: float | None = None) -> dict:
    """Descritor de janela: o máximo do espectro alargado entre ``window_eV[0]`` e ``window_eV[1]`` (empate: a menor
    energia) e, na mesma janela (``in_window``), a transição dominante (o estado de maior força do oscilador; empate: o
    de menor energia). ``window_max_at_edge``: o máximo caiu na borda da janela (a banda continua fora dela). Ao lado, a
    diferença ao S₁ e, só com ``s1_limit_eV``, a bandeira ``far_from_s1`` (|diferença| acima do limite).

    Quase empate: ``window_n_maxima`` conta os máximos locais internos do espectro (mesma regra de ``band_descriptors``)
    que caem na janela, e ``window_peak_ratio`` = altura do 2º maior ÷ altura do 1º (1,0 = empate; vazio com um só
    máximo, pico único). Um ponto na borda da janela que só desce para dentro não é máximo local."""
    check_window(window_eV, s1_limit_eV)
    lo, hi = float(window_eV[0]), float(window_eV[1])
    out: dict = {k: None for k in WINDOW_KEYS}
    out.update(window_lo_eV=lo, window_hi_eV=hi)
    inside = np.flatnonzero(in_window(energy, window_eV))
    if inside.size and spectrum[inside].max() > 0:
        k = int(inside[int(np.argmax(spectrum[inside]))])          # argmax devolve o primeiro: a menor energia
        out.update(window_max_eV=float(energy[k]), window_max_nm=HC_EV_NM / float(energy[k]),
                   window_max_at_edge=k in (int(inside[0]), int(inside[-1])))
        peaks = [int(i) for i in inside if 0 < i < len(spectrum) - 1 and spectrum[i] > 0
                 and spectrum[i] >= spectrum[i - 1] and spectrum[i] > spectrum[i + 1]]
        heights = sorted((float(spectrum[i]) for i in peaks), reverse=True)
        out["window_n_maxima"] = len(heights)
        if len(heights) >= 2:
            out["window_peak_ratio"] = heights[1] / heights[0]
    candidates = [st for st in states if _finite(st.get("energy_eV")) and _finite(st.get("oscillator_strength"))
                  and st["oscillator_strength"] > 0]
    mask = in_window(np.array([st["energy_eV"] for st in candidates], dtype=float), window_eV)
    in_win = [st for st, ok in zip(candidates, mask.tolist(), strict=True) if ok]
    if in_win:
        dom = min(in_win, key=lambda st: (-st["oscillator_strength"], st["energy_eV"]))
        out.update(dominant_state=dom.get("state"), dominant_eV=float(dom["energy_eV"]),
                   dominant_nm=HC_EV_NM / float(dom["energy_eV"]), dominant_f=float(dom["oscillator_strength"]))
    if out["window_max_eV"] is not None and s1_eV is not None and math.isfinite(s1_eV):
        diff = out["window_max_eV"] - float(s1_eV)
        out["window_max_minus_s1_eV"] = diff
        if s1_limit_eV is not None:
            out["far_from_s1"] = abs(diff) > s1_limit_eV
    return out


SWITCH_KEYS = ("switch_prev_n_units", "switch_delta_eV", "band_switch")


def band_switches(rows: list[dict], switch_limit_eV: float | None = None) -> None:
    """Troca de banda entre tamanhos vizinhos: em cada série (polímero, variante, protocolo), do menor para o maior n,
    compara (máximo da janela − S₁) de um tamanho com o do tamanho anterior presente na série. Grava, na linha do maior,
    ``switch_prev_n_units``, ``switch_delta_eV`` (variação) e, só com ``switch_limit_eV``, ``band_switch`` (|variação|
    acima do limiar). Tamanho sem o valor não entra na comparação (o vizinho passa a ser o seguinte com valor)."""
    if switch_limit_eV is not None and (not _finite(switch_limit_eV) or switch_limit_eV < 0):
        raise ValueError("O limiar de troca de banda precisa ser um número em eV, zero ou maior.")
    series: dict[tuple, list[dict]] = {}
    for r in rows:
        r.update({k: None for k in SWITCH_KEYS})
        if _finite(r.get("window_max_minus_s1_eV")) and _finite(r.get("n_units")):
            series.setdefault((r.get("polymer"), r.get("variant"), r.get("label")), []).append(r)
    for members in series.values():
        members.sort(key=lambda r: r["n_units"])
        for prev, cur in zip(members, members[1:], strict=False):
            delta = float(cur["window_max_minus_s1_eV"]) - float(prev["window_max_minus_s1_eV"])
            cur.update(switch_prev_n_units=prev["n_units"], switch_delta_eV=delta)
            if switch_limit_eV is not None:
                cur["band_switch"] = abs(delta) > switch_limit_eV


def project_report(s, project, *, out_dir: str | Path, fwhm_eV: float = DEFAULT_FWHM_EV, sources: dict | None = None,
                   n_min_linear: int = 5, source_kind: str = "irradiance", tie_ratio: float = DEFAULT_TIE_RATIO,
                   window_eV: tuple[float, float] | None = None, s1_limit_eV: float | None = None,
                   switch_limit_eV: float | None = None) -> dict:
    """Três tabelas: espectros (uma linha por cálculo com estados), extrapolação e calibração contra λmax medido.

    Toda linha da tabela de espectros traz a distância de cada máximo da curva alargada ao S₁ (``s1_distances``),
    com bandeira só com ``s1_limit_eV``. Com ``window_eV``, ganha também o descritor de janela (``window_descriptors``)
    e a comparação entre tamanhos vizinhos (``band_switches``, bandeira só com ``switch_limit_eV``)."""
    _check_tie_ratio(tie_ratio)
    check_window(window_eV, s1_limit_eV, switch_limit_eV)
    from sqlalchemy import select

    from ..db import CalculationRun, MonomerUnit, Oligomer, RepeatUnitTemplate
    from . import experimental as X
    from .analysis import VALID, collect, short_label

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    loaded = {name: read_spectrum_csv(path) for name, path in (sources or {}).items()}
    stmt = (select(CalculationRun, Oligomer, MonomerUnit)
            .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
            .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
            .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
            .where(MonomerUnit.project_id == project.id, CalculationRun.status.in_(VALID),
                   CalculationRun.superseded.is_(False))
            .order_by(CalculationRun.created_at))
    spectra_rows: dict[tuple, dict] = {}
    for run, olig, mon in s.execute(stmt):
        states = [{"state": st.state, "energy_eV": st.energy_eV, "oscillator_strength": st.oscillator_strength}
                  for st in run.states]
        if not states:
            continue
        params = run.parameters or {}
        label = short_label(run.module, run.protocol_signature, params.get("geometry"))
        if run.module == "stda" and params.get("method"):
            label = f"{label} [{params['method']}]"
        energy, spec = broaden_energy(states, fwhm_eV)
        row = {"polymer": mon.name, "variant": mon.variant, "n_units": olig.n_units, "label": label, "module": run.module,
               "run_uid": run.uid, "n_states": len(states), "fwhm_eV": fwhm_eV,
               "highest_state_eV": max(st["energy_eV"] for st in states), **lowest_state(states),
               **band_descriptors(energy, spec, tie_ratio=tie_ratio)}
        row.update(s1_distances(row, s1_limit_eV))
        if window_eV is not None:
            row.update(window_descriptors(energy, spec, states, window_eV, row["s1_eV"], s1_limit_eV))
        for name, (lam, val) in loaded.items():
            row[f"J_{name}"] = overlap_J(energy, spec, lam, val, source_kind)
        spectra_rows[(mon.name, mon.variant, olig.n_units, label)] = row  # o mais recente por protocolo
    spectra = sorted(spectra_rows.values(), key=lambda r: (r["polymer"], r["variant"], r["label"], r["n_units"]))
    if window_eV is not None:
        band_switches(spectra, switch_limit_eV)

    # Extrapolação: IP, EA e gaps do xTB e o máximo da banda de cada método
    series: dict[tuple, list[tuple[int, float]]] = {}
    records = collect(s, project)
    for rec in records:
        for q, item in rec["quantities"].items():  # homo = −IP, lumo = −EA, gap = IP − EA (xTB); orbitais (ORCA); e_opt
            if item.get("value") is not None:
                series.setdefault((rec["polymer"], rec["variant"], rec["label"], q), []).append((rec["n_units"], item["value"]))
    for r in spectra:
        if r["band_max_eV"] is not None:
            series.setdefault((r["polymer"], r["variant"], r["label"], "band_max_eV"), []).append((r["n_units"], r["band_max_eV"]))
    extrap = []
    for (polymer, variant, label, q), pts in sorted(series.items()):
        e = extrapolate([n for n, _ in pts], [v for _, v in pts], n_min_linear)
        extrap.append({"polymer": polymer, "variant": variant, "label": label, "quantity": q, **e})

    # Calibração: E_exp = hc/λmax (média dos lotes) contra o máximo da banda calculada, por método, variante e n
    exp = X.summary(s, project)
    calib = []
    groups: dict[tuple, list[tuple[str, float, float]]] = {}
    for r in spectra:
        measured = (exp.get(r["polymer"]) or {}).get("lambda_max_nm")
        if measured and measured.get("mean") and r["band_max_eV"] is not None:
            groups.setdefault((r["label"], r["variant"], r["n_units"]), []).append(
                (str(r["polymer"]), float(r["band_max_eV"]), HC_EV_NM / float(measured["mean"])))
    for (label, variant, n), group in sorted(groups.items()):
        res = calibrate([g[1] for g in group], [g[2] for g in group])
        calib.append({"label": label, "variant": variant, "n_units": n, "n_polymers": len(group),
                      **(res or {"note": "menos de 4 polímeros com λmax medido"})})
    # Pedido 0812: de onde veio cada número (versões, convergência, identidade), um cálculo por linha.
    used: dict[str, dict] = {}
    for r in [*spectra, *records]:
        used.setdefault(r["run_uid"], {k: r[k] for k in ("polymer", "variant", "n_units", "module", "label")})
    runs = {run.uid: run for run in s.execute(select(CalculationRun).where(CalculationRun.uid.in_(list(used))))
            .scalars()} if used else {}
    prov = [{"run_uid": uid, **info, **PROV.run_provenance(runs[uid]), **PROV.export_header()}
            for uid, info in sorted(used.items(), key=lambda kv: (str(kv[1]["polymer"]), str(kv[1]["variant"]),
                                                                  str(kv[1]["label"]), kv[1]["n_units"] or 0))
            if uid in runs]
    paths = {"espectros": write_csv(spectra, out_dir / "estagio7_espectros.csv"),
             "extrapolacao": write_csv(extrap, out_dir / "estagio7_extrapolacao.csv"),
             "calibracao": write_csv(calib, out_dir / "estagio7_calibracao.csv"),
             "proveniencia": write_csv(prov, out_dir / "estagio7_proveniencia.csv")}
    return {"n_spectra": len(spectra), "n_series": len(extrap), "n_calibrations": len(calib),
            "n_tied": sum(1 for r in spectra if r["tied_bands"]),
            "n_far_from_s1": sum(1 for r in spectra if r.get("far_from_s1")),
            **{f"n_{m}_far_from_s1": sum(1 for r in spectra if r.get(f"{m}_far_from_s1")) for m in BROADENED_MAXIMA},
            "n_window_edge": sum(1 for r in spectra if r.get("window_max_at_edge")),
            "n_band_switch": sum(1 for r in spectra if r.get("band_switch")),
            "n_identity_failed": sum(1 for r in prov if r["identity"] == "falha"),
            "files": {k: str(v) for k, v in paths.items()}}
