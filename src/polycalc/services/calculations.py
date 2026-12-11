"""Execuções computacionais: cálculo de descritores e importação de saídas (xTB, sTDA, DFT, TD-DFT)."""

from __future__ import annotations

import math
import re
import shutil
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import __version__
from ..config import Settings
from ..constants import HARTREE_TO_KCAL_MOL as EH_TO_KCAL_MOL
from ..db import CalculationRun, Database, ExcitedState, MonomerUnit, Oligomer, Result, RunFile
from ..db.models import RepeatUnitTemplate, utcnow
from ..modules import get_module
from ..parsers import method_warnings as MW
from ..parsers.common import ParseResult, sha256_file
from ..parsers.execution import clean_text
from ..files import is_within
from ..parsers.geometry import compare_formula, elements_from_orca_echo, elements_from_xyz
from ..runners import JobContext
from . import set_labels
from .errors import ServiceError
from .structures import get_oligomer, get_project

# --------------------------------------------------------------------------- #
# Assinatura de protocolo — impede misturar configurações diferentes sem aviso
# --------------------------------------------------------------------------- #

# Executável ou arquivo de entrada; flags (começam com "-", como --gxtb) nunca são caminhos.
_XTB_PATH_TOKEN = re.compile(r"^(?!-)\S*(xtb|\.xyz|\.coord|\.mol|\.sdf)$", re.IGNORECASE)


def _xtb_flags(program_call: str | None) -> str:
    if not program_call:
        return "?"
    tokens = program_call.split()
    return " ".join(t for t in tokens if not _XTB_PATH_TOKEN.match(t) and "/" not in t)


def protocol_signature(module: str, software: dict, metadata: dict, parameters: dict) -> str:
    """Assinatura do protocolo; o padrão conformacional de um pacote com os dois (``conformer_pattern``) entra nela,
    para o cálculo anti e o syn do mesmo oligômero não se substituírem."""
    sig = _signature(module, software, metadata, parameters)
    pattern = (parameters or {}).get("conformer_pattern")
    return f"{sig} | padrão: {pattern}" if pattern else sig


def _signature(module: str, software: dict, metadata: dict, parameters: dict) -> str:
    if module == "xtb":
        sig = f"xtb {metadata.get('xtb_version', '?')} | opt: {_xtb_flags(metadata.get('program_call'))}"
        if metadata.get("props_program_call"):
            sig += f" | props: {_xtb_flags(metadata.get('props_program_call'))}"
        return sig
    if module in ("dft", "tddft"):
        keywords = " ".join(metadata.get("keywords") or []) or "?"
        blocks = []
        capture = False
        for line in metadata.get("input_echo") or []:
            low = line.strip().lower()
            if low.startswith(("%tddft", "%tda", "%cis", "%scf", "%geom", "%method", "%basis", "%cpcm")):
                capture = True
            if capture:
                blocks.append(line.strip())
                if low == "end":
                    capture = False
        sig = f"ORCA {metadata.get('orca_version', '?')} | {keywords}"
        if blocks:
            sig += " | " + " ".join(blocks)
        if parameters.get("geometry"):
            sig += f" | geometria: {parameters['geometry']}"
        return sig
    if module == "stda":
        sig = (f"stda {metadata.get('stda_version', '?')} | faixa: {metadata.get('spectral_range_eV', '?')} eV"
               f" | ax: {metadata.get('ax_DF', '?')} | geometria: {parameters.get('geometry', '?')}")
        if parameters.get("method") == "rpa":  # sTD-DFT (-rpa) e sTDA são protocolos diferentes: um não substitui o outro
            sig += " | resposta: sTD-DFT (-rpa)"
        return sig
    return f"{software.get('name', module)} {software.get('version', '?')}"


# --------------------------------------------------------------------------- #
# Persistência de uma execução
# --------------------------------------------------------------------------- #

def _supersede_previous(s: Session, oligomer: Oligomer, module: str, signature: str | None, keep_id: int) -> None:
    previous = s.scalars(
        select(CalculationRun).where(
            CalculationRun.oligomer_id == oligomer.id,
            CalculationRun.module == module,
            CalculationRun.protocol_signature == signature,
            CalculationRun.id != keep_id,
        )
    ).all()
    for run in previous:
        run.superseded = True


# --------------------------------------------------------------------------- #
# Versões dos programas dentro de um estudo
# --------------------------------------------------------------------------- #

