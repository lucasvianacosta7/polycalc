// Liberação à mão de uma geometria reprovada no portão de frequências: formulário do diagnóstico num DOM mínimo,
// com API falsa de dados FICTÍCIOS. O botão só acende com motivo escrito; o pedido leva oligômero, etapa e motivo.
// Uso: node liberar_geometria.mjs <pasta web/assets> [modo] [origem[:empty]]  → imprime um JSON com o que a tela fez.
// Com RULE=swap_reject no ambiente, a geometria liberável é a de uma troca recusada (texto próprio do formulário).
// Com origem (modo pacote: package, zip, folder, gone), só conta formulários e diz o aviso de qual pasta foi lida.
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

// ---- API falsa ----
const posts = [];
const ITEM = (rule, extra) => ({ rule, auto: false, title: "Geometria reprovada", mol_dir: "MOL_FICT_N1", stage: "xtb",
  file: "01_xtb/polycalc_freq.log", explanation: "x", evidence: "POLYCALC_FREQ_REJECT", fix: "y", manual: [], ...extra });
const DIAG = { diagnoses: [ITEM(process.env.RULE || "freq_reject", { releasable: true }), ITEM("freq_reject", { mol_dir: "MOL_FICT_N2", releasable: false }),
  ITEM("scf", { auto: true })], plan: { fixed: [], manual: [], changes: [] }, auto_fix: false, auto_left: 0, corrections: [] };
const [sourceArg, emptyArg] = (process.argv[4] || "").split(":");
if (sourceArg) DIAG.source = sourceArg;
if (emptyArg === "empty") DIAG.diagnoses = [];
let failPost = null;
globalThis.fetch = async (url, opts = {}) => {
  let status = 200, data;
  if (opts.method === "POST") {
    posts.push({ url, body: JSON.parse(opts.body) });
    if (failPost) { status = 400; data = { error: { message: failPost } }; }
    else data = { released: true, record: { rerun: ["MOL_FICT_N1/01_xtb", "MOL_FICT_N1/04_dft"] } };
  } else if (url === "/api/pipeline/PIPE-FICT/diagnosis") data = DIAG;
  else throw new Error(`rota não prevista no teste: ${url}`);
  const b = JSON.stringify(data);
  return { status, ok: status < 400, text: async () => b, json: async () => JSON.parse(b) };
};

const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };
const find = (root, pred) => walk(root).filter(pred);

const assets = path.resolve(process.argv[2]);
const { diagnosisSection } = await import(pathToFileURL(path.join(assets, "diagnosis.js")).href);
let reopened = 0;
const mode = process.argv[3] || "remote";
const host = diagnosisSection({ uid: "PIPE-FICT", status: "failed", mode }, () => { reopened++; });
await settle(); await settle();

const out = {};
const forms = find(host, (e) => e.tagName === "textarea");
out.forms = forms.length;
if (sourceArg) {
  const note = find(host, (e) => e.getAttribute("data-source") !== null);
  out.source = note.length ? { kind: note[0].getAttribute("data-source"), text: note[0].textContent } : null;
  out.notes = note.length;
  out.sourceClass = note.length ? note[0].className : null;
  console.log(JSON.stringify(out));
  process.exit(0);
}
const area = forms[0];
const button = find(host, (e) => e.tagName === "button" && e.textContent === "Liberar e seguir")[0];
const label = find(host, (e) => e.tagName === "label")[0];
const hintOf = () => find(host, (e) => e.getAttribute("id") === area.getAttribute("aria-describedby"))[0].textContent;
out.textarea = { id: area.getAttribute("id"), maxlength: area.getAttribute("maxlength"),
  label: label.textContent, labelFor: label.getAttribute("for"), undo: host.textContent.includes("Não há como desfazer") };
out.hint = { start: hintOf() };
out.summary = find(host, (e) => e.tagName === "summary").map((e) => e.textContent);
out.placeholder = area.getAttribute("placeholder");
out.intro = find(host, (e) => e.tagName === "details").flatMap((d) => d.childNodes)
  .filter((e) => e.tagName === "p" && e.className === "small").map((e) => e.textContent);
out.disabled = { start: button.disabled };
area.value = "   curto   ";
await area.fire("input");
out.disabled.short = button.disabled;
out.hint.short = hintOf();
area.value = "  nove letr  ";
await area.fire("input");
out.hint.one = hintOf();
area.value = "  Motivo fictício do protocolo  ";
await area.fire("input");
out.disabled.long = button.disabled;
out.hint.long = hintOf();

failPost = "Sem motivo escrito";
await button.fire("click");
out.afterError = { disabled: button.disabled, toast: toastEl.textContent, role: toastEl.getAttribute("role"), reopened,
  button: button.textContent };
failPost = null;
await button.fire("click");
out.posts = posts;
out.afterSuccess = { toast: toastEl.textContent, reopened };
console.log(JSON.stringify(out));
