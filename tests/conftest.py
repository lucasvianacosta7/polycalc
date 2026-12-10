from __future__ import annotations

import os

import shutil
from pathlib import Path

import pytest

os.environ.setdefault("POLYCALC_DESKTOP_NOTIFY", "0")  # testes não mexem na central de notificações
os.environ.setdefault("POLYCALC_WATCH_SECONDS", "0")  # nem sobem o vigia em segundo plano

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"
REFERENCE = ROOT / "reference"

# Os padrões de um laboratório NUNCA entram no git. Ficam fora do repositório e a suíte os encontra por
# POLYCALC_PRESETS_FILE (e o snapshot dos valores esperados por POLYCALC_PRESETS_GOLDEN, padrão: schema_golden.json na
# mesma pasta). Sem o arquivo, a suíte roda com os padrões neutros e pula só o que depende desses valores.
from polycalc import presets as _presets  # noqa: E402
import json as _json  # noqa: E402

PRESETS_FILE = Path(os.environ["POLYCALC_PRESETS_FILE"]) if os.environ.get("POLYCALC_PRESETS_FILE") else None
PRESETS_GOLDEN = (Path(os.environ["POLYCALC_PRESETS_GOLDEN"]) if os.environ.get("POLYCALC_PRESETS_GOLDEN")
                  else (PRESETS_FILE.with_name("schema_golden.json") if PRESETS_FILE else None))
HAS_LAB_PRESETS = bool(PRESETS_FILE and PRESETS_FILE.is_file())
_REPO_PRESETS = _json.loads(PRESETS_FILE.read_text(encoding="utf-8")) if HAS_LAB_PRESETS else None
if _REPO_PRESETS:
    _presets.apply(_REPO_PRESETS)
requires_lab_presets = pytest.mark.skipif(not HAS_LAB_PRESETS,
                                          reason="padrões do laboratório fora do git: defina POLYCALC_PRESETS_FILE")


@pytest.fixture(autouse=True)
def _cool_machine(monkeypatch):
    """A admissão do lançador local (pedido 0830, item 3a) não lê o sensor da máquina de teste: uma máquina de CI
    quente faria os testes de execução local esperarem. Quem testa a temperatura passa a leitura explicitamente."""
    from polycalc.pipeline import admission
    monkeypatch.setattr(admission, "THERMAL_ROOT", Path(__file__).parent / "sem_sensor_termico")
    yield


@pytest.fixture(autouse=True)
def _lab_presets():
    """Cada teste começa com os padrões do laboratório, mesmo que um anterior tenha aberto um app sem eles."""
    if _REPO_PRESETS:
        _presets.apply(_REPO_PRESETS)
    else:
        _presets.reset()
    yield


@pytest.fixture()
def neutral_presets():
    """Para testes que conferem os padrões neutros: vale também quando a suíte roda com um pacote de padrões."""
    _presets.reset()
    yield
    if _REPO_PRESETS:
        _presets.apply(_REPO_PRESETS)


# Sem pacote de padrões, funcional e base do DFT/TD-DFT são escolha obrigatória do usuário. Os testes que montam um
# pacote completo fazem essa escolha explicitamente, com valores genéricos de teste (não são padrão do PolyCalc).
# Só preenche o que está vazio: com um pacote de padrões ativo, os valores dele continuam valendo.
TEST_CHOICES = {"functional": "PBE0", "basis": "def2-SVP"}


def with_user_choices(config: dict) -> dict:
    stages = config.setdefault("stages", {})
    for sid in ("dft", "tddft"):
        prm = stages.setdefault(sid, {}).setdefault("params", {})
        for key, value in TEST_CHOICES.items():
            if prm.get(key) is None:
                prm[key] = value
    return config

try:
    import rdkit  # noqa: F401

    HAS_RDKIT = True
except ImportError:
    HAS_RDKIT = False

try:
    import mordred  # noqa: F401

    HAS_MORDRED = True
except ImportError:
    HAS_MORDRED = False


REFERENCE_RDKIT = "2025.09.3"

# E10-S01 (ADR-005): partes da suíte que dependem de ferramentas de Unix. No Windows elas são puladas
# com o motivo escrito; o que elas verificam (scripts bash do cluster, links simbólicos) é conferido no Unix.
requires_bash = pytest.mark.skipif(
    shutil.which("bash") is None,
    reason="bash não encontrado: o script verificado é o do cluster/Unix (conferido no macOS/Linux)")


def make_symlink(link: Path, target: Path, *, is_dir: bool = False) -> None:
    """Cria um link simbólico ou pula o teste quando o sistema não permite (Windows sem modo desenvolvedor)."""
    try:
        link.symlink_to(target, target_is_directory=is_dir)
    except OSError as exc:
        pytest.skip(f"links simbólicos indisponíveis neste sistema ({exc}); confinamento conferido no Unix")


def reference_env_problems(has_rdkit: bool, has_mordred: bool, rdkit_version: str | None) -> list[str]:
    """O que falta para este ser o ambiente de referência dos notebooks (AC-01-1)."""
    problems = []
    if not has_rdkit:
        problems.append("RDKit não instalado")
    elif rdkit_version != REFERENCE_RDKIT:
        problems.append(f"RDKit {rdkit_version} (a referência usa {REFERENCE_RDKIT})")
    if not has_mordred:
        problems.append("Mordred não instalado")
    return problems


def _skip_missing_chemistry(items):
    skip_rdkit = pytest.mark.skip(reason="RDKit não instalado (use o ambiente conda do environment.yml)")
    skip_mordred = pytest.mark.skip(reason="Mordred não instalado")
    for item in items:
        if "rdkit" in item.keywords and not HAS_RDKIT:
            item.add_marker(skip_rdkit)
        if "mordred" in item.keywords and not HAS_MORDRED:
            item.add_marker(skip_mordred)


@pytest.fixture()
def settings(tmp_path):
    from polycalc.config import load_settings

    return load_settings(tmp_path / "polycalc_data")


TEST_PASSWORD = "senha-de-teste-10"


def login(client, name: str = "Ana Souza", password: str = TEST_PASSWORD):
    """Cadastra (se preciso) e entra com um pesquisador de teste; o cookie fica no ``client`` (E11-S01)."""
    r = client.post("/api/auth/register", json={"name": name, "password": password})
    if r.status_code == 409:
        r = client.post("/api/auth/login", json={"name": name, "password": password})
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.fixture()
def weird_dir(tmp_path):
    """Pasta com espaço, acento e cedilha, como as do PC Windows do lab (E10-S03)."""
    folder = tmp_path / "Laboratório Polímeros" / "Meus Dados" / "Configurações"
    folder.mkdir(parents=True)
    return folder


def pytest_collection_modifyitems(config, items):
    # Um só gancho: a segunda definição escondia a primeira (ruff F811), e os testes marcados rdkit/mordred
    # não eram pulados sem RDKit/Mordred.
    _skip_missing_chemistry(items)
