"""R7 (teste leigo): visor de arquivos sem caminho pessoal, pontas pelo teclado, aviso de ponta em CH3 e aviso de que
o andamento remoto só é conferido com o envio aberto. Dados fictícios."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"

SCRIPT = """
class El {
  constructor(tag) { this.tagName = tag; this.attributes = {}; this.listeners = {}; this.children = []; this.style = {}; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); }
  append(...items) { this.children.push(...items); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
globalThis.Node = El;
globalThis.document = { addEventListener() {}, createElement: (t) => new El(t), createElementNS: (_n, t) => new El(t),
  createTextNode: (t) => t };
globalThis.window = { addEventListener() {} };
const { moleculeViewer, hidePaths } = await import(UI);
const { methylEnd } = await import(PIPELINE);
const atom = (idx, total_hs, is_aromatic) => ({ idx, symbol: "C", total_hs, is_aromatic, x: idx * 20, y: 10, map_number: 0 });
const atoms = [atom(0, 3, false), atom(1, 1, true), atom(2, 0, false)];
const picked = [];
const view = moleculeViewer({ svg: "", width: 100, height: 40, atoms },
  { selectable: [0, 1], selection: { tail: 1 }, onPick: (i) => picked.push(i), interactive: true });
const walk = (el, out = []) => { if (el instanceof El) { out.push(el); el.children.forEach((c) => walk(c, out)); } return out; };
const circles = walk(view).filter((e) => e.tagName === "circle");
const keys = circles.map((c) => ({ tab: c.getAttribute("tabindex"), role: c.getAttribute("role"), label: c.getAttribute("aria-label") }));
let prevented = 0;
for (const c of circles) for (const key of ["Enter", " ", "a"]) {
  for (const fn of c.listeners.keydown || []) fn({ key, preventDefault: () => { prevented++; } });
}
const pv = (list, kind = "smiles") => ({ kind, depiction: { atoms: list } });
const aliphatic = atoms.map((a) => ({ ...a, is_aromatic: false }));
console.log(JSON.stringify({ keys, picked, prevented,
  warn: [methylEnd(pv(atoms), { tail: 0, head: 1 }), methylEnd(pv(atoms), { tail: 1, head: null }),
    methylEnd(pv(aliphatic), { tail: 0, head: 1 }), methylEnd(pv(atoms, "wildcard_smiles"), { tail: 0, head: 1 })],
  shown: hidePaths("program call : /home/fulano/prog/bin/xtb geom.xyz\\nhome directory: /home/fulano/prog") }));
"""


def test_keyboard_ends_methyl_warning_and_program_output(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    script = tmp_path / "r7.mjs"
    script.write_text(SCRIPT.replace("import(UI)", f"import({json.dumps((ASSETS / 'ui.js').as_uri())})")
                      .replace("import(PIPELINE)", f"import({json.dumps((ASSETS / 'pipeline.js').as_uri())})"),
                      encoding="utf-8")
    out = json.loads(subprocess.run([node, str(script)], capture_output=True, text=True, check=True, timeout=60).stdout)
    # só os átomos que podem receber conexão entram na ordem do Tab
    assert [k["tab"] for k in out["keys"]] == ["0", "0", None]
    assert out["keys"][0]["role"] == "button" and out["keys"][0]["label"].startswith("Átomo C0")
    assert "cauda" in out["keys"][1]["label"]
    assert out["picked"] == [0, 0, 1, 1] and out["prevented"] == 4
    assert out["warn"] == [True, False, False, False]
    assert "fulano" not in out["shown"] and "/home" not in out["shown"] and "program call" in out["shown"]


def test_file_viewer_hides_paths_and_remote_wait_says_how_results_arrive():
    pipeline = (ASSETS / "pipeline.js").read_text(encoding="utf-8")
    assert 'h("pre", { class: "code" }, hidePaths(text))' in pipeline
    assert 'h("pre", { class: "code" }, text)' not in pipeline
    # R7 (G1): sem fila, o servidor segue o envio com a janela fechada; com fila, e-mail ou consulta automática
    assert "o PolyCalc continua conferindo sozinho" in pipeline and "e-mail da fila" in pipeline
    states = (ASSETS / "states.js").read_text(encoding="utf-8")
    assert "só confere o andamento por ela" not in states   # R7 (G1): não é mais verdade
    assert "confere o andamento sozinho" in states