VERSION_DIVERGENCE_PREFIX = "Versões diferentes do "
VERSION_DIVERGENCE = VERSION_DIVERGENCE_PREFIX + "{name} neste estudo: {versions}. Compare valores só entre cálculos da mesma versão."
PROGRAM_LABEL = {"xtb": "xTB", "stda": "sTDA"}  # só na frase; o banco e o manifesto guardam o nome de sempre


def program_label(name: str) -> str:
    return PROGRAM_LABEL.get(name, name)


def _version_key(version: str) -> tuple:
    """Ordem de leitura: versão 6 antes da 10 (por números), com o texto como desempate."""

    return tuple(int(n) for n in re.findall(r"\d+", version)), version


def version_list(versions) -> str:
    return ", ".join(sorted(versions, key=_version_key))


def study_versions(s: Session, project_id: int) -> dict[str, set[str]]:
    """Versões de cada programa entre os cálculos em vigor do estudo (nem substituídos nem com falha)."""

    stmt = (
        select(CalculationRun.software)
        .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
        .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
        .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
        .where(MonomerUnit.project_id == project_id, CalculationRun.superseded.is_not(True),
               CalculationRun.status != "failed")
    )
    found: dict[str, set[str]] = {}
    for software in s.scalars(stmt):
        if isinstance(software, dict) and software.get("name") and software.get("version"):
            # Cálculos gravados antes do saneamento podem trazer a versão crua: ela é limpa aqui também.
            name, version = clean_text(software["name"]), clean_text(software["version"])
            if name and version:
                found.setdefault(name, set()).add(version)
    return found


def version_divergences(s: Session, project_id: int) -> list[str]:
    """Um aviso por programa que aparece em mais de uma versão no estudo."""

    return [VERSION_DIVERGENCE.format(name=program_label(name), versions=version_list(versions))
            for name, versions in sorted(study_versions(s, project_id).items()) if len(versions) > 1]


def store_parse_result(
    s: Session,
    settings: Settings,
    oligomer: Oligomer,
    parsed: ParseResult,
    *,
    file_roles: Mapping[str, Path | None],
    parameters: dict,
    software: dict,
    source_dir: str | None,
    copy_files: bool,
    job_uid: str | None,
    structure_check: dict | None = None,
    mode: str = "imported",
) -> CalculationRun:
    metadata = dict(parsed.metadata)
    warnings = list(parsed.warnings)
    outside = {role for role, path in file_roles.items()
               if path and source_dir and not is_within(source_dir, path)}
    for role in sorted(outside):
        warnings.append(f"O arquivo {Path(cast(Path, file_roles[role])).name} aponta para fora da pasta importada "
                        "(link simbólico); não foi copiado nem registrado.")
    if structure_check:
        metadata["structure_check"] = structure_check
        if structure_check.get("checked") and not structure_check.get("match"):
            warnings.append(
                f"A geometria do cálculo ({structure_check['observed']}) não corresponde à fórmula do oligômero "
                f"({structure_check['expected']}). Confira se a pasta corresponde a esta estrutura/variante."
            )
    name, version = software.get("name"), software.get("version")
    if name and version and not parsed.errors:
        others = study_versions(s, oligomer.template.monomer.project_id).get(str(name), set()) - {str(version)}
        if others:
            where = "em outra versão" if len(others) == 1 else "em outras versões"
            warnings.append(f"O estudo já tem cálculos do {program_label(str(name))} {where} ({version_list(others)}); "
                            f"este é da versão {version}. Compare valores só entre cálculos da mesma versão.")
    signature = protocol_signature(parsed.module, software, metadata, parameters)
    run = CalculationRun(
        oligomer_id=oligomer.id, module=parsed.module, mode=mode, parameters=parameters, software=software,
        protocol_signature=signature, run_metadata=metadata, warnings=warnings, errors=list(parsed.errors),
        source_dir=source_dir, job_uid=job_uid, started_at=utcnow(), finished_at=utcnow(),
        polycalc_version=__version__,
    )
    if parsed.errors:
        run.status = "failed"
    else:
        run.status = "completed_with_warnings" if warnings else "completed"
    s.add(run)
    s.flush()

    storage = settings.files_dir / run.uid
    for role, path in file_roles.items():
        if not path:
            continue
        path = Path(path)
        stored = None
        if role in outside:
            s.add(RunFile(run_id=run.id, role=role, original_path=str(path), stored_path=None))
            continue
        if copy_files and path.is_file():
            storage.mkdir(parents=True, exist_ok=True)
            stored = storage / path.name
            shutil.copy2(path, stored)
        s.add(RunFile(
            run_id=run.id, role=role, original_path=str(path), stored_path=str(stored) if stored else None,
            sha256=sha256_file(path) if path.is_file() else None,
            size_bytes=path.stat().st_size if path.is_file() else None,
        ))

    for prop in parsed.properties:
        s.add(Result(
            run_id=run.id, oligomer_id=oligomer.id, module=parsed.module, key=prop.key, value=prop.value,
            unit=prop.unit, status="ok" if prop.value is not None else "missing",
            reason=prop.note if prop.value is None else None, source_file=prop.source_file,
            derived_from=prop.derived_from,
        ))
    for st in parsed.states:
        s.add(ExcitedState(
            run_id=run.id, state=int(st["state"]), energy_eV=float(st["energy_eV"]),
            wavelength_nm=float(st["wavelength_nm"]), oscillator_strength=float(st["oscillator_strength"]),
            transition=st.get("transition"),
        ))
    if run.status != "failed":
        _supersede_previous(s, oligomer, parsed.module, signature, run.id)
        set_labels.refresh(s, oligomer.template_id, parsed.module)  # a série mudou: rótulo de comparação antigo vence
        _record_timing(s, file_roles, run.uid)
    s.flush()
    return run


