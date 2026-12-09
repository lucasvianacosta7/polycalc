"""Parser de saídas GFN2-xTB.

Fontes de referência:

- notebook de origem (bloco "xTB/stda + DFT/TD-DFT"): extração das energias
  orbitais finais (HOMO, LUMO, HOMO-1, LUMO+1), do dipolo total (linha
  ``full`` do bloco ``molecular dipole``) e das seis componentes do quadrupolo
  (linha ``full`` do bloco ``molecular quadrupole``, mapeadas pelo cabeçalho).
  Ordem de leitura: arquivo principal ``<nome>.out`` primeiro, depois
  ``<nome>_props.out``; o primeiro valor encontrado prevalece.
- notebook de origem do xTB (bloco 0): IP/EA verticais (``delta SCC IP/EA (eV)``)
  do ``_props.out``, energia total, nível de Fermi e as grandezas derivadas
  (gap fundamental, eletronegatividade, dureza e eletrofilicidade).
- notebook de origem do xTB (bloco 1): comprimento máximo da cadeia (maior
  distância interatômica em ``xtbopt.xyz``).

Os nomes das propriedades não incluem o N do oligômero (no notebook,
``xtb4_HOMO_eV``); o prefixo ``xtb<N>_`` é aplicado na montagem do dataset.

Adição do PolyCalc (não altera nenhum valor): as ocupações dos orbitais
HOMO/LUMO são registradas, e uma ocupação fracionária gera um aviso, porque
nesses casos (ex.: um oligômero de N = 4 com ocupações 1.0127/0.9873) HOMO e LUMO ficam quase
degenerados pelo alargamento de Fermi (``--etemp``).
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import cast

from ..chem.valence import valence_report_for_file, valence_warnings
from . import execution
from .common import ParseResult, extract_numbers, read_text
from .geometry import center_of_mass, read_xyz_block

ORIGIN_TOLERANCE_A = 0.05  # acima disso o quadrupolo não está referido ao centro de massa
# Ponto único na cópia centrada × energia da otimização: transladar e girar não mudam a energia (em gás, ~1e-6 Eh pelo
# critério de convergência do SCF); com solvente implícito (ALPB/GBSA) a superfície é refeita na cópia girada e pode
# mexer um pouco mais. Acima disso, nota: a cópia pode não ser a mesma geometria. Nunca rebaixa o estado (Nexus, 08/12).
QUAD_ENERGY_TOL_EH = 1e-4
# Sinal de birradical (auditoria de valência, 2026-11): camada fechada tem HOMO com 2 elétrons e LUMO vazio.
BIRADICAL_HOMO_OCC = 1.9
BIRADICAL_LUMO_OCC = 0.1
BIRADICAL_GAP_EV = 0.3
FRACTIONAL_OCC_TOL = 1e-3

QUAD_COMPONENTS = ["xx", "xy", "xz", "yy", "yz", "zz"]

FEATURE_UNITS = {
    "dipole_Debye": "Debye",
    "HOMO_eV": "eV",
    "LUMO_eV": "eV",
    "HOMO_minus_1_eV": "eV",
    "LUMO_plus_1_eV": "eV",
    **{f"Q{c}_raw": "a.u. (xTB, traceless)" for c in QUAD_COMPONENTS},
}


# --------------------------------------------------------------------------- #
# Blocos do notebook de origem (lógica literal)
# --------------------------------------------------------------------------- #

def _orbital_block(text: str, header: re.Match) -> dict | None:
    tail = text[header.end():]
    stop_positions = [p for p in [tail.lower().find("hl-gap"), tail.lower().find("fermi-level")] if p >= 0]
    block = tail[: min(stop_positions)] if stop_positions else tail[:50000]

    orbital_energies: dict[int, float] = {}
    orbital_labels: dict[str, int] = {}
    occupations: dict[int, float] = {}

    for line in block.splitlines():
        match = re.match(r"^\s*(\d+)\s+(.*)$", line)
        if match is None:
            continue
        orbital_index = int(match.group(1))
        values = extract_numbers(match.group(2))
        if len(values) < 2:
            continue
        orbital_energies[orbital_index] = values[-1]
        if len(values) >= 3:
            occupations[orbital_index] = values[0]
        for label in ["HOMO", "LUMO"]:
            if re.search(rf"\(\s*{label}\s*\)", line, flags=re.IGNORECASE):
                orbital_labels[label] = orbital_index

    if not {"HOMO", "LUMO"}.issubset(orbital_labels):
        return None
    homo, lumo = orbital_labels["HOMO"], orbital_labels["LUMO"]
    required = [homo - 1, homo, lumo, lumo + 1]
    if not all(i in orbital_energies for i in required):
        return None
    lumo_occ = occupations.get(lumo)
    if lumo_occ is None and occupations:
        # O xTB omite a coluna Occupation nos orbitais virtuais vazios (imprime só Energy/Eh e Energy/eV).
        lumo_occ = 0.0
    return {
        "HOMO_eV": orbital_energies[homo],
        "LUMO_eV": orbital_energies[lumo],
        "HOMO_minus_1_eV": orbital_energies[homo - 1],
        "LUMO_plus_1_eV": orbital_energies[lumo + 1],
        "_homo_occupation": occupations.get(homo),
        "_lumo_occupation": lumo_occ,
    }


def _spin_of(text: str, header: re.Match) -> str:
    line_start = text.rfind("\n", 0, header.start()) + 1
    first = text[line_start:header.start()].strip().split()
    return first[0].lower() if first else ""


def extract_orbital_features(text: str) -> dict:
    """HOMO/LUMO da última tabela de orbitais.

    Com a função de onda impressa por spin (g-xTB do xtb 6.7.1+: tabelas "alpha" e "beta", ocupação 1,0 em cada),
    a camada fechada aparece como alpha e beta iguais: a ocupação do HOMO/LUMO é a soma das duas, senão a camada
    fechada pareceria birradical."""
    headers = list(re.finditer(r"Energy/Eh\s+Energy/eV", text, flags=re.IGNORECASE))
    for i in range(len(headers) - 1, -1, -1):
        found = _orbital_block(text, headers[i])
        if found is None:
            continue
        if i > 0 and _spin_of(text, headers[i]) == "beta" and _spin_of(text, headers[i - 1]) == "alpha":
            alpha = _orbital_block(text, headers[i - 1])
            same = alpha is not None and all(abs(alpha[k] - found[k]) < 1e-3 for k in ("HOMO_eV", "LUMO_eV"))
            if alpha is not None and same:
                for key in ("_homo_occupation", "_lumo_occupation"):
                    a, b = alpha.get(key), found.get(key)
                    found[key] = None if a is None and b is None else (a or 0.0) + (b or 0.0)
        return found
    return {}


def extract_dipole_feature(text: str) -> dict:
    occurrences = list(re.finditer(r"molecular\s+dipole\s*:", text, flags=re.IGNORECASE))
    for occurrence in reversed(occurrences):
        tail = text[occurrence.end():]
        quad = re.search(r"molecular\s+quadrupole", tail, flags=re.IGNORECASE)
        block = tail[: quad.start()] if quad else tail[:2000]
        for line in block.splitlines():
            if not re.match(r"^\s*full\s*:", line, flags=re.IGNORECASE):
                continue
            values = extract_numbers(line.split(":", 1)[1])
            if len(values) >= 4:
                return {"dipole_Debye": values[3]}
    return {}


def extract_quadrupole_features(text: str) -> dict:
    occurrences = list(re.finditer(r"molecular\s+quadrupole", text, flags=re.IGNORECASE))
    expected = set(QUAD_COMPONENTS)
    for occurrence in reversed(occurrences):
        lines = text[occurrence.end(): occurrence.end() + 3000].splitlines()
        header_index = header_components = None
        for index, line in enumerate(lines[:10]):
            comps = [c.lower() for c in re.findall(r"\b(xx|xy|xz|yy|yz|zz)\b", line, flags=re.IGNORECASE)]
            if len(comps) == 6 and set(comps) == expected:
                header_index, header_components = index, comps
                break
        if header_index is None:
            continue
        for line in lines[header_index + 1: header_index + 15]:
            if not re.match(r"^\s*full\s*:", line, flags=re.IGNORECASE):
                continue
            values = extract_numbers(line.split(":", 1)[1])
            if len(values) != 6:
                continue
            component_values = dict(zip(cast(list, header_components), values))
            return {f"Q{c}_raw": component_values[c] for c in QUAD_COMPONENTS}
    return {}


def quadrupole_invariants(found: dict) -> dict:
    """Autovalores (q1 ≤ q2 ≤ q3), traço e anisotropia do tensor ``full``: não dependem da orientação (E15-S02)."""
    import numpy as np

    if not all(f"Q{c}_raw" in found for c in QUAD_COMPONENTS):
        return {}
    v = {c: found[f"Q{c}_raw"][0] for c in QUAD_COMPONENTS}
    tensor = np.array([[v["xx"], v["xy"], v["xz"]], [v["xy"], v["yy"], v["yz"]], [v["xz"], v["yz"], v["zz"]]])
    q1, q2, q3 = (float(x) for x in np.linalg.eigvalsh(tensor))
    return {"quad_q1": q1, "quad_q2": q2, "quad_q3": q3, "quad_trace": q1 + q2 + q3,
            "quad_anisotropy": math.sqrt(((q1 - q2) ** 2 + (q2 - q3) ** 2 + (q3 - q1) ** 2) / 2)}


# --------------------------------------------------------------------------- #
# Blocos do notebook de origem do xTB
# --------------------------------------------------------------------------- #

def _last(pattern: str, text: str) -> float | None:
    matches = re.findall(pattern, text)
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


def extract_ip_ea(text: str) -> dict:
    out = {}
    ip = _last(r"delta SCC IP \(eV\)\s*:\s*([-\d\.]+)", text)
    ea = _last(r"delta SCC EA \(eV\)\s*:\s*([-\d\.]+)", text)
    if ip is not None:
        out["IP_eV"] = ip
    if ea is not None:
        out["EA_eV"] = ea
    return out


def extract_run_metadata(text: str) -> dict:
    meta: dict = {}
    version = execution.VERSION_PATTERNS["xtb"].search(text)
    if version:
        meta["xtb_version"] = execution.clean_text(version.group(1))
    call = re.search(r"program call\s*:\s*(.+)", text)
    if call:
        meta["program_call"] = call.group(1).strip()
    cycles = re.search(r"GEOMETRY OPTIMIZATION CONVERGED AFTER\s+(\d+)\s+(?:ITERATIONS|CYCLES)", text)
    if cycles:
        meta["optimization_converged"] = True
        meta["optimization_iterations"] = int(cycles.group(1))
    elif "FAILED TO CONVERGE GEOMETRY OPTIMIZATION" in text.upper():
        meta["optimization_converged"] = False
    meta["normal_termination"] = "finished run on" in text
    return meta


def max_interatomic_distance(xyz_path: str | Path) -> float | None:
    coords = []
    lines = Path(xyz_path).read_text(errors="replace").splitlines()
    for line in lines[2:]:
        parts = line.split()
        if len(parts) >= 4:
            try:
                coords.append((float(parts[1]), float(parts[2]), float(parts[3])))
            except ValueError:
                continue
    if not coords:
        return None
    best = 0.0
    for i in range(len(coords)):
        xi, yi, zi = coords[i]
        for j in range(i + 1, len(coords)):
            xj, yj, zj = coords[j]
            d = math.sqrt((xi - xj) ** 2 + (yi - yj) ** 2 + (zi - zj) ** 2)
            if d > best:
                best = d
    return best  # valor completo; o arredondamento fica para a apresentação


# --------------------------------------------------------------------------- #
# API do parser
# --------------------------------------------------------------------------- #

def parse_xtb_run(main_out: str | Path | None, props_out: str | Path | None = None,
                  opt_xyz: str | Path | None = None, *, solvent_props: dict[str, Path] | None = None,
                  gap_suspect_eV: float = BIRADICAL_GAP_EV, occ_tolerance: float = FRACTIONAL_OCC_TOL) -> ParseResult:
    """Lê um cálculo xTB (``<nome>.out`` + ``<nome>_props.out`` opcional + ``xtbopt.xyz`` opcional)."""
    if isinstance(gap_suspect_eV, bool) or not math.isfinite(float(gap_suspect_eV)) or float(gap_suspect_eV) < 0:
        raise ValueError("gap_suspect_eV precisa ser um número não negativo.")
    gap_threshold = float(gap_suspect_eV)
    occ_tol = float(occ_tolerance)

    result = ParseResult(module="xtb")
    candidates = [Path(p) for p in (main_out, props_out) if p]
    if not candidates:
        result.errors.append("Nenhum arquivo de saída do xTB foi informado.")
        return result

    found: dict[str, tuple[float, str]] = {}
    occupations: dict[str, float | None] = {}
    texts: dict[Path, str] = {}
    for path in candidates:
        if not path.is_file():
            result.warnings.append(f"Arquivo não encontrado: {path}")
            continue
        try:
            text = read_text(path)
        except OSError as exc:
            result.warnings.append(f"Não foi possível ler {path.name}: {exc}")
            continue
        texts[path] = text
        result.files.append(str(path))
        parsed = {}
        parsed.update(extract_orbital_features(text))
        parsed.update(extract_dipole_feature(text))
        parsed.update(extract_quadrupole_features(text))
        for key, value in parsed.items():
            if key.startswith("_"):
                occupations.setdefault(key, value)
                continue
            if key not in found and value is not None:
                found[key] = (value, path.name)

    # Opção quad_centered: dipolo e quadrupolo do ponto único na cópia centrada (quad.out) substituem os da otimização.
    quad_out = Path(main_out).parent / "quad.out" if main_out else None
    quad_xyz = quad_out.parent / "quad" / "input.xyz" if quad_out else None
    if quad_out and quad_out.is_file():
        qtext = read_text(quad_out)
        qvals = {**extract_dipole_feature(qtext), **extract_quadrupole_features(qtext)}
        if any(k.endswith("_raw") and k.startswith("Q") for k in qvals):
            texts[quad_out] = qtext
            result.files.append(str(quad_out))
            for key, value in qvals.items():
                if not key.startswith("_") and value is not None:
                    found[key] = (value, quad_out.name)
            result.metadata["quadrupole_reference"] = "centro de massa e eixos principais de inércia (quad.out)"
            e_quad = _last(r"TOTAL ENERGY\s+([-+]?\d*\.\d+)\s+Eh", qtext)
            main_text_q = texts.get(Path(main_out)) if main_out else None
            e_opt = _last(r"TOTAL ENERGY\s+([-+]?\d*\.\d+)\s+Eh", main_text_q) if main_text_q else None
            if e_quad is not None and e_opt is not None:
                delta = abs(e_quad - e_opt)
                result.add("quad_sp_energy_delta_Eh", delta, "Eh", source_file=quad_out.name,
                           derived_from="|E(ponto único na cópia centrada) − E(otimização)|")
                if delta > QUAD_ENERGY_TOL_EH:  # nota, não aviso: o estado não muda por isto
                    result.metadata.setdefault("notes", []).append(
                        f"A energia do ponto único na cópia centrada difere {delta:.1e} Eh da otimização (tolerância "
                        f"{QUAD_ENERGY_TOL_EH:.0e} Eh): confira se quad/input.xyz é a mesma geometria.")
            if quad_xyz and quad_xyz.is_file():
                opt_xyz = quad_xyz
        else:
            result.warnings.append("quad.out existe, mas sem quadrupolo: ficou o da otimização.")

    for key in FEATURE_UNITS:
        if key in found:
            value, source = found[key]
            result.add(key, value, FEATURE_UNITS[key], source_file=source)
        else:
            result.add(key, None, FEATURE_UNITS[key], note="não encontrado nas saídas")

    invariants = quadrupole_invariants(found)
    for key, value in invariants.items():
        result.add(key, value, "a.u. (xTB, traceless)", derived_from="autovalores do tensor full do quadrupolo")
    if invariants:
        if opt_xyz and Path(opt_xyz).is_file():
            symbols, coords = read_xyz_block(Path(opt_xyz).read_text(errors="replace"))
            offset = math.dist(center_of_mass(symbols, coords), (0.0, 0.0, 0.0))
            result.add("quad_origin_offset_A", offset, "Å", source_file=Path(opt_xyz).name,
                       derived_from=f"distância do centro de massa de {Path(opt_xyz).name} à origem")
            if offset > ORIGIN_TOLERANCE_A:
                result.warnings.append(
                    f"O centro de massa de xtbopt.xyz está a {offset:.2f} Å da origem: o quadrupolo não está referido "
                    "ao centro de massa e só os invariantes de rotação não bastam; centralize o XYZ antes do cálculo.")
        else:
            result.warnings.append("Sem xtbopt.xyz, a origem do quadrupolo é desconhecida; não dá para saber se "
                                   "está referido ao centro de massa.")

    # Metadados e energia total do arquivo principal
    main_text = texts.get(Path(main_out)) if main_out else None
    if main_text:
        main_out = cast("str | Path", main_out)  # há texto, então há arquivo
        result.metadata.update(extract_run_metadata(main_text))
        if record := execution.from_output(main_text):
            result.metadata["execution"] = record
        result.add("total_energy_Eh", _last(r"TOTAL ENERGY\s+([-+]?\d*\.\d+)\s+Eh", main_text), "Eh",
                   source_file=Path(main_out).name)
        result.add("hl_gap_eV", _last(r"HOMO-LUMO GAP\s+([-+]?\d*\.\d+)\s+eV", main_text), "eV",
                   source_file=Path(main_out).name)
        fermi = _last(r"Fermi-level\s+[-\d\.]+\s+Eh\s+([-\d\.]+)\s+eV", main_text)
        result.add("fermi_level_eV", fermi, "eV", source_file=Path(main_out).name)
        if result.metadata.get("optimization_converged") is False:
            result.warnings.append("A otimização de geometria do xTB não convergiu.")

    # IP/EA (vipea) — preferencialmente do _props.out
    ip_ea: dict = {}
    ip_source = None
    for path in [p for p in (Path(props_out) if props_out else None, Path(main_out) if main_out else None) if p]:
        if path in texts:
            ip_ea = extract_ip_ea(texts[path])
            if ip_ea:
                ip_source = path.name
                if path != (Path(main_out) if main_out else None):
                    result.metadata["props_program_call"] = extract_run_metadata(texts[path]).get("program_call")
                break
    ip, ea = ip_ea.get("IP_eV"), ip_ea.get("EA_eV")
    result.add("IP_eV", ip, "eV", source_file=ip_source)
    result.add("EA_eV", ea, "eV", source_file=ip_source)
    for solvent, path in (solvent_props or {}).items():  # mesmo --vipea, na mesma geometria, com ALPB
        if not Path(path).is_file():
            continue
        values = extract_ip_ea(read_text(path))
        tag = f"alpb_{solvent}"
        result.add(f"IP_{tag}_eV", values.get("IP_eV"), "eV", source_file=Path(path).name)
        result.add(f"EA_{tag}_eV", values.get("EA_eV"), "eV", source_file=Path(path).name)
        if values.get("IP_eV") is not None and values.get("EA_eV") is not None:
            result.add(f"fundamental_gap_{tag}_eV", values["IP_eV"] - values["EA_eV"], "eV", derived_from="IP - EA (ALPB)")
        result.files.append(str(path))
    if ip is not None and ea is not None:
        chi, eta = (ip + ea) / 2, (ip - ea) / 2
        result.add("fundamental_gap_eV", ip - ea, "eV", derived_from="IP - EA")
        result.add("electronegativity_eV", chi, "eV", derived_from="(IP + EA) / 2")
        result.add("chemical_hardness_eV", eta, "eV", derived_from="(IP - EA) / 2")
        result.add("electrophilicity_eV", (chi ** 2) / (2 * eta) if eta != 0 else None, "eV",
                   derived_from="chi^2 / (2 eta)")

    if opt_xyz and Path(opt_xyz).is_file():
        result.add("max_chain_length_A", max_interatomic_distance(opt_xyz), "Å",
                   source_file=Path(opt_xyz).name, derived_from="maior distância interatômica (xtbopt.xyz)")
        result.files.append(str(opt_xyz))
        report = valence_report_for_file(opt_xyz)
        if report is not None:  # só avisa: a importação de um cálculo antigo nunca é bloqueada pela guarda
            result.metadata["valence"] = report.as_dict()
            result.warnings.extend(valence_warnings(opt_xyz))

    homo_occ = occupations.get("_homo_occupation")
    lumo_occ = occupations.get("_lumo_occupation")
    result.metadata["homo_occupation"] = homo_occ
    result.metadata["lumo_occupation"] = lumo_occ
    fractional = [o for o in (homo_occ, lumo_occ) if o is not None and abs(o - round(o)) > occ_tol]
    has_fractional = bool(fractional)
    if has_fractional:
        result.warnings.append(
            f"Ocupação fracionária na fronteira HOMO/LUMO (HOMO={homo_occ}, LUMO={lumo_occ}): "
            "orbitais quase degenerados; interprete HOMO/LUMO/gap com cautela."
        )

    orbital_gap = None
    if "HOMO_eV" in found and "LUMO_eV" in found:
        orbital_gap = round(found["LUMO_eV"][0] - found["HOMO_eV"][0], 4)  # a saída do xtb tem 4 casas
    hl_gap_prop = next((p.value for p in result.properties if p.key == "hl_gap_eV" and p.value is not None), None)
    effective_gap = orbital_gap if orbital_gap is not None else hl_gap_prop

    def br(value: float, spec: str) -> str:  # número com vírgula decimal, como no resto da interface
        return format(value, spec).replace(".", ",")

    reasons = []
    if homo_occ is not None and homo_occ < BIRADICAL_HOMO_OCC:
        reasons.append(f"ocupação do HOMO {br(homo_occ, '.4f')} (menor que {br(BIRADICAL_HOMO_OCC, 'g')})")
    if lumo_occ is not None and lumo_occ > BIRADICAL_LUMO_OCC:
        reasons.append(f"ocupação do LUMO {br(lumo_occ, '.4f')} (maior que {br(BIRADICAL_LUMO_OCC, 'g')})")
    # O diagnóstico de birradical (valência livre) usa o limite fixo; o limite configurável só marca o suspeito.
    if orbital_gap is not None and orbital_gap < BIRADICAL_GAP_EV:
        reasons.append(f"gap orbital de {br(orbital_gap, '.2f')} eV (menor que {br(BIRADICAL_GAP_EV, 'g')} eV)")
    result.metadata["biradical_suspect"] = bool(reasons)
    if reasons:
        result.warnings.append(
            "Possível birradical: " + "; ".join(reasons) + ". É o sintoma de geometria com valência livre "
            "(átomos faltando, como os H das pontas da cadeia); confira a geometria antes de usar HOMO, LUMO e gap.")

    near_zero_gap = effective_gap is not None and effective_gap < gap_threshold
    suspect_reasons: list[str] = []
    if has_fractional:
        suspect_reasons.append(f"ocupação fracionária (HOMO={homo_occ}, LUMO={lumo_occ})")
    if near_zero_gap:
        suspect_reasons.append(
            f"gap HOMO–LUMO de {br(cast(float, effective_gap), '.2f')} eV (menor que {br(gap_threshold, 'g')} eV)"
        )
        if not reasons:  # sem diagnóstico de birradical (só hl_gap_eV ou gap entre os dois limites)
            result.warnings.append(
                f"Resultado xTB suspeito: gap HOMO–LUMO de {br(cast(float, effective_gap), '.2f')} eV "
                f"(abaixo do limite de {br(gap_threshold, 'g')} eV); mantido sem descartar."
            )
    result.metadata["fractional_occupation"] = has_fractional
    result.metadata["near_zero_gap"] = near_zero_gap
    result.metadata["gap_suspect_threshold_eV"] = gap_threshold
    result.metadata["xtb_suspect"] = bool(suspect_reasons or result.metadata["biradical_suspect"])
    result.metadata["suspect_reasons"] = suspect_reasons

    missing = [k for k in FEATURE_UNITS if k not in found]
    if missing and len(missing) < len(FEATURE_UNITS):
        result.warnings.append("Features ausentes: " + ", ".join(missing))
    if len(missing) == len(FEATURE_UNITS) and ip is None:
        result.errors.append("Nenhuma propriedade do xTB pôde ser extraída.")
    return result


def find_xtb_files(calc_root: str | Path, name: str) -> dict:
    """Localiza os arquivos de um cálculo seguindo a convenção ``<root>/<nome>/GFN-XTB2/<nome>.out``.

    ``name`` é a pasta do cálculo (ex.: ``Polimero1_4``). Busca sem diferenciar maiúsculas.
    """

    root = Path(calc_root)
    folder = None
    direct = root / name / "GFN-XTB2"
    if direct.is_dir():
        folder = direct
    else:
        matches = [p for p in root.rglob("*") if p.is_dir() and p.name.casefold() == "gfn-xtb2"
                   and p.parent.name.casefold() == name.casefold()]
        if len(matches) > 1:
            raise RuntimeError(f"Mais de uma pasta GFN-XTB2 encontrada para {name}: {matches}")
        folder = matches[0] if matches else None
    if folder is None:
        return {}

    def child(filename: str) -> Path | None:
        for candidate in folder.iterdir():
            if candidate.is_file() and candidate.name.casefold() == filename.casefold():
                return candidate
        return None

    return {
        "folder": folder,
        "main_out": child(f"{name}.out"),
        "props_out": child(f"{name}_props.out"),
        "opt_xyz": child("xtbopt.xyz"),
    }
