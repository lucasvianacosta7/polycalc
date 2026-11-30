"""Biblioteca de manuais: catálogo, extração, índice, busca, arquivo local e trechos no diagnóstico (sem rede)."""
import json
import re

import pytest

from polycalc import manuals as M
from polycalc.manuals import library as L


def _fake_manual(home, entry_id, program, files):
    """Monta na biblioteca um manual 'baixado' (como faria o download) e indexa."""
    folder = L.library_dir(home) / entry_id
    folder.mkdir(parents=True)
    metas = []
    for name, fmt, text in files:
        (folder / name).write_text(text, encoding="utf-8")
        metas.append({"path": name, "format": fmt, "link": f"https://exemplo.org/{name}", "bytes": len(text), "sha256": "x"})
    entry = {"id": entry_id, "program": program, "name": f"{program} — manual", "version": "1", "stages": [], "license": "t",
             "redistribute": True, "home": None, "source": {"type": "file"}}
    (folder / "manifest.json").write_text(json.dumps({"entry": entry, "files": metas}), encoding="utf-8")
    return L.index_entry(home, entry_id)


def test_catalog_is_well_formed():
    entries = M.catalog()
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids)) and {"orca-6.1", "xtb-docs", "std2", "dftbplus", "torque", "slurm"} <= set(ids)
    for e in entries:
        src = e["source"]
        if src["type"] == "crawl":
            assert src["start"].startswith(src["base"]) and src["base"].startswith("https://")
            re.compile(src["include"])
        urls = [src.get("url")] + [f["url"] for f in src.get("files", [])]
        assert all(u.startswith("https://") for u in urls if u), e["id"]
        if src["type"] == "github":
            re.compile(src["include"])
        assert e["program"] in {p for ps in M.STAGE_PROGRAMS.values() for p in ps} | {"crest"}, e["id"]


def test_extractors_split_by_section():
    md = L.extract_text_markup("# Otimização\nUse --opt tight.\n\n## Ciclos\nO --cycles limita.\n", "md")
    assert [s for s, _, _ in md] == ["Otimização", "Ciclos"]
    rst = L.extract_text_markup("Geometry Optimization\n=====================\n\nThe optimizer ANCopt.\n", "rst")
    assert rst[0][0] == "Geometry Optimization" and "ANCopt" in rst[0][2]
    page = L.extract_html("<html><nav>menu</nav><h2>Options</h2><p>--mem-per-cpu sets memory</p><script>x()</script></html>")
    assert page[-1][0] == "Options" and "mem-per-cpu" in page[-1][2] and "menu" not in page[-1][2] and "x()" not in page[-1][2]
    man = L.extract_troff('.TH qsub 1\n.SH NAME\nqsub \\- submit pbs job\n.SH OPTIONS\n.B \\-l\nresource_list mem=\n')
    assert [s for s, _, _ in man] == ["NAME", "OPTIONS"] and "submit pbs job" in man[0][2] and "-l" in man[1][2]
    long = L._split("s", "p. 1", "\n\n".join(["palavra " * 60] * 10))
    assert len(long) > 1 and all(len(b) <= L.CHUNK_MAX for _, _, b in long)


def test_query_terms_drop_noise_and_translate():
    terms = L.query_terms("ERROR: the SCF did not converge after 125 iterations — convergência /tmp/x")
    assert "scf" in terms and "converge" in terms and "the" not in terms and "125" not in terms and "convergence" in terms


def test_index_search_filter_and_local_file(tmp_path):
    home = tmp_path
    n = _fake_manual(home, "orca-x", "orca", [("m.md", "md", "# SCF Convergence\nUse SlowConv and increase MaxIter in %scf.\n\n"
                                                          "# TD-DFT\nSet nroots in the %tddft block.\n")])
    _fake_manual(home, "xtb-x", "xtb", [("x.rst", "rst", "Optimization\n============\n\nThe --cycles flag limits optimization cycles.\n")])
    assert n == 2
    hits = M.search(home, "SCF not converged MaxIter")
    assert hits and hits[0]["entry"] == "orca-x" and hits[0]["section"] == "SCF Convergence" and "[[" in hits[0]["snippet"]
    assert M.search(home, "nroots", programs=["xtb"]) == []
    assert M.search(home, "ciclos de otimização", programs=["xtb"])[0]["entry"] == "xtb-x"
    assert hits[0]["local"] == "/api/manuals/file/orca-x/m.md"
    assert L.local_file(home, "orca-x", "m.md").name == "m.md"
    for bad in ("../xtb-x/x.rst", "manifest.json", "/etc/passwd"):
        with pytest.raises(FileNotFoundError):
            L.local_file(home, "orca-x", bad)
    st = {m["id"]: m for m in M.status(home)}
    assert st["orca-6.1"]["downloaded"] is False
    L.remove(home, "orca-x")
    assert M.search(home, "SlowConv") == []