# Arquivo principal de cada módulo, de onde sai o tempo de parede (AC-09-5).
_TIMING_ROLES = ("main_out", "orca_out", "tddft_out")


def _record_timing(s: Session, file_roles: Mapping, run_uid: str) -> None:
    from . import timing

    for role in _TIMING_ROLES:
        path = file_roles.get(role)
        if path and Path(path).is_file():
            sample = timing.sample_from_output(Path(path), run_uid)
            if sample:
                timing.add_samples(s, [sample])
            return


# --------------------------------------------------------------------------- #
# Importação de saídas a partir de uma pasta (convenções dos notebooks)
# --------------------------------------------------------------------------- #

DEFAULT_PATTERNS = {
    "xtb": "{name}_{N}/GFN-XTB2",
    "stda": "xtbopt_{name}_{N}",
    "tddft": "dftopt_{name}_{N}",
    "dft": "{name}_{N}",
}


def resolve_folder(root: Path, relative: str, *, confine: bool = True) -> Path | None:
    """Resolve um caminho relativo comparando cada segmento sem diferenciar maiúsculas.

    Com ``confine`` (padrão), devolve ``None`` se o resultado — seguindo links simbólicos — sair de ``root``.
    """

    current = root
    for part in Path(relative).parts:
        direct = current / part
        if direct.is_dir():
            current = direct
            continue
        if not current.is_dir():
            return None
        match = next((c for c in current.iterdir() if c.is_dir() and c.name.casefold() == part.casefold()), None)
        if match is None:
            return None
        current = match
    if not current.is_dir():
        return None
    return current if not confine or is_within(root, current) else None


def _geometry_label(pattern: str) -> str | None:
    for prefix in ("xtbopt", "dftopt"):
        if pattern.lower().startswith(prefix):
            return prefix
    return None


def parse_folder(module: str, folder: Path, name_n: str, *, orbital_table: str = "last",
                 xtb_gap_suspect_eV: float | None = None) -> tuple[ParseResult, dict, Counter | None]:
    """Lê os arquivos esperados de um módulo dentro da pasta de um cálculo."""

    from ..parsers import orca, stda, xtb

    if module == "xtb":
        def child(filename):
            return next((c for c in folder.iterdir() if c.is_file() and c.name.casefold() == filename.casefold()), None)

        roles = {"main_out": child(f"{name_n}.out"), "props_out": child(f"{name_n}_props.out"),
                 "opt_xyz": child("xtbopt.xyz")}
        gap_thr = xtb.BIRADICAL_GAP_EV if xtb_gap_suspect_eV is None else float(xtb_gap_suspect_eV)
        parsed = xtb.parse_xtb_run(roles["main_out"], roles["props_out"], roles["opt_xyz"], gap_suspect_eV=gap_thr)
        elements = elements_from_xyz(roles["opt_xyz"]) if roles["opt_xyz"] else None
        return parsed, roles, elements
    if module == "stda":
        found = stda.find_stda_files(folder)
        roles = {"spectrum_dat": found["spectrum_dat"], "stda_out": found["stda_out"]}
        if not found["spectrum_dat"]:
            parsed = ParseResult(module="stda", errors=["Nenhum *spectrum.dat ou tda.dat encontrado."])
            return parsed, roles, None
        parsed = stda.parse_stda_run(found["spectrum_dat"], found["stda_out"])
        geom = folder / "geom.xyz"
        if geom.is_file():
            roles["geometry_xyz"] = geom
        return parsed, roles, elements_from_xyz(geom) if geom.is_file() else None
    if module == "tddft":
        out = orca.find_tddft_output(folder)
        roles = {"tddft_out": out}
        if out is None:
            return ParseResult(module="tddft", errors=["Nenhum *tddft.out encontrado."]), roles, None
        parsed = orca.parse_orca_tddft(out)
        from ..parsers.common import read_text
        return parsed, roles, elements_from_orca_echo(orca.extract_input_echo(read_text(out)))
    if module == "dft":
        outs = sorted(p for p in folder.glob("*.out") if "tddft" not in p.name.lower())
        roles = {"orca_out": outs[0] if outs else None}
        if not outs:
            return ParseResult(module="dft", errors=["Nenhuma saída ORCA (*.out) encontrada."]), roles, None
        xyz = sorted(folder.glob("*opt.xyz")) or sorted(folder.glob("*.xyz"))
        parsed = orca.parse_orca_dft(outs[0], orbital_table=orbital_table, geometry_xyz=xyz[0] if xyz else None)
        if xyz:
            roles["geometry_xyz"] = xyz[0]
        return parsed, roles, elements_from_xyz(xyz[0]) if xyz else None
    raise ServiceError(f"O módulo '{module}' não aceita importação de saídas.")



