// Rótulo do botão de reenvio do Diagnóstico conforme o que o plano corrige, num DOM mínimo e com API falsa de dados
// FICTÍCIOS. Sem nada a corrigir (ocupado, sem resultado), o botão diz "Tentar de novo", não "Corrigir e reenviar".
// Uso: node diagnostico_botao.mjs <pasta web/assets>  → imprime um JSON {caso: rótulo}.
import { pathToFileURL } from "node:url";
import path from "node:path";

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  append(...items) {
    for (const item of items) {
      if (item === null || item === undefined || item === false) continue;
      const n = item instanceof Node ? item : new Text(String(item));
      n.parentNode = this; this.childNodes.push(n);
    }
  }
  replaceChildren(...items) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...items); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
}
class Text extends Node { constructor(t) { super(); this.data = t; } get textContent() { return this.data; } }
class Element extends Node {
  constructor(tag) { super(); this.tagName = tag; this.attributes = {}; this.listeners = {}; this.style = {}; this.hidden = false; this.value = ""; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) { delete this.attributes[k]; }
  get disabled() { return "disabled" in this.attributes; }          // como no navegador: propriedade ↔ atributo
  set disabled(v) { if (v) this.attributes.disabled = ""; else delete this.attributes.disabled; }
  get className() { return this.attributes.class || ""; }
  set className(v) { this.attributes.class = v; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  async fire(type) { for (const fn of this.listeners[type] || []) await fn({ target: this }); }
}
globalThis.Node = Node;
globalThis.HTMLElement = Element;
const toastEl = new Element("div");
globalThis.document = {
  createElement: (tag) => new Element(tag), createElementNS: (_ns, tag) => new Element(tag), createTextNode: (t) => new Text(t),
  addEventListener() {}, querySelector: () => null, getElementById: (id) => (id === "toast" ? toastEl : new Element("div")),
};
globalThis.window = { dispatchEvent() {}, addEventListener() {} };
globalThis.setTimeout = () => 0;
globalThis.clearTimeout = () => {};
const settle = () => new Promise((r) => setImmediate(r));

const ITEM = (rule, auto = true) => ({ rule, auto, title: rule, mol_dir: "MOL_FICT_N1", stage: "xtb", file: "01_xtb/x.log",
  explanation: "x", evidence: "y", fix: "z", manual: [], data: rule === "step_failed" ? { code: 1, skipped: ["stda", "tddft"] } : {} });
const CASES = {
  no_result: [["no_result"], []],
  busy_no_result: [["busy", "no_result"], []],
  no_result_scf: [["no_result", "orca_scf"], []],
  with_manual: [["no_result"], ["freq_reject"]],
};
// Histórico de reenvios: o servidor manda "what" em palavras da tela; registro antigo sem ele mostra as regras.
const HISTORY = [
  { at: "2026-01-01T00:00:00+00:00", auto: false, rules: ["freq_release"], rerun: ["MOL_FICT_N1/01_xtb"], attempt: "t1",
    what: "geometria liberada à mão (MOL_FICT_N1 · xtb), motivo: motivo fictício de teste" },
  { at: "2026-01-02T00:00:00+00:00", auto: true, rules: ["no_result"], rerun: ["MOL_FICT_N1/01_xtb"], attempt: "t2" },
];
let current = null;
globalThis.fetch = async (url, opts = {}) => {
  if (opts.method === "POST" && url.endsWith("/retry")) {
    const r = JSON.stringify({ retried: true });
    return { status: 200, ok: true, text: async () => r, json: async () => JSON.parse(r) };
  }
  if (!url.endsWith("/diagnosis")) throw new Error(`rota não prevista no teste: ${url}`);
  const [fixed, manual] = CASES[current];
  const data = { diagnoses: [...fixed.map((r) => ITEM(r)), ...manual.map((r) => ITEM(r, false))],
    plan: { fixed: fixed.map((r) => ITEM(r)), manual: manual.map((r) => ITEM(r, false)), changes: [] },
    auto_fix: false, auto_left: 0, corrections: current === "with_history" ? HISTORY : [] };
  const b = JSON.stringify(data);
  return { status: 200, ok: true, text: async () => b, json: async () => JSON.parse(b) };
};
const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };

const assets = path.resolve(process.argv[2]);
const { diagnosisSection, skippedText } = await import(pathToFileURL(path.join(assets, "diagnosis.js")).href);
const out = {};
for (const name of Object.keys(CASES)) {
  current = name;
  const host = diagnosisSection({ uid: "PIPE-FICT", status: "failed" }, () => {});
  await settle(); await settle();
  out[name] = walk(host).filter((e) => e.tagName === "button").map((e) => e.textContent)[0];
}
// Modo pacote: nada é reenviado daqui; o botão gera o pacote novo (Venustas, #68).
out.package = {};
for (const name of Object.keys(CASES)) {
  current = name;
  const host = diagnosisSection({ uid: "PIPE-FICT", status: "failed", mode: "package" }, () => {});
  await settle(); await settle();
  out.package[name] = walk(host).filter((e) => e.tagName === "button").map((e) => e.textContent)[0];
}
current = "with_history";
CASES.with_history = CASES.no_result;
{
  const host = diagnosisSection({ uid: "PIPE-FICT", status: "failed" }, () => {});
  await settle(); await settle();
  out.history = walk(host).filter((e) => e.tagName === "li").map((e) => e.textContent);
  delete CASES.with_history;
}
// Falha num passo intermediário: a tela diz quais etapas foram puladas; sem correção automática, não há botão de reenvio.
CASES.step_failed = [[], ["step_failed"]];
current = "step_failed";
{
  const host = diagnosisSection({ uid: "PIPE-FICT", status: "failed" }, () => {});
  await settle(); await settle();
  out.step_failed = { skipped: walk(host).filter((e) => e.getAttribute("data-skipped") !== null).map((e) => e.textContent),
    buttons: walk(host).filter((e) => e.tagName === "button").map((e) => e.textContent) };
  delete CASES.step_failed;
}
const STEP = (skipped) => ({ rule: "step_failed", data: { skipped } });
out.skipped_text = { none: skippedText(STEP([])), one: skippedText(STEP(["stda"])), two: skippedText(STEP(["stda", "tddft"])),
  three: skippedText(STEP(["dft", "tddft", "md"])), other_rule: skippedText({ rule: "unknown", data: {} }),
  no_data: skippedText({ rule: "step_failed" }) };
// O aviso depois do clique: no modo pacote nada roda aqui, o pacote novo fica para baixar.
out.toast = {};
for (const mode of ["remote", "package"]) {
  current = "no_result";
  const host = diagnosisSection({ uid: "PIPE-FICT", status: "failed", mode }, () => {});
  await settle(); await settle();
  await walk(host).filter((e) => e.tagName === "button")[0].fire("click");
  await settle();
  out.toast[mode] = globalThis.document.getElementById("toast").textContent;
}
console.log(JSON.stringify(out));

