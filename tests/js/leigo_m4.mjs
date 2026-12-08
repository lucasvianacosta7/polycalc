// R7 (M4): passo 3 depois do envio. DOM mínimo copiado de leigo_wizard.mjs (Sprint leigo R2).
// API falsa com dados SINTÉTICOS; o schema é o real, gravado pelo teste num arquivo.
// Uso: node leigo_m4.mjs <pasta web/assets> <schema.json>  → imprime um JSON com o que a tela fez.
import { readFileSync } from "node:fs";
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
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n.root === true; }
}
class Text extends Node { constructor(t) { super(); this.data = t; } get textContent() { return this.data; } }
class Element extends Node {
  constructor(tag) { super(); this.tagName = tag; this.attributes = {}; this.listeners = {}; this.style = {}; this.hidden = false; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) { delete this.attributes[k]; }
  get className() { return this.attributes.class || ""; }
  set className(v) { this.attributes.class = v; }
  get classList() {
    const el = this, list = () => el.className.split(/\s+/).filter(Boolean);
    return { contains: (c) => list().includes(c), add: (c) => { el.className = [...new Set([...list(), c])].join(" "); },
      remove: (c) => { el.className = list().filter((x) => x !== c).join(" "); }, toggle() {} };
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  contains(n) { while (n) { if (n === this) return true; n = n.parentNode; } return false; }
  querySelector(sel) {
    const m = /^\[data-focus="(.*)"\]$/.exec(sel);
    return m ? walk(this).find((e) => e.getAttribute("data-focus") === m[1]) || null : null;
  }
  querySelectorAll() { return []; }
  focus() { document.activeElement = this; }
  remove() { if (this.parentNode) { this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); this.parentNode = null; } }
}
globalThis.Node = Node;
globalThis.HTMLElement = Element;
const body = new Element("body"); body.root = true;
const modal = new Element("div"); modal.root = true; modal.hidden = true;
const modalBody = new Element("div"); modal.append(modalBody);
const card = new Element("div");
modal.querySelector = () => card;
let modalMounts = 0;
const realReplace = modalBody.replaceChildren.bind(modalBody);
modalBody.replaceChildren = (...items) => { modalMounts++; realReplace(...items); };
globalThis.document = {
  body, createElement: (tag) => new Element(tag), createElementNS: (_ns, tag) => new Element(tag), createTextNode: (t) => new Text(t),
  addEventListener() {}, querySelector: () => null, activeElement: null, documentElement: new Element("html"),
  getElementById: (id) => (id === "modal" ? modal : id === "modal-body" ? modalBody : new Element("div")),
};
globalThis.window = { dispatchEvent() {}, addEventListener() {}, scrollTo() {} };
globalThis.location = { hash: "#/", reload() {} };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k),
  key: (i) => [...store.keys()][i] ?? null, get length() { return store.size; } };
globalThis.sessionStorage = globalThis.localStorage;
// value e checked como propriedades, como no navegador
const realSet = Element.prototype.setAttribute;
Element.prototype.setAttribute = function (k, v) { if (k === "value") this.value = String(v); realSet.call(this, k, v); };
globalThis.setTimeout = () => 0; globalThis.clearTimeout = () => {};
globalThis.setInterval = () => 0; globalThis.clearInterval = () => {};
globalThis.requestAnimationFrame = () => 0;

const schema = JSON.parse(readFileSync(process.argv[3], "utf8"));
const errors = [];
// R7 (M4): depois de enviar, o passo 3 dizia "✓ Pronto para executar" com "Calcular" ativo e convidava a mandar o
// mesmo cálculo de novo. Aqui: SMILES com pontas (prévia sintética), envio, "Enviado" e botão parado; mudou a
// molécula, volta "Calcular". Dados sintéticos; nenhuma janela de envio de verdade.
const sentBodies = [];
const REMOTE = process.argv[4] === "remote";  // computador de cálculo padrão (envio) ou só o pacote
function route(url, body) {
  if (url === "/api/pipeline/schema") return schema;
  if (url === "/api/projects") return [{ uid: "PRJ-1", name: "Polímero 1" }];
  if (url === "/api/pipeline/preflight") return { errors: [], warnings: [] };
  if (url === "/api/pipeline" && body) { sentBodies.push(body); return { uid: "PIPE-M4" }; }
  if (url === "/api/structures/preview") {
    return { valid: true, kind: "wildcard_smiles", summary: { warnings: [] }, depiction: { svg: "", width: 10, height: 10, atoms: [] },
      repeat_unit: { template_smiles: body?.smiles || "", tail_atom_idx: 0, head_atom_idx: 1 } };
  }
  if (url === "/api/structures/side-chains") {
    const one = { depiction: { svg: "" }, formula: "C4H2S", n_heavy_atoms: 5 };
    return { full: one, capped: one, capped_h: one, has_side_chains: false };
  }
  if (url.startsWith("/api/environment/profiles")) return { profiles: REMOTE ? [{ name: "calc", scheduler: "none" }] : [] };
  if (url === "/api/environment/where-to-run") return REMOTE ? { choice: "remote", profile: "calc", missing_local: [] } : { choice: "package" };
  if (url.startsWith("/api/notifications") || url.startsWith("/api/pipeline?")) return [];
  return {};
}
globalThis.fetch = async (url, opts = {}) => {
  const b = JSON.stringify(route(String(url), opts.body ? JSON.parse(opts.body) : null));
  return { status: 200, ok: true, text: async () => b, json: async () => JSON.parse(b) };
};
const late = [];
process.on("unhandledRejection", (err) => late.push(String(err)));  // a janela do envio (showPipeline) fica fora
const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };
const fire = async (el, type) => {
  for (const fn of el.listeners[type] || []) {
    try { await fn({ target: el, preventDefault() {}, stopPropagation() {} }); } catch (err) { errors.push(String(err)); }
  }
};
const settle = () => new Promise((r) => setImmediate(r));
const assets = path.resolve(process.argv[2]);
const { viewPipeline } = await import(pathToFileURL(path.join(assets, "pipeline.js")).href);
const app = new Element("main"); app.root = true;
await viewPipeline(app, { pollers: new Set() });
await settle(); await settle();
globalThis.setTimeout = (fn) => { fn(); return 0; };  // o debounce roda na hora
const smi = walk(app).find((e) => e.tagName === "textarea" || (e.tagName === "input" && e.id === "pc-smiles"));
const runBtn = () => walk(app).find((e) => e.tagName === "button" && ["Calcular", "Enviado", "Gerar pacote", "Pacote gerado"].includes(e.textContent));
smi.value = "[*:1]c1ccc([*:2])s1"; await fire(smi, "input"); await settle(); await settle();
const out = { before: { text: runBtn()?.textContent, disabled: !!runBtn()?.disabled } };
await fire(runBtn(), "click"); await settle(); await settle(); await settle();
out.sent = sentBodies.length;
out.after = { text: runBtn()?.textContent, disabled: !!runBtn()?.disabled,
  done: REMOTE ? app.textContent.includes("✓ Enviado.") && app.textContent.includes("Acompanhar o envio")
    : app.textContent.includes("✓ Pacote gerado.") && app.textContent.includes("Abrir o pacote"),
  pronto: app.textContent.includes("Pronto para executar") };
smi.value = "[*:1]c1ccc([*:2])o1"; await fire(smi, "input"); await settle(); await settle();
out.changed = { text: runBtn()?.textContent, disabled: !!runBtn()?.disabled, done: /✓ (Enviado|Pacote gerado)\./.test(app.textContent) };
console.log(JSON.stringify({ ...out, errors }));