def software_from_metadata(module: str, metadata: dict) -> dict:
    """Programa e versão do cálculo. A versão vem crua da saída: sai sem controle e com teto, como no manifesto."""
    if module in ("xtb", "md", "scan"):
        return {"name": "xtb", "version": clean_text(metadata.get("xtb_version"))}
    if module == "stda":
        return {"name": "stda", "version": clean_text(metadata.get("stda_version"))}
    if module in ("dft", "tddft"):
        return {"name": "ORCA", "version": clean_text(metadata.get("orca_version"))}
    if module == "dftb":
        return {"name": "DFTB+", "version": clean_text(metadata.get("dftbplus_version"))}
    return {"name": module}


def _project_oligomers(s: Session, project_uid: str, monomer_uids: list[str] | None, n_units: list[int] | None):
    project = get_project(s, project_uid)
    stmt = (
        select(Oligomer)
        .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
        .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
        .where(MonomerUnit.project_id == project.id)
        .order_by(MonomerUnit.name, Oligomer.n_units)
    )
    if monomer_uids:
        stmt = stmt.where(MonomerUnit.uid.in_(monomer_uids))
    if n_units:
        stmt = stmt.where(Oligomer.n_units.in_(n_units))
    return project, s.scalars(stmt).all()


def preview_folder_import(db: Database, payload: dict) -> dict:
    """Mostra, sem gravar, quais oligômeros têm pasta correspondente."""

    module = payload["module"]
    root = Path(payload["root"]).expanduser()
    if not root.is_dir():
        raise ServiceError(f"Pasta não encontrada no servidor: {root}")
    pattern = payload.get("folder_pattern") or DEFAULT_PATTERNS[module]
    aliases = payload.get("aliases") or {}
    rows = []
    with db.session() as s:
        _, oligomers = _project_oligomers(s, payload["project_uid"], payload.get("monomer_uids"), payload.get("n_units"))
        for o in oligomers:
            name = o.template.monomer.name
            folder = None
            used = None
            outside = False
            for candidate in [name, *([aliases[name]] if name in aliases else [])]:
                rel = pattern.format(name=candidate, N=o.n_units)
                folder = resolve_folder(root, rel, confine=False)
                if folder and not is_within(root, folder):
                    folder, outside = None, True
                    continue
                if folder:
                    used = candidate
                    break
            rows.append({"oligomer_uid": o.uid, "polymer": name, "variant": o.template.monomer.variant,
                         "n_units": o.n_units, "folder": str(folder) if folder else None, "name_used": used,
                         "ambiguous": False, "outside": outside and not folder})
    # A mesma pasta não pode alimentar duas estruturas diferentes (ex.: variantes full e truncated
    # com o mesmo nome). Nesses casos nada é importado até o usuário escolher a variante.
    by_folder: dict[str, list[dict]] = {}
    for r in rows:
        if r["folder"]:
            by_folder.setdefault(r["folder"], []).append(r)
    n_ambiguous = 0
    for group in by_folder.values():
        if len(group) > 1:
            for r in group:
                r["ambiguous"] = True
                n_ambiguous += 1
    return {"module": module, "root": str(root), "pattern": pattern, "rows": rows,
            "n_found": sum(1 for r in rows if r["folder"] and not r["ambiguous"]), "n_total": len(rows),
            "n_ambiguous": n_ambiguous, "n_outside": sum(1 for r in rows if r["outside"])}


