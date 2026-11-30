"""Leitura do mypy.ini pela catraca de tipos (scripts/mypy_catraca.py). Não roda o mypy."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("mypy_catraca", RAIZ / "scripts" / "mypy_catraca.py")
assert _spec and _spec.loader
catraca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(catraca)


def test_tira_secoes_tolerantes_e_le_limites():
    texto = ("[mypy]\nfiles = src\n\n[mypy-polycalc.a.b]\n# erros tolerados: 3\nignore_errors = True\n\n"
             "[mypy-polycalc.c]\n# erros tolerados: 0\nignore_errors = True\n")
    config, limites = catraca.ler_config(texto)
    assert limites == {"polycalc.a.b": 3, "polycalc.c": 0}
    assert "ignore_errors" not in config and "[mypy-" not in config
    assert "files = src" in config


def test_recusa_opcao_alem_de_ignore_errors():
    with pytest.raises(SystemExit):
        catraca.ler_config("[mypy]\n[mypy-polycalc.a]\n# erros tolerados: 1\nignore_errors = True\ndisallow_untyped_defs = False\n")


def test_nome_do_modulo():
    assert catraca.modulo("src/polycalc/pipeline/geometry.py") == "polycalc.pipeline.geometry"
    assert catraca.modulo("src/polycalc/api/__init__.py") == "polycalc.api"


def test_mypy_ini_real_sem_modulo_tolerado():
    texto = (RAIZ / "mypy.ini").read_text(encoding="utf-8")
    config, limites = catraca.ler_config(texto)
    assert limites == {}  # lote 4: os 99 erros de 28/11 foram corrigidos
    assert not [l for l in texto.lower().splitlines() if "ignore_errors" in l and not l.lstrip().startswith("#")]


def test_secao_externa_passa_como_esta():
    config, limites = catraca.ler_config("[mypy]\nfiles = src\n\n[mypy-rdkit.*]\nfollow_imports = skip\n")
    assert limites == {}
    assert "[mypy-rdkit.*]\nfollow_imports = skip" in config


@pytest.mark.parametrize("linha", ["ignore_errors = True", "\tignore_errors = True", "IGNORE_ERRORS: true"])
def test_secao_externa_nao_esconde_erros(linha):
    with pytest.raises(SystemExit):
        catraca.ler_config(f"[mypy]\n[mypy-rdkit.*]\n{linha}\n")


def test_secao_externa_fora_da_lista_e_recusada():
    # ler o SQLAlchemy como Any esconderia erro do PolyCalc (revisão de código C1)
    with pytest.raises(SystemExit):
        catraca.ler_config("[mypy]\n[mypy-sqlalchemy.*]\nfollow_imports = skip\nfollow_imports_for_stubs = True\n")


@pytest.mark.parametrize("texto", ["[mypy]\nignore_errors = True\n", "[mypy]\nfiles = src\n  IGNORE_ERRORS: true\n"])
def test_ignore_errors_global_e_recusado(texto):
    with pytest.raises(SystemExit):
        catraca.ler_config(texto)


@pytest.mark.parametrize("secao", ["[mypy-polycalc.*]", "[mypy-*]", "[mypy-rdkit.*,polycalc.chem.*]"])
def test_curinga_que_alcanca_o_polycalc_e_recusado(secao):
    with pytest.raises(SystemExit):
        catraca.ler_config(f"[mypy]\n{secao}\nignore_errors = True\n")


def test_recusa_secao_curinga():
    with pytest.raises(SystemExit):
        catraca.ler_config("[mypy]\n[mypy-polycalc.chem.*]\n# erros tolerados: 1\nignore_errors = True\n")


def test_conta_erros_com_show_error_end():
    saida = ("src/polycalc/chem/depict.py:10:5:10:9: error: x  [arg-type]\n"
             "src/polycalc/chem/depict.py:12: error: y  [index]\n"
             "Found 2 errors in 1 file (checked 85 source files)\n")
    assert catraca.contar_erros(saida) == {"polycalc.chem.depict": 2}


def test_falha_se_a_soma_nao_bate_com_o_mypy():
    with pytest.raises(SystemExit):
        catraca.contar_erros("src/a.py: aviso de formato novo\nFound 1 error in 1 file (checked 1 source file)\n")
    assert catraca.contar_erros("Success: no issues found in 85 source files\n") == {}
