"""Auditoria de conteúdo e checagem pré-push sobre todos os commits a enviar (revisão de segurança B5)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "installer" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "installer"))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(ROOT / "installer"))
    return mod


audit = _load("audit_release")

# Regras privadas SINTÉTICAS (as reais ficam fora do git): provam o mecanismo sem trazer vocabulário de ninguém.
PRIVATE_RULES = {
    "block": [
        {"id": "nome_de_polimero", "regex": "\\bPOLIMERO-SECRETO-[0-9]+\\b", "why": "nome interno (sintético)"},
        {"id": "proveniencia_privada", "regex": "\\bGRUPO-X \\(", "why": "proveniência privada (sintético)"},
    ],
    "warn": [{"id": "sigla_interna", "regex": "\\bGRUPO-X\\b", "why": "sigla (sintético)"}],
    "repo_forbidden_paths": [{"id": "pasta_interna", "regex": "(^|/)interno/", "why": "pasta interna (sintético)"}],
}


@pytest.fixture()
def private_rules(tmp_path, monkeypatch):
    path = tmp_path / "regras_privadas.json"
    path.write_text(json.dumps(PRIVATE_RULES), encoding="utf-8")
    monkeypatch.setenv(audit.PRIVATE_ENV, str(path))
    return path


def _shipped_files() -> list[tuple[str, bytes]]:
    """O que o código-fonte do programa leva (pacotes de src/ + web/, migrações .mako e catálogos)."""
    base = ROOT / "src"
    out = []
    for f in (base / "polycalc").rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts and f.suffix in (".py", ".js", ".css", ".html", ".json", ".mako"):
            out.append((str(f.relative_to(base)), f.read_bytes()))
    return out


def test_shipped_code_passes_the_content_audit():
    report = audit.audit_files(_shipped_files())
    assert report["ok"], report["blocks"][:5]


@pytest.mark.parametrize("name,content,rule", [
    ("polycalc/x.py", b"KEY = '-----BEGIN OPENSSH PRIVATE KEY-----'\n", "chave_privada"),
    ("polycalc/x.py", b"senha = 'Lab#2026segredo'\n", "senha_no_codigo"),
    ("polycalc/x.py", b"t = 'ghp_" + b"a" * 36 + b"'\n", "token_github"),
    ("polycalc/x.py", b"HOST = 'hpc01.fisica.exemplo.br'\n", "host_academico"),
    ("polycalc/x.py", b"# ver amostra_4.out\n", "arquivo_de_dados"),
    ("polycalc/dados.csv", b"a,b\n", "dados_ou_resultados"),
    ("presets/presets.json", b"{}", "pacote_de_padroes"),
    ("tests/test_x.py", b"", "testes"),
    ("polycalc/chave.pem", b"", "chaves_ou_segredos"),
    ("polycalc/web/assets/pipeline.js.orig", b"// copia\n", "sobra_de_patch"),  # Custos (#62): sobra de patch
])
def test_planted_sensitive_content_blocks_publication(name, content, rule):
    report = audit.audit_files([*_shipped_files(), (name, content)])
    assert not report["ok"] and rule in {b["id"] for b in report["blocks"]}


def test_audit_cli_exit_code_for_wheel(tmp_path):
    ok = tmp_path / "polycalc-1.1.0-py3-none-any.whl"
    with zipfile.ZipFile(ok, "w") as zf:
        zf.writestr("polycalc/__init__.py", '__version__ = "1.1.0"\n')
    assert audit.main([str(ok), "--list", str(tmp_path / "lista.txt")]) == 0
    assert "polycalc/__init__.py" in (tmp_path / "lista.txt").read_text()
    bad = tmp_path / "polycalc-1.2.0-py3-none-any.whl"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("polycalc/__init__.py", "senha = 'Lab#2026segredo'\n")
    assert audit.main([str(bad)]) == 1


@pytest.mark.parametrize("content,rule", [
    (b"PuTTY-User-Key-File-3: ssh-ed25519\n", "chave_putty"),
    (b"HOST = 'no18.hpc.exemplo.br'\n", "host_academico"),
    (b"HOST = '192.168.0.12'\n", "ip_privado"),
    (b"DATA = '/home/fulano/dados'\n", "caminho_pessoal"),
    (b"CONTATO = 'alguem@lab.org'\n", "email"),
    (b"K = 'AIza" + b"a" * 35 + b"'\n", "chave_google"),
    (b"T = 'eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.abc'\n", "jwt"),
])
def test_extra_secret_and_host_patterns_block(content, rule):
    report = audit.audit_files([*_shipped_files(), ("polycalc/x.py", content)])
    assert not report["ok"] and rule in {b["id"] for b in report["blocks"]}


def test_interface_examples_are_allowed():
    blocks = audit.audit_text('placeholder: "voce@instituicao.br" e "cluster.universidade.br"')
    assert not blocks


# --------------------------------------------------------------------------- #
# Checagem pré-push sobre todos os commits a enviar (revisão de segurança B5)
# --------------------------------------------------------------------------- #

def _git(cwd: Path, *args: str) -> str:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x",
           "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"), "HOME": str(cwd)}
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


def _commit_files(repo: Path, files: dict[str, str], msg: str) -> str:
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture()
def git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    base = _commit_files(repo, {"src/polycalc/__init__.py": '__version__ = "1.0.0"\n'}, "base")
    return repo, base


@pytest.mark.parametrize("rel,content,expected_id", [
    ("presets/presets.json", '{"format": "polycalc-presets/1"}', "pacote_de_padroes"),
    ("tests/fixtures/schema_a85a1a5_golden.json", "{}", "snapshot_golden"),
    ("tests/reference/novo.csv", "a,b\n1,2\n", "dados_em_tests_reference"),
    ("src/polycalc/x.py", "# POLIMERO-SECRETO-7 test\n", "nome_de_polimero"),
    ("interno/notas.md", "texto\n", "pasta_interna"),
    ("tests/fixtures/saida.trj", "x\n", "dados_ou_resultados"),
    ("src/polycalc/secret.py", "K = 'AIza" + "a" * 35 + "'\n", "chave_google"),
    ("src/polycalc/web/assets/pipeline.js.rej", "@@ -1 +1 @@\n", "sobra_de_patch"),  # Custos (#62)
])
def test_pre_push_blocks_all_commits_in_range_even_when_head_is_clean(git_repo, private_rules, rel, content,
                                                                       expected_id):
    """revisão de segurança B5: se o 1º commit a enviar tiver conteúdo proibido e o 2º parecer limpo, o range inteiro ainda bloqueia."""
    repo, base = git_repo
    _commit_files(repo, {rel: content}, "commit proibido")
    head = _commit_files(repo, {"README.md": "atualização inofensiva\n"}, "commit limpo por cima")
    report = audit.audit_repo_commits(repo, [(base, head)])
    assert not report["ok"] and report["commits"] == 2
    assert expected_id in {b["id"] for b in report["blocks"]}


def test_pre_push_allows_clean_commits_and_ignores_deletions(git_repo, private_rules):
    repo, base = git_repo
    head = _commit_files(repo, {"src/polycalc/clean.py": "x = 1 + 1\n", "docs/GUIA.md": "Texto neutro.\n"}, "limpo")
    report = audit.audit_repo_commits(repo, [(base, head)])
    assert report["ok"] and report["commits"] == 1
    # Alterar um arquivo já herdado que tinha texto legado não bloqueia quando a linha nova é limpa, mas bloqueia se a linha nova vazar
    old = _commit_files(repo, {".gitignore": "# POLIMERO-SECRETO-1 legado\n"}, "legado")
    ok_edit = _commit_files(repo, {".gitignore": "# POLIMERO-SECRETO-1 legado\npresets/\n"}, "append limpo")
    assert audit.audit_repo_commits(repo, [(old, ok_edit)])["ok"]
    bad_edit = _commit_files(repo, {".gitignore": "# POLIMERO-SECRETO-1 legado\npresets/\n# POLIMERO-SECRETO-2 novo\n"}, "append proibido")
    bad = audit.audit_repo_commits(repo, [(ok_edit, bad_edit)])
    assert not bad["ok"] and bad["blocks"][0]["line"] == 3


def test_pre_push_cli_stdin_and_install_hook(git_repo, private_rules, monkeypatch):
    repo, base = git_repo
    head = _commit_files(repo, {"presets/presets.json": "{}"}, "com presets")
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {head} refs/heads/main {base}\n"))
    assert audit.main(["--repo", str(repo), "--pre-push"]) == 1

    hook = audit.install_pre_push_hook(repo)
    assert hook.is_file() and (os.name == "nt" or os.access(hook, os.X_OK))
    assert "--pre-push" in hook.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Regras privadas, --tree e falha fechada
# --------------------------------------------------------------------------- #

def test_private_rules_block_and_the_public_csv_names_pass(private_rules):
    rules = audit.load_rules()
    assert rules["private_loaded"]
    assert {b["id"] for b in audit.audit_text("benchmark POLIMERO-SECRETO-3", rules=rules)} == {"nome_de_polimero"}
    assert {b["id"] for b in audit.audit_text("SRC = 'GRUPO-X (2026)'", rules=rules)} == {"proveniencia_privada"}
    assert not audit.audit_text("P3HT, PTQ10, PM6 e D18", rules=rules)


def test_public_rules_alone_do_not_know_private_vocabulary(monkeypatch):
    monkeypatch.delenv(audit.PRIVATE_ENV, raising=False)
    rules = audit.load_rules()
    assert not rules["private_loaded"] and not audit.audit_text("POLIMERO-SECRETO-3", rules=rules)


def test_tree_audits_every_tracked_file_tests_included(git_repo, private_rules):
    repo, _ = git_repo
    assert audit.audit_tree(repo)["ok"]
    _commit_files(repo, {"tests/test_y.py": "# POLIMERO-SECRETO-9\n", "exemplos/polimeros_teste.csv": "a,b\n"}, "x")
    report = audit.audit_tree(repo)
    assert not report["ok"] and [(b["id"], b["path"]) for b in report["blocks"]] == [("nome_de_polimero", "tests/test_y.py")]
    _commit_files(repo, {"exemplos/outro.csv": "a,b\n"}, "segundo csv")
    assert ("dados_ou_resultados", "exemplos/outro.csv") in {(b["id"], b["path"]) for b in audit.audit_tree(repo)["blocks"]}


def test_tree_pre_push_and_hook_fail_closed_without_private_rules(git_repo, monkeypatch, capsys):
    repo, base = git_repo
    monkeypatch.delenv(audit.PRIVATE_ENV, raising=False)
    assert audit.main(["--repo", str(repo), "--tree"]) == 2
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {base} refs/heads/main {'0' * 40}\n"))
    assert audit.main(["--repo", str(repo), "--pre-push"]) == 2
    assert audit.main(["--repo", str(repo), "--install-hook"]) == 2
    assert "regras privadas" in capsys.readouterr().err
    with pytest.raises(audit.PrivateRulesMissing):
        audit.audit_tree(repo)


def test_tree_cli_with_private_rules_file(git_repo, private_rules, monkeypatch):
    repo, _ = git_repo
    monkeypatch.delenv(audit.PRIVATE_ENV, raising=False)
    assert audit.main(["--repo", str(repo), "--tree", "--private-rules", str(private_rules)]) == 0