def task_import_folder(db: Database, settings: Settings):
    def run(ctx: JobContext, payload: dict) -> str:
        module = payload["module"]
        get_module(module)
        preview = preview_folder_import(db, payload)
        pattern = preview["pattern"]
        geometry = payload.get("geometry") or _geometry_label(pattern)
        rows = [r for r in preview["rows"] if r["folder"] and not r["ambiguous"]]
        if preview["n_ambiguous"]:
            ctx.log(f"{preview['n_ambiguous']} oligômero(s) ignorados: a mesma pasta corresponde a mais de uma "
                    "variante com o mesmo nome. Filtre pela variante (full/truncated) e importe novamente.")
        if preview["n_outside"]:
            ctx.log(f"{preview['n_outside']} pasta(s) ignorada(s): o caminho leva para fora da pasta escolhida "
                    "(link simbólico ou '..').")
        ctx.set_total(len(rows))
        ctx.log(f"{preview['n_found']} de {preview['n_total']} oligômeros com pasta correspondente.")
        problems = 0
        for i, row in enumerate(rows, start=1):
            folder = Path(row["folder"])
            name_n = f"{row['name_used']}_{row['n_units']}"
            parsed, roles, elements = parse_folder(module, folder, name_n, orbital_table=payload.get("orbital_table", "last"))
            with db.session() as s:
                oligomer = get_oligomer(s, row["oligomer_uid"])
                parameters = {"folder_pattern": pattern, "root": preview["root"], "name_used": row["name_used"]}
                if geometry:
                    parameters["geometry"] = geometry
                if module == "dft":
                    parameters["orbital_table"] = payload.get("orbital_table", "last")
                run_obj = store_parse_result(
                    s, settings, oligomer, parsed, file_roles=roles, parameters=parameters,
                    software=software_from_metadata(module, parsed.metadata), source_dir=str(folder),
                    copy_files=payload.get("copy_files", True), job_uid=ctx.job_uid,
                    structure_check=compare_formula(oligomer.formula, elements),
                )
                if run_obj.status != "completed":
                    problems += 1
                line = f"{row['polymer']} N={row['n_units']}: {run_obj.status} ({run_obj.uid})"
            ctx.log(line)
            ctx.progress(i, f"{row['polymer']} N={row['n_units']}")
        missing = preview["n_total"] - preview["n_found"] - preview["n_ambiguous"] - preview["n_outside"]
        if missing:
            ctx.log(f"{missing} oligômero(s) sem pasta correspondente — nada foi importado para eles.")
        with db.session() as s:
            versions = version_divergences(s, get_project(s, payload["project_uid"]).id)
        for line in versions:
            ctx.log(line)
        return ("completed_with_warnings"
                if (problems or missing or preview["n_ambiguous"] or preview["n_outside"] or versions) else "completed")

    return run


def import_uploaded_files(db: Database, settings: Settings, oligomer_uid: str, module: str,
                          files: dict[str, Path], parameters: dict | None = None) -> str:
    """Importa arquivos enviados pela interface para um oligômero específico."""

    from ..parsers import orca, stda, xtb
    from ..parsers.common import read_text

    parameters = dict(parameters or {})
    elements = None
    if module == "xtb":
        parsed = xtb.parse_xtb_run(files.get("main_out"), files.get("props_out"), files.get("opt_xyz"))
        if files.get("opt_xyz"):
            elements = elements_from_xyz(files["opt_xyz"])
    elif module == "stda":
        if not files.get("spectrum_dat"):
            raise ServiceError("Envie o arquivo *_spectrum.dat do sTDA.")
        parsed = stda.parse_stda_run(files["spectrum_dat"], files.get("stda_out"))
    elif module == "tddft":
        if not files.get("tddft_out"):
            raise ServiceError("Envie a saída ORCA do TD-DFT (*.out).")
        parsed = orca.parse_orca_tddft(files["tddft_out"])
        elements = elements_from_orca_echo(orca.extract_input_echo(read_text(files["tddft_out"])))
    elif module == "dft":
        if not files.get("orca_out"):
            raise ServiceError("Envie a saída ORCA do DFT (*.out).")
        parsed = orca.parse_orca_dft(files["orca_out"], orbital_table=parameters.get("orbital_table", "last"))
        parameters.setdefault("orbital_table", "last")
    else:
        raise ServiceError(f"O módulo '{module}' não aceita importação de saídas.")

    with db.session() as s:
        oligomer = get_oligomer(s, oligomer_uid)
        run = store_parse_result(
            s, settings, oligomer, parsed, file_roles=files, parameters=parameters,
            software=software_from_metadata(module, parsed.metadata), source_dir=None, copy_files=True,
            job_uid=None, structure_check=compare_formula(oligomer.formula, elements),
        )
        return run.uid


