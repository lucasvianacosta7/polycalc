"""Leitura da dinâmica molecular do xtb (``xtb --md``): trajetória ``xtb.trj`` e bloco ``$md``.

A trajetória é um XYZ com vários quadros; a linha de comentário de cada quadro traz
``energy: <Eh>``. O intervalo entre quadros (``dump``, em fs) vem do ``md.inp`` que o PolyCalc gerou.
"""

from __future__ import annotations

import re
from pathlib import Path

from .common import FLOAT_PATTERN, ParseResult, read_text

ENERGY = re.compile(rf"energy:\s*({FLOAT_PATTERN})")
DEFAULT_DUMP_FS = 50.0  # padrão do xtb quando o bloco $md não informa


def parse_xtb_md(folder: str | Path) -> ParseResult:
    folder = Path(folder)
    result = ParseResult(module="md")
    trj = folder / "xtb.trj"
    if not trj.is_file() or trj.stat().st_size == 0:
        result.errors.append("Trajetória da dinâmica (xtb.trj) não encontrada.")
        return result
    n_atoms, energies, frames = None, [], 0
    with open(trj, encoding="utf-8", errors="replace") as handle:
        while True:
            head = handle.readline()
            if not head.strip():
                break
            try:
                count = int(head.split()[0])
            except ValueError:
                result.warnings.append("Trajetória com quadro ilegível; leitura interrompida.")
                break
            comment = handle.readline()
            atoms = [handle.readline() for _ in range(count)]
            if not atoms or not atoms[-1].strip():
                result.warnings.append("Último quadro da trajetória está incompleto (dinâmica interrompida?).")
                break
            n_atoms = n_atoms or count
            frames += 1
            match = ENERGY.search(comment)
            if match:
                energies.append(float(match.group(1)))
    if not frames:
        result.errors.append("Trajetória da dinâmica (xtb.trj) sem quadros completos.")
        return result
    inp = folder / "md.inp"
    dump = re.search(rf"^\s*dump\s*=\s*({FLOAT_PATTERN})", read_text(inp), re.M) if inp.is_file() else None
    dump_fs = float(dump.group(1)) if dump else DEFAULT_DUMP_FS
    result.files.append(str(trj))
    result.add("n_frames", frames, None, source_file="xtb.trj")
    result.add("n_atoms", n_atoms, None, source_file="xtb.trj")
    result.add("simulated_time_ps", frames * dump_fs / 1000, "ps", derived_from="quadros × intervalo de gravação")
    if energies:
        result.add("energy_first_Eh", energies[0], "Eh", source_file="xtb.trj")
        result.add("energy_last_Eh", energies[-1], "Eh", source_file="xtb.trj")
        result.add("energy_mean_Eh", sum(energies) / len(energies), "Eh", derived_from="média sobre os quadros")
    out = folder / "md.out"
    if out.is_file():
        text = read_text(out)
        version = re.search(r"xtb version (\d+\.\d+(?:\.\d+)?)", text)
        if version:
            result.metadata["xtb_version"] = version.group(1)
        if "normal termination of xtb" not in text:
            result.warnings.append("O xtb não registrou término normal da dinâmica.")
    return result
