"""Núcleo do "Atualizar" por tags assinadas."""

from __future__ import annotations

import json
import os

import pytest

from .lab_git_helper import HAS_TOOLS, Origin, make_lab, run

pytestmark = pytest.mark.skipif(not HAS_TOOLS or os.name == "nt", reason="precisa de git e ssh-keygen (Linux/macOS)")


@pytest.fixture()
def origin(tmp_path):
    return Origin(tmp_path)


def boot(tmp_path, origin, **kw):
    lab_git, lab, url = make_lab(tmp_path, origin, **kw)
    return lab_git, lab, lab.bootstrap(url)


def test_bootstrap_installs_the_newest_signed_tag_as_a_clean_worktree(tmp_path, origin):
    origin.release("v1.0.0")
    c2 = origin.release("v1.1.0")
    lab_git, lab, out = boot(tmp_path, origin)
    assert out["tag"] == "v1.1.0" and out["commit"] == c2 and out["verified"] == "ssh-tag"
    target = lab.versions / "v1.1.0"
    assert (target / "src" / "polycalc" / "__init__.py").read_text().startswith('__version__ = "1.1.0"')
    assert json.loads((target / ".polycalc-install.json").read_text())["commit"] == c2
    lab_git.check_worktree(target, c2)
    refs = run(lab.repo, "git", "for-each-ref", "--format=%(refname)")
    assert "refs/heads" not in refs and "refs/tags/v1.1.0" in refs  # revisão de segurança B3: só tags, sem ramos


def test_check_finds_only_newer_and_never_downgrades(tmp_path, origin):
    c1 = origin.release("v1.0.0")
    lab_git, lab, _ = boot(tmp_path, origin)
    assert lab.check(current_commit=c1, current_version="1.0.0", highest="1.0.0")["newer"] is False
    origin.release("v0.9.0")  # número menor publicado depois
    assert lab.check(current_commit=c1, current_version="1.0.0", highest="1.0.0")["newer"] is False
    c2 = origin.release("v1.2.0")
    info = lab.check(current_commit=c1, current_version="1.0.0", highest="1.0.0")
    assert info["tag"] == "v1.2.0" and info["commit"] == c2
    # depois de voltar para a 1.0.0, a maior já aplicada (1.2.0) segura o piso: nada abaixo dela
    origin.release("v1.1.5")
    assert lab.check(current_commit=c1, current_version="1.0.0", highest="1.2.0")["newer"] is False


@pytest.mark.parametrize("case,code", [
    ("unsigned_annotated", "UPDATE_BAD_SIGNATURE"),
    ("lightweight", "UPDATE_UNSIGNED"),
    ("other_key", "UPDATE_BAD_SIGNATURE"),
])
def test_tags_without_a_trusted_signature_are_refused(tmp_path, origin, case, code):
    c1 = origin.release("v1.0.0")
    lab_git, lab, _ = boot(tmp_path, origin)
    origin.commit_version("1.1.0")
    if case == "unsigned_annotated":
        origin.tag("v1.1.0", sign=False)
    elif case == "lightweight":
        origin.tag("v1.1.0", annotated=False)
    else:
        origin.tag("v1.1.0", key=origin.new_key("intruso"))
    with pytest.raises(lab_git.LabGitError) as exc:
        lab.check(current_commit=c1, current_version="1.0.0", highest="1.0.0")
    assert exc.value.code == code
    assert not (lab.versions / "v1.1.0").exists()


def test_renamed_signed_tag_is_refused(tmp_path, origin):
    """revisão de segurança M3: uma tag assinada antiga publicada com outro nome não vale (campo tag ≠ nome da ref)."""
    c1 = origin.release("v1.0.0")
    lab_git, lab, _ = boot(tmp_path, origin)
    origin.commit_version("1.0.1")
    origin.tag("v1.0.1")
    tag_obj = run(origin.dir, "git", "rev-parse", "refs/tags/v1.0.1")
    run(origin.dir, "git", "update-ref", "refs/tags/v9.9.9", tag_obj)  # mesmo objeto assinado, nome novo
    with pytest.raises(lab_git.LabGitError) as exc:
        lab.check(current_commit=c1, current_version="1.0.0", highest="1.0.0")
    assert exc.value.code == "UPDATE_TAG_RENAMED"


def test_moved_tag_is_refused(tmp_path, origin):
    origin.release("v1.0.0")
    c11 = origin.release("v1.1.0")
    lab_git, lab, _ = boot(tmp_path, origin)
    origin.commit_version("1.1.0", extra={"src/polycalc/x.py": "MAL = 1\n"})
    run(origin.dir, "git", "tag", "-d", "v1.1.0")
    origin.tag("v1.1.0")  # mesma tag, outro commit, assinada de novo
    with pytest.raises(lab_git.LabGitError) as exc:
        lab.check(current_commit=c11, current_version="1.1.0", highest="1.1.0")
    assert exc.value.code in ("UPDATE_TAG_MOVED",)