# --------------------------------------------------------------------------- #
# Descritores RDKit / Mordred (calculados pela aplicação)
# --------------------------------------------------------------------------- #

def task_descriptors(db: Database, settings: Settings):
    def run(ctx: JobContext, payload: dict) -> str:
        from ..chem._rdkit import Chem, require_rdkit
        from ..descriptors import mordred_descriptors, rdkit_descriptors

        require_rdkit()
        modules = [m for m in payload.get("modules", ["rdkit"]) if m in ("rdkit", "mordred")]
        if "mordred" in modules:
            mordred_descriptors.require_mordred()
        uids = payload["oligomer_uids"]
        ctx.set_total(len(uids) * len(modules))
        done = 0
        problems = 0
        for uid in uids:
            with db.session() as s:
                oligomer = get_oligomer(s, uid)
                label = f"{oligomer.template.monomer.name} N={oligomer.n_units}"
                smiles = oligomer.smiles
                oligomer_id = oligomer.id
            for module in modules:
                done += 1
                if not smiles:
                    ctx.log(f"{label}: oligômero sem estrutura válida — {module} ignorado.")
                    problems += 1
                    ctx.progress(done)
                    continue
                with db.session() as s:
                    software = (rdkit_descriptors if module == "rdkit" else mordred_descriptors).software()
                    run_obj = CalculationRun(
                        oligomer_id=oligomer_id, module=module, mode="computed", status="running",
                        parameters={"input": "SMILES do oligômero", "structure": "2D"},
                        software=software, protocol_signature=protocol_signature(module, software, {}, {}),
                        job_uid=ctx.job_uid, started_at=utcnow(), polycalc_version=__version__,
                    )
                    s.add(run_obj)
                    s.flush()
                    run_id, run_uid, signature = run_obj.id, run_obj.uid, run_obj.protocol_signature
                try:
                    mol = Chem.MolFromSmiles(smiles)
                    calc_error = ""
                    if module == "rdkit":
                        values = rdkit_descriptors.calculate(mol)
                    else:
                        values, calc_error = mordred_descriptors.calculate(mol)
                    n_missing = sum(1 for v in values if v.value is None)
                    with db.session() as s:
                        s.bulk_save_objects([
                            Result(run_id=run_id, oligomer_id=oligomer_id, module=module, key=v.name, value=v.value,
                                   unit=None, status="ok" if v.value is not None else "missing",
                                   reason_type=v.reason_type, reason=(v.reason or None) and v.reason[:500])
                            for v in values
                        ])
                        run_obj = s.get(CalculationRun, run_id)
                        run_obj.run_metadata = {"n_descriptors": len(values), "n_missing": n_missing,
                                                "calculator_error": calc_error or None}
                        if calc_error:
                            run_obj.status = "failed"
                            run_obj.errors = [calc_error]
                        else:
                            run_obj.status = "completed"
                            if n_missing:
                                run_obj.warnings = [f"{n_missing} descritor(es) sem valor; motivos registrados por descritor."]
                        run_obj.finished_at = utcnow()
                        if run_obj.status != "failed":
                            olig = s.get(Oligomer, oligomer_id)
                            _supersede_previous(s, olig, module, signature, run_id)
                    ctx.log(f"{label}: {module} {len(values)} descritores, {n_missing} ausentes ({run_uid}).")
                except Exception as exc:
                    problems += 1
                    with db.session() as s:
                        run_obj = s.get(CalculationRun, run_id)
                        run_obj.status = "failed"
                        run_obj.errors = [f"{type(exc).__name__}: {exc}"]
                        run_obj.finished_at = utcnow()
                    ctx.log(f"{label}: {module} falhou — {exc}")
                ctx.progress(done, f"{label} · {module}")
        return "completed_with_warnings" if problems else "completed"

    return run


# --------------------------------------------------------------------------- #
# Serialização
# --------------------------------------------------------------------------- #