def test_excerpts_for_stage_and_empty_library(tmp_path):
    assert M.excerpts_for(tmp_path, "dft", "SCF NOT CONVERGED") == []
    _fake_manual(tmp_path, "torque-x", "torque", [("qsub.1", "troff", ".SH OPTIONS\n.B mem\nmaximum amount of physical memory used by the job\n")])
    assert M.excerpts_for(tmp_path, None, "job exceeded memory limit")[0]["entry"] == "torque-x"
    assert M.excerpts_for(tmp_path, "dft", "job exceeded memory limit") == []
    assert M.excerpts_for(tmp_path, None, "job exceeded memory limit", scheduler="slurm") == []
    assert M.excerpts_for(tmp_path, None, "job exceeded memory limit", scheduler="pbs")[0]["entry"] == "torque-x"


def test_import_user_file(tmp_path):
    src = tmp_path / "Meu manual.md"
    src.write_text("# Fila\nO nó tem 128 GB de memória.\n", encoding="utf-8")
    r = M.import_file(tmp_path / "home", src, "Cluster!", name="Guia do cluster")
    assert r["id"] == "local-cluster-meu-manual" and r["chunks"] == 1
    assert any(m["id"] == r["id"] for m in M.status(tmp_path / "home"))


def test_ai_prompt_carries_manual_text():
    from polycalc.pipeline.ai_help import build_prompt

    diag = {"diagnoses": [{"rule": "scf", "title": "SCF", "evidence": "SCF NOT CONVERGED", "targets": ["dft"],
                           "manual": [{"title": "ORCA 6.1 — manual", "location": "p. 42", "text": "Use SlowConv."}]}]}
    prompt = build_prompt(diag, {"stages": {"dft": {"params": {"scf": "TightSCF"}}}})
    assert "[ORCA 6.1 — manual, p. 42]" in prompt and "Use SlowConv." in prompt


def test_manuals_api(settings, tmp_path):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from tests.conftest import login

    client = TestClient(create_app(settings, hosts={"testserver"}))
    login(client)
    _fake_manual(settings.home, "orca-x", "orca", [("m.md", "md", "# SCF\nSlowConv helps convergence.\n")])
    r = client.get("/api/manuals/search", params={"q": "SlowConv", "stage": "dft"})
    assert r.status_code == 200 and r.json()["results"][0]["entry"] == "orca-x"
    f = client.get("/api/manuals/file/orca-x/m.md")
    assert f.status_code == 200 and "SlowConv" in f.text and "Content-Security-Policy" not in f.headers
    assert client.get("/api/manuals/file/orca-x/..%2Fmanifest.json").status_code == 404
    assert client.post("/api/manuals/download", json={"ids": ["nao-existe"]}).status_code >= 400
    assert any(m["id"] == "orca-6.1" for m in client.get("/api/manuals").json()["manuals"])


def test_crawl_follows_only_internal_pages(monkeypatch):
    pages = {"https://d.org/m/index.html": b'<a href="contents/a.html">a</a><a href="https://x.org/y.html">x</a>',
             "https://d.org/m/contents/a.html": b'<a href="b.html#s">b</a><a href="../index.html">i</a>',
             "https://d.org/m/contents/b.html": b"<h2>B</h2><p>texto</p>"}
    monkeypatch.setattr(L, "_fetch", lambda url: pages[url])
    files = L._crawl({"start": "https://d.org/m/index.html", "base": "https://d.org/m/", "include": r"^contents/.*\.html$",
                      "delay_s": 0})
    assert [f["url"] for f in files] == list(pages) and all(f["format"] == "html" for f in files)


def test_index_and_toc_pages_are_recognized():
    index = "\n".join(f"Basis Sets {chr(65 + i % 26)},{100 + i}" for i in range(40))
    toc = "\n".join(f"{i}.1 Section . . . . . . . . . . {i * 3}" for i in range(12))
    prose = "The SCF converged after 10 cycles, which took 3 s. See section 4.2, page 12."
    assert L.looks_like_index(index) and L.looks_like_index(toc) and not L.looks_like_index(prose)
