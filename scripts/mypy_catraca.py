"""Catraca dos erros de tipo tolerados no ``mypy.ini`` (upgrade v1.1, lacuna 4).

Os módulos com ``ignore_errors = True`` no ``mypy.ini`` não quebram o ``mypy`` normal, mas também escondem erro NOVO.
Este script roda o mypy sem essas exceções, conta os erros de cada módulo tolerado e falha se algum passar do número
registrado na linha ``# erros tolerados: N`` da sua seção. Módulos fora da lista continuam cobrados pelo ``mypy`` normal.

Uso (na raiz do repositório)::

    python scripts/mypy_catraca.py

Ao corrigir erros num módulo, baixe o N dele; ao zerar, tire a seção do ``mypy.ini``.

Seções de bibliotecas de fora só passam se estiverem em ``EXTERNAS_PERMITIDAS`` (hoje só ``[mypy-rdkit.*]``): ler uma
biblioteca como sem tipos também deixa de checar as chamadas do PolyCalc a ela, então cada uma precisa de revisão.
``ignore_errors`` só vale numa seção ``polycalc.*`` com limite; em qualquer outro lugar (inclusive em ``[mypy]``), falha.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CONFIG = RAIZ / "mypy.ini"
SECAO = re.compile(r"^\[mypy-(?P<mod>[\w.]+)\]\s*$")
EXTERNAS_PERMITIDAS = {"rdkit.*"}  # stubs incompletos do RDKit (lote 4); acrescentar só com revisão
EXTERNA = re.compile(r"^\[mypy-(?P<mod>(?!polycalc\b)[A-Za-z_]\w*(?:\.\w+)*(?:\.\*)?)\]\s*$")
LIMITE = re.compile(r"^#\s*erros tolerados:\s*(?P<n>\d+)\s*$")
ERRO = re.compile(r"^(?P<arq>[^:\n]+\.py):\d+(?::\d+){0,3}: error:", re.MULTILINE)
RESUMO = re.compile(r"^Found (?P<n>\d+) errors? in", re.MULTILINE)


def ler_config(texto: str) -> tuple[str, dict[str, int]]:
    """Devolve a config sem as seções tolerantes e o limite de erros de cada módulo tolerado."""
    saida: list[str] = []
    limites: dict[str, int] = {}
    atual: str | None = None
    externa: str | None = None
    for linha in texto.splitlines():
        e = EXTERNA.match(linha)
        if e:
            if e["mod"] not in EXTERNAS_PERMITIDAS:
                raise SystemExit(f"mypy.ini: seção externa fora da lista permitida: {linha.strip()}")
            atual, externa = None, e["mod"]
            saida.append(linha)
            continue
        m = SECAO.match(linha)
        if m:
            atual, externa = m["mod"], None
            continue
        if linha.startswith("[mypy-"):
            raise SystemExit(f"mypy.ini: seção que a catraca não entende (curinga?): {linha.strip()}")
        if linha.startswith("["):
            atual = externa = None
        if atual is None and linha.strip().lower().startswith("ignore_errors"):  # o mypy ignora maiúsculas
            raise SystemExit(f"mypy.ini: ignore_errors só vale numa seção polycalc.* com limite: [{externa or 'mypy'}]")
        if atual is None:
            saida.append(linha)
            continue
        n = LIMITE.match(linha.strip())
        if n:
            limites[atual] = int(n["n"])
        elif linha.strip() and not linha.strip().startswith("#") and linha.replace(" ", "") != "ignore_errors=True":
            raise SystemExit(f"mypy.ini: a seção [mypy-{atual}] tem uma opção além de ignore_errors: {linha.strip()}")
    return "\n".join(saida) + "\n", limites


def contar_erros(saida: str) -> Counter[str]:
    """Erros por módulo; falha se a soma não bater com o "Found N errors" do mypy (formato de saída mudou?)."""
    contagem = Counter(modulo(m["arq"]) for m in ERRO.finditer(saida))
    resumo = RESUMO.search(saida)
    esperado = int(resumo["n"]) if resumo else 0
    if sum(contagem.values()) != esperado:
        raise SystemExit(f"catraca: li {sum(contagem.values())} erros, o mypy diz {esperado}; formato de saída mudou?")
    return contagem


def modulo(arquivo: str) -> str:
    partes = Path(arquivo).with_suffix("").parts
    if "src" in partes:
        partes = partes[partes.index("src") + 1:]
    if partes and partes[-1] == "__init__":
        partes = partes[:-1]
    return ".".join(partes)


def main() -> int:
    config, limites = ler_config(CONFIG.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "mypy.ini"
        cfg.write_text(config, encoding="utf-8")
        proc = subprocess.run([sys.executable, "-m", "mypy", "--config-file", str(cfg)],
                              cwd=RAIZ, capture_output=True, text=True, check=False)
    if proc.returncode not in (0, 1):
        print(proc.stdout + proc.stderr)
        return proc.returncode
    contagem = contar_erros(proc.stdout)

    secoes = set(re.findall(r"^\[mypy-(polycalc(?:\.\w+)*)\]", CONFIG.read_text(encoding="utf-8"), re.MULTILINE))
    faltando = sorted(secoes - set(limites))
    if faltando:
        print("mypy.ini: falta '# erros tolerados: N' em: " + ", ".join(faltando))
        return 1

    falhou = False
    for mod in sorted(contagem):
        if mod not in limites:
            continue  # o mypy normal já cobra este módulo
        if contagem[mod] > limites[mod]:
            falhou = True
            print(f"ERRO {mod}: {contagem[mod]} erros de tipo, limite {limites[mod]}")
            for linha in proc.stdout.splitlines():
                if ": error:" in linha and modulo(linha.split(":", 1)[0]) == mod:
                    print("   " + linha)
    for mod in sorted(limites):
        if contagem[mod] < limites[mod]:
            print(f"aviso {mod}: {contagem[mod]} erros, limite {limites[mod]}; baixe o limite no mypy.ini")
    total, teto = sum(contagem[m] for m in limites), sum(limites.values())
    print(f"catraca de tipos: {total} erros tolerados (teto {teto}) em {len(limites)} módulos")
    return 1 if falhou else 0


if __name__ == "__main__":
    sys.exit(main())