def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _start_sensitivity(info: object) -> dict | None:
    """Só os campos do relatório, com número finito ou None e nota curta (o metadado vem de arquivo importado)."""
    if not isinstance(info, dict) or info.get("state") not in ("ok", "incomplete"):
        return None
    count = info.get("n_torsions")
    note = info.get("note")
    return {"state": info["state"], "shift_deg": _number(info.get("shift_deg")),
            "n_torsions": count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else None,
            "dihedral_mean_abs_deg": _number(info.get("dihedral_mean_abs_deg")),
            "dihedral_max_abs_deg": _number(info.get("dihedral_max_abs_deg")),
            "delta_energy_kcal_mol": _number(info.get("delta_energy_kcal_mol")),
            "delta_gap_eV": _number(info.get("delta_gap_eV")),
            "note": note[:200] if isinstance(note, str) else None}


def _characterization(info: object) -> dict | None:
    if not isinstance(info, dict) or info.get("state") not in ("minimum", "not_minimum", "uncharacterized"):
        return None
    raw = info.get("origin")
    origin: dict = raw if isinstance(raw, dict) else {}
    sha, stage, matches = origin.get("sha256"), origin.get("stage"), origin.get("matches_source")
    return {"state": info["state"], "label": str(info.get("label") or ""),
            "origin_stage": stage if isinstance(stage, str) else None,
            "origin_sha256": sha if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha) else None,
            "origin_matches": matches if isinstance(matches, bool) else None}


# Pedido 0320, itens 4b e 5b: outra estrutura do mesmo oligômero no mesmo nível (pacote com os dois padrões
# conformacionais) e a diferença de energia e de gap contra a mais baixa. Só onde a energia total compara estruturas.
# DFTB+ fica de fora: a assinatura dele (nome e versão) não separa parametrização nem método, e duas estruturas em
# níveis diferentes sairiam comparadas (Censor #97).
SAME_LEVEL_KEYS = {"xtb": ("total_energy_Eh", "hl_gap_eV"), "dft": ("final_energy_Eh", "gap_eV")}
_PATTERN_SUFFIX = re.compile(r" \| padrão: (anti|syn)\Z")
# A escada automática do SCF (diagnose: SlowConv, depois VerySlowConv, com o bloco %scf dela) só ajuda a convergir:
# não muda o nível, então sai da chave que junta as estruturas (Censor #97). A assinatura guardada não muda.
_SCF_LADDER_WORD = re.compile(r"(?<!\S)(?:Very)?SlowConv(?!\S)", re.I)
_SCF_LADDER_BLOCK = re.compile(r"%scf(?: (?:MaxIter (?:500|1000)|DIISMaxEq 15|directresetfreq 1))+ end(?!\S)", re.I)


def _level_key(module: str, base: str) -> str:
    if module != "dft":
        return base
    parts = [" ".join(_SCF_LADDER_BLOCK.sub(" ", _SCF_LADDER_WORD.sub(" ", part)).split()) for part in base.split(" | ")]
    return " | ".join(part for part in parts if part)


def _pattern_of(run: CalculationRun) -> tuple[str, str] | None:
    m = _PATTERN_SUFFIX.search(run.protocol_signature or "")
    return (run.protocol_signature[: m.start()], m.group(1)) if m and run.protocol_signature else None


def _ok_value(run: CalculationRun, key: str) -> float | None:
    for r in run.results:
        if r.key == key and r.status == "ok" and isinstance(r.value, (int, float)) and not isinstance(r.value, bool) \
                and math.isfinite(r.value):
            return float(r.value)
    return None


def _finite(value: float | None) -> float | None:
    # Diferença de dois valores finitos pode estourar (±1e308 num arquivo forjado): inf não passa no JSON da resposta
    return value if value is not None and math.isfinite(value) else None


def same_level(runs: list[CalculationRun]) -> dict[str, dict]:
    """``{uid: {"pattern", "lowest", "rows"}}`` dos cálculos que têm outra estrutura do mesmo oligômero no mesmo nível.

    Mesmo nível = mesmo módulo e mesma assinatura do protocolo, tirando o padrão conformacional (e, no DFT, a escada
    automática do SCF); ficam de fora os
    cálculos que falharam, os substituídos e os sem energia. ``rows`` em ordem de energia, cada uma com a energia
    relativa à mais baixa (kcal/mol), o gap e a diferença de gap contra a mais baixa (eV)."""
    groups: dict[tuple, list[tuple[CalculationRun, str, float, float | None]]] = {}
    for run in runs:
        keys = SAME_LEVEL_KEYS.get(run.module)
        found = _pattern_of(run)
        if keys is None or found is None or run.superseded or run.status == "failed":
            continue
        energy = _ok_value(run, keys[0])
        if energy is None:
            continue
        groups.setdefault((run.oligomer_id, run.module, _level_key(run.module, found[0])), []).append(
            (run, found[1], energy, _ok_value(run, keys[1])))
    out: dict[str, dict] = {}
    for members in groups.values():
        if len({pattern for _, pattern, _, _ in members}) < 2:
            continue
        members.sort(key=lambda m: (m[2], m[1]))  # empate: anti antes de syn, sempre
        e0, g0 = members[0][2], members[0][3]
        rows = [{"uid": run.uid, "pattern": pattern, "energy_rel_kcal_mol": _finite((energy - e0) * EH_TO_KCAL_MOL),
                 "gap_eV": gap, "delta_gap_eV": None if gap is None or g0 is None else _finite(gap - g0)}
                for run, pattern, energy, gap in members]
        for i, (run, pattern, _, _) in enumerate(members):
            out[run.uid] = {"pattern": pattern, "lowest": i == 0, "rows": rows}
    return out