def test_rewritten_history_is_refused(tmp_path, origin):
    c1 = origin.release("v1.0.0")
    lab_git, lab, _ = boot(tmp_path, origin)
    run(origin.dir, "git", "checkout", "-q", "--orphan", "outro")
    origin.release("v2.0.0")  # não descende da 1.0.0
    with pytest.raises(lab_git.LabGitError) as exc:
        lab.check(current_commit=c1, current_version="1.0.0", highest="1.0.0")
    assert exc.value.code == "UPDATE_NOT_FAST_FORWARD"


def test_needing_newer_runtime_is_refused_without_importing_new_code(tmp_path, origin):
    c1 = origin.release("v1.0.0")
    lab_git, lab, _ = boot(tmp_path, origin)
    origin.release("v1.1.0", runtime=2, behavior="hang")
    with pytest.raises(lab_git.LabGitError) as exc:
        lab.check(current_commit=c1, current_version="1.0.0", highest="1.0.0")
    assert exc.value.code == "UPDATE_NEEDS_RUNTIME" and not (lab.versions / "v1.1.0").exists()


@pytest.mark.parametrize("problem", ["missing", "loose_mode"])
def test_trust_file_missing_or_open_refuses_everything(tmp_path, origin, problem):
    origin.release("v1.0.0")
    lab_git, lab, url = make_lab(tmp_path, origin)
    if problem == "missing":
        lab.trust.unlink()
    else:
        lab.trust.chmod(0o644)
    with pytest.raises(lab_git.LabGitError) as exc:
        lab.bootstrap(url)
    assert exc.value.code == "UPDATE_NO_TRUST"


def test_trust_comes_only_from_the_lab_file_not_from_repo_config(tmp_path, origin):
    """revisão de segurança M2: um allowedSignersFile na config do repo.git (ou do usuário) não substitui o do lab."""
    c1 = origin.release("v1.0.0")
    lab_git, lab, _ = boot(tmp_path, origin)
    intruso = origin.new_key("intruso")
    fake = tmp_path / "fake_signers"
    fake.write_text(origin.allowed_signers(intruso))
    run(lab.repo, "git", "config", "gpg.ssh.allowedSignersFile", str(fake))
    origin.commit_version("1.1.0")
    origin.tag("v1.1.0", key=intruso)
    with pytest.raises(lab_git.LabGitError) as exc:
        lab.check(current_commit=c1, current_version="1.0.0", highest="1.0.0")
    assert exc.value.code == "UPDATE_BAD_SIGNATURE"


def test_prepare_refuses_a_dirty_or_moved_worktree(tmp_path, origin):
    origin.release("v1.0.0")
    lab_git, lab, out = boot(tmp_path, origin)
    target = lab.versions / "v1.0.0"
    (target / "src" / "polycalc" / "__init__.py").write_text("editado à mão\n")
    with pytest.raises(lab_git.LabGitError) as exc:
        lab_git.check_worktree(target, out["commit"])
    assert exc.value.code == "UPDATE_DIRTY"


def test_cli_prints_json_and_fails_closed(tmp_path, origin):
    c1 = origin.release("v1.0.0")
    lab_git, lab, url = make_lab(tmp_path, origin)
    assert lab_git.main(["--root", str(lab.root), "bootstrap", "--url", url]) == 0
    origin.release("v1.1.0", key=origin.new_key("intruso"))
    assert lab_git.main(["--root", str(lab.root), "check", "--current-commit", c1, "--current-version", "1.0.0"]) == 2


@pytest.mark.parametrize("url,ok", [
    ("https://github.com/dono/polycalc.git", True),
    ("git@github.com:dono/polycalc.git", True),
    ("ssh://git@github.com/dono/polycalc.git", True),
    ("http://github.com/dono/polycalc.git", False),
    ("git://github.com/dono/polycalc.git", False),
    ("ext::sh -c touch% /tmp/x", False),
    ("https://github.com/dono/polycalc.git --upload-pack=x", False),
    ("-uhttps://github.com/x", False),
    ("relativo/pasta", False),
    ("ssh://-oProxyCommand=x@github.com/dono/polycalc.git", False),
    ("-oProxyCommand=x@github.com:dono/polycalc.git", False),
    ("https://-host/dono/polycalc.git", False),
])
def test_setup_accepts_only_https_ssh_or_local_folder(url, ok):
    from .lab_git_helper import load_lab_git

    lab_git = load_lab_git()
    if ok:
        assert lab_git.check_url(url) == url
    else:
        with pytest.raises(lab_git.LabGitError):
            lab_git.check_url(url)


def test_bootstrap_refuses_bad_url_before_touching_disk(tmp_path):
    from .lab_git_helper import load_lab_git

    lab_git = load_lab_git()
    with pytest.raises(lab_git.LabGitError):
        lab_git.Lab(tmp_path / "PolyCalc").bootstrap("http://github.com/dono/polycalc.git")
    assert not (tmp_path / "PolyCalc" / "repo.git").exists()