def same_level_of(s: Session, run: CalculationRun) -> dict | None:
    """``same_level`` de um cálculo, com os do mesmo oligômero e módulo lidos do banco."""
    if run.module not in SAME_LEVEL_KEYS or _pattern_of(run) is None:
        return None
    siblings = list(s.scalars(select(CalculationRun).where(CalculationRun.oligomer_id == run.oligomer_id,
                                                           CalculationRun.module == run.module)))
    return same_level(siblings).get(run.uid)


def run_dict(run: CalculationRun, deep: bool = False) -> dict:
    o = run.oligomer
    data = {
        "uid": run.uid, "module": run.module, "mode": run.mode, "status": run.status,
        "superseded": run.superseded, "protocol_signature": run.protocol_signature,
        "parameters": run.parameters, "software": run.software, "warnings": run.warnings or [],
        "errors": run.errors or [], "source_dir": run.source_dir, "job_uid": run.job_uid,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "oligomer_uid": o.uid, "polymer": o.template.monomer.name, "variant": o.template.monomer.variant,
        "n_units": o.n_units, "n_results": len(run.results), "n_states": len(run.states),
        # selo "método efetivo ≠ pedido": avisos do programa que trocaram ou desligaram algo da entrada
        "method_warnings": MW.effective_warnings(run.run_metadata),
        "method_warnings_info": MW.info_warnings(run.run_metadata),
        # rótulo da geometria (mínimo, não é mínimo, não caracterizada), da etapa que a otimizou
        "geometry_characterization": _characterization((run.run_metadata or {}).get("geometry_characterization")),
        # teste de sensibilidade à partida (opção da etapa xTB): deslocada − controle
        "start_sensitivity": _start_sensitivity((run.run_metadata or {}).get("start_sensitivity")),
    }
    if deep:
        data["metadata"] = run.run_metadata
        data["files"] = [
            {"role": f.role, "original_path": f.original_path, "stored_path": f.stored_path, "sha256": f.sha256,
             "size_bytes": f.size_bytes} for f in run.files
        ]
        limit = 400 if run.module != "mordred" else 2000
        data["results"] = [
            {"key": r.key, "value": r.value, "unit": r.unit, "status": r.status, "reason_type": r.reason_type,
             "reason": r.reason, "source_file": r.source_file, "derived_from": r.derived_from}
            for r in run.results[:limit]
        ]
        data["states"] = [
            {"state": st.state, "energy_eV": st.energy_eV, "wavelength_nm": st.wavelength_nm,
             "oscillator_strength": st.oscillator_strength, "transition": st.transition}
            for st in sorted(run.states, key=lambda x: x.state)
        ]
    return data


def reprocess_method_warnings(s: Session, project_uid: str | None = None) -> dict[str, int]:
    """Reclassifica avisos de método já gravados: limpa selos falsos sem apagar o aviso do registro."""

    stmt = select(CalculationRun)
    if project_uid is not None:
        project = get_project(s, project_uid)
        stmt = (
            stmt.join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
            .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
            .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
            .where(MonomerUnit.project_id == project.id)
        )
    checked = updated = cleared = kept = 0
    for run in s.scalars(stmt):
        checked += 1
        changed, meta, warnings, status = MW.reclassify_record(run.run_metadata, run.warnings, run.status)
        if not changed:
            continue
        run.run_metadata = meta
        run.warnings = warnings
        run.status = status
        updated += 1
        if meta.get("method_warnings"):
            kept += 1
        else:
            cleared += 1
    if updated:
        s.flush()
    return {"checked": checked, "updated": updated, "cleared": cleared, "kept": kept}
