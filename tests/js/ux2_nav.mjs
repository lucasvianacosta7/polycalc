// UX v2, lote 3: menu mínimo ("Estudos" + grupo "Avançado" recolhido) e compatibilidade de rotas antigas e novas.
// Usa apenas dados SINTÉTICOS num DOM mínimo, executando o roteador real de app.js.
// Uso: node ux2_nav.mjs <pasta web>  → imprime JSON com estado do menu, trilhas e telas renderizadas.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  append(...items) {
    for (const item of items) {
      if (item === null || item === undefined || item === false) continue;
      if (Array.isArray(item)) { this.append(...item); continue; }
      const n = item instanceof Node ? item : new Text(String(item));
      n.parentNode = this; this.childNodes.push(n);
    }
  }
  replaceChildren(...items) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...items); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n.root === true; }
  get parentElement() { return this.parentNode; }   // aba Cálculos: a caixa de orbital esconde o pai
}
class Text extends Node { constructor(t) { super(); this.data = t; } get textContent() { return this.data; } }
class Element extends Node {
  constructor(tag) {
    super();
    this.tagName = tag.toLowerCase();
    this.attributes = {};
    this.dataset = {};
    this.listeners = {};
    this.style = {};
    this.hidden = false;
    this.open = false;
    this.value = "";
    this.checked = false;
    this.disabled = false;
  }
  setAttribute(k, v) {
    this.attributes[k] = String(v);
    if (k.startsWith("data-")) this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v);
    if (k === "open") this.open = true;
  }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) {
    delete this.attributes[k];
    if (k === "open") this.open = false;
  }
  get className() { return this.attributes.class || ""; }
  set className(v) { this.attributes.class = v; }
  get classList() {
    const el = this, list = () => el.className.split(/\s+/).filter(Boolean);
    return {
      contains: (c) => list().includes(c),
      add: (c) => { el.className = [...new Set([...list(), c])].join(" "); },
      remove: (c) => { el.className = list().filter((x) => x !== c).join(" "); },
      toggle: (c, force) => {
        const has = list().includes(c);
        const next = force === undefined ? !has : Boolean(force);
        if (next) el.classList.add(c); else el.classList.remove(c);
      },
    };
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatchEvent(ev) { (this.listeners[ev.type] || []).forEach((fn) => fn(ev)); }
  closest() { return new Element("div"); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  contains(el) { return walk(this).includes(el); }
  querySelectorAll(sel) {
    const df = /^\[data-focus="(.+)"\]$/.exec(sel);
    if (df) return walk(this).filter((e) => e.getAttribute("data-focus") === df[1]);
    if (sel === ".sidenav a") return walk(this).filter((e) => e.tagName === "a" && e.dataset.nav);
    if (sel === "a") return walk(this).filter((e) => e.tagName === "a");
    if (sel === "button") return walk(this).filter((e) => e.tagName === "button");
    if (sel === "input:checked") return walk(this).filter((e) => e.tagName === "input" && e.checked);
    return [];
  }
  focus() { document.activeElement = this; }
  remove() { if (this.parentNode) { this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); this.parentNode = null; } }
}

const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };
const find = (root, pred) => walk(root).filter(pred);

// Monta a casca a partir do index.html real para garantir que o teste acompanha o HTML servido.
const webDir = path.resolve(process.argv[2]);
const htmlText = fs.readFileSync(path.join(webDir, "index.html"), "utf-8");
const navMatch = htmlText.match(/<nav[^>]*aria-label="Navegação principal"[^>]*>([\s\S]*?)<\/nav>/);
if (!navMatch) throw new Error("nav principal não encontrado em index.html");

const body = new Element("body"); body.root = true;
const shell = new Element("div"); shell.setAttribute("id", "shell");
const navEl = new Element("nav"); navEl.className = "sidenav";
const advMatch = navMatch[1].match(/<details([^>]*)id="nav-advanced"([^>]*)>([\s\S]*?)<\/details>/);
const navAdv = new Element("details");
navAdv.setAttribute("id", "nav-advanced");
navAdv.open = Boolean(advMatch && /\bopen\b/.test(`${advMatch[1]} ${advMatch[2]}`));

const navBeforeAdv = advMatch ? navMatch[1].slice(0, navMatch[1].indexOf("<details")) : navMatch[1];
for (const m of navBeforeAdv.matchAll(/<a\s+href="([^"]+)"\s+data-nav="([^"]+)"[^>]*>([^<]+)<\/a>/g)) {
  const a = new Element("a");
  a.setAttribute("href", m[1]);
  a.setAttribute("data-nav", m[2]);
  a.textContent = m[3].trim();
  navEl.append(a);
}
if (advMatch) {
  for (const m of advMatch[3].matchAll(/<a\s+href="([^"]+)"\s+data-nav="([^"]+)"[^>]*>([^<]+)<\/a>/g)) {
    const a = new Element("a");
    a.setAttribute("href", m[1]);
    a.setAttribute("data-nav", m[2]);
    a.textContent = m[3].trim();
    navAdv.append(a);
  }
  navEl.append(navAdv);
}
shell.append(navEl);
body.append(shell);

const appEl = new Element("main"); appEl.setAttribute("id", "app"); body.append(appEl);
const crumbsEl = new Element("nav"); crumbsEl.setAttribute("id", "crumbs"); body.append(crumbsEl);
const bannerEl = new Element("div"); bannerEl.setAttribute("id", "banner"); body.append(bannerEl);
const envEl = new Element("span"); envEl.setAttribute("id", "env"); body.append(envEl);
const sessionMenuEl = new Element("div"); sessionMenuEl.setAttribute("id", "session-menu"); body.append(sessionMenuEl);
const themeBtn = new Element("button"); themeBtn.setAttribute("id", "theme"); body.append(themeBtn);
const menuToggle = new Element("button"); menuToggle.setAttribute("id", "menu-toggle"); body.append(menuToggle);
const backdrop = new Element("div"); backdrop.setAttribute("id", "sidebar-backdrop"); body.append(backdrop);
const modalEl = new Element("div"); modalEl.setAttribute("id", "modal"); modalEl.hidden = true;
const modalBody = new Element("div"); modalBody.setAttribute("id", "modal-body"); modalEl.append(modalBody);
modalEl.querySelector = () => new Element("div");
body.append(modalEl);
const toastEl = new Element("div"); toastEl.setAttribute("id", "toast"); toastEl.hidden = true; body.append(toastEl);

const byId = {
  shell, app: appEl, crumbs: crumbsEl, banner: bannerEl, env: envEl,
  "session-menu": sessionMenuEl, theme: themeBtn, "menu-toggle": menuToggle,
  "sidebar-backdrop": backdrop, modal: modalEl, "modal-body": modalBody,
  toast: toastEl, "nav-advanced": navAdv,
};

globalThis.Node = Node;
globalThis.HTMLElement = Element;
globalThis.document = {
  body,
  documentElement: new Element("html"),
  activeElement: null,
  createElement: (tag) => new Element(tag),
  createElementNS: (_ns, tag) => new Element(tag),
  createTextNode: (t) => new Text(t),
  getElementById: (id) => byId[id] || null,
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
  addEventListener() {},
};
const winListeners = {};
globalThis.location = { hash: "#/projects" };
globalThis.window = {
  addEventListener: (t, fn) => { (winListeners[t] ||= []).push(fn); },
  dispatchEvent: (ev) => { (winListeners[ev.type] || []).forEach((fn) => fn(ev)); },
  scrollTo() {},
  matchMedia: () => ({ matches: false }),
};
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.setInterval = () => 1;
globalThis.clearInterval = () => {};
globalThis.setTimeout = () => 1;
globalThis.clearTimeout = () => {};

// ---- API sintética ----
const apiCalls = [];
const PROJECT = {
  uid: "PRJ-SINT1", name: "Estudo Sintético", code: "S-01", purpose: "Validação de navegação",
  description: "", visibility: "lab", owner: { uid: "USR-1", name: "Pesquisador" },
  n_monomers: 1, n_oligomers: 1, n_datasets: 0, created_at: "2026-12-01T10:00:00Z",
};
const MONOMER = {
  uid: "MON-SINT1", project_uid: "PRJ-SINT1", name: "POL-A", variant: "full",
  input_smiles: "c1ccsc1", canonical_smiles: "c1ccsc1", formula: "C4H4S", input_kind: "wildcard_smiles",
  templates: [{ uid: "TPL-1", template_smiles: "[*:1]c1cc([*:2])cs1", source: "wildcard_smiles", tail_atom_idx: 0, head_atom_idx: 3, bond_type: "SINGLE", wildcard_convention: "1-2", propagation_rule: "head-tail", identity_status: "ok", identity_details: "ok", warnings: [] }],
  oligomers: [{ uid: "OLG-1", n_units: 1, status: "ok", formula: "C4H4S", molecular_weight: 84.14, inchikey: "YTPLFDKKNLWPBV-UHFFFAOYSA-N", smiles: "c1ccsc1", runs: [] }],
};
let JOBS = [];  // R7 (M1, M2): trocados no fim, para o envio em andamento
let PIPE_LIST = null;
const PIPE_FAIL = {
  uid: "PIPE-SINT1", name: "POL-A", mode: "local", status: "failed", project_uid: "PRJ-SINT1",
  errors: ["Erro sintético"], warnings: [], run_uids: [], created_at: "2026-12-01T11:00:00Z",
  enabled_stages: ["xtb"], stage_status: { POL_A_N1: { xtb: "failed" } },
};
PIPE_LIST = [PIPE_FAIL];
const SCHEMA = {
  // Mesmas etapas e o mesmo "ligado por padrão" do schema real (o atalho marcado depende disso).
  stages: [{ id: "oligomer", title: "Oligômeros", always_on: true, program: "RDKit", summary: "Gera", params: [] },
    ...["desc", "ff", "xtb", "dftb", "dft", "stda", "tddft", "md", "scan"].map((id) => ({ id, title: id, program: id, summary: id,
      params: ["dft", "tddft"].includes(id) ? [{ key: "functional", options: [] }, { key: "basis" }] : [] }))],
  default_config: { stages: { oligomer: { enabled: true, params: {} },
    ...Object.fromEntries(["desc", "ff", "xtb", "dftb", "dft", "stda", "tddft", "md", "scan"].map((id) => [id, { enabled: !["dftb", "md", "scan"].includes(id), params: {} }])) },
  execution: { mode: "package" } },
};

function respond(url, method = "GET") {
  apiCalls.push(`${method} ${url}`);
  if (url === "/api/health") return { version: "1.2.0", os: "linux", local_script: "bash", rdkit: { available: true, version: "2024" }, mordred: { available: true, version: "1.2" } };
  if (url === "/api/auth/me") return { uid: "USR-1", name: "Pesquisador", email: "pesq@exemplo.edu" };
  if (url === "/api/modules") return [{ id: "xtb", name: "xTB", mode: "import", summary: "xTB", explanation: "xTB" },
    { id: "md", name: "MD", mode: "compute", summary: "MD", explanation: "MD" }];
  if (url === "/api/notifications") return [];
  if (url === "/api/projects") return [PROJECT];
  if (url === "/api/projects/PRJ-SINT1") return PROJECT;
  if (url === "/api/projects/PRJ-SINT1/runs") return RUNS;
  if (url === "/api/runs/RUN-GEO1") return { ...RUNS[0], software: {}, parameters: {}, source_dir: null, files: [],
    metadata: {}, results: [], states: [],
    start_sensitivity: { state: "incomplete", shift_deg: 20, n_torsions: 2, note: "o controle não convergiu" } };
  if (url === "/api/projects/PRJ-SINT1/jobs") return JOBS;
  if (url === "/api/projects/PRJ-SINT1/plans") return [];
  if (url === "/api/projects/PRJ-SINT1/monomers") return [MONOMER];
  if (url === "/api/projects/PRJ-SINT1/analysis/overview") return { labels: [], polymers: [], n_values: [], variants: [], coverage: {}, default_n: 1, pending: [] };
  if (url === "/api/monomers/MON-SINT1") return MONOMER;
  if (url === "/api/projects/PRJ-SINT1/oligomers") return MONOMER.oligomers.map((o) => ({ ...o, polymer: MONOMER.name, variant: "full", warnings: [], inchikey_status: "ok" }));
  if (url === "/api/import-patterns") return Object.fromEntries(["", "xtb", "stda", "dft", "tddft"].map((m) => [m, { pattern: "*/*.out", expected_files: ["saida.out"] }]));
  if (url === "/api/projects/PRJ-SINT1/datasets") return DATASETS;
  if (url === "/api/projects/PRJ-SINT1/protocols") return PROTOCOLS;
  if (url.startsWith("/api/projects/PRJ-SINT1/tracking") || url === "/api/projects/PRJ-SINT1/plans/summary") return [];
  if (url === "/api/structures/preview") return { valid: false, error: { message: "preview sintético" } };
  if (url === "/api/pipeline/schema") return SCHEMA;
  if (url.startsWith("/api/pipeline/preflight")) return { ok: true, errors: [], warnings: [], stage_tools: {} };
  if (url.startsWith("/api/pipeline?limit=")) return PIPE_LIST;
  if (url === "/api/pipeline/PIPE-SINT1/diagnosis") return { diagnoses: [], plan: { fixed: [], manual: [], changes: [] }, auto_fix: false, auto_left: 0, corrections: [] };
  if (url === "/api/environment/tools") return ENV_PROFILES.length  // R7 (M5): com perfil, um programa com caminho na pasta pessoal
    ? { XTB: { label: "xTB", configured: "/home/fulano/bin/xtb", default_binary: "xtb", found: true, resolved: "/home/fulano/bin/xtb" } }
    : { XTB: { label: "xTB", configured: "", default_binary: "xtb", found: false, resolved: "" } };
  if (url === "/api/environment/profiles") return { paramiko: true, profiles: ENV_PROFILES };
  if (url === "/api/watch/schedule") return { enabled: false, first_fraction: 0.5, min_hours: 1, max_hours: 6 };
  if (url === "/api/watch/mail") return ENV_PROFILES.length || MAIL_ONLY ? { configured: true, port: 993, user: "pessoa@example.org", host: "imap.example.org" } : { configured: false, port: 993 };
  if (url === "/api/manuals") return { manuals: [] };
  if (url === "/api/environment/tools" && method === "PUT") return {};
  if (url === "/api/updates/program") return { current: "1.2.0", kind: "git", branch: "main", commit: "0000000", behind: 0, can_update: false, maintainer: true, message: "Em dia", settings: { auto: false } };
  if (url === "/api/environment/install-guide") return { os: "linux", systems: ["linux"], base: { linux: [] }, programs: [], cluster: "SSH" };
  if (url === "/api/timing/summary") return { groups: [], n_samples: 0, min_samples: 5, min_sizes: 3 };
  throw new Error(`rota de API não prevista no teste: ${method} ${url}`);
}

const sent = {};
globalThis.fetch = async (url, opts = {}) => {
  if (opts.body) sent[`${opts.method} ${url}`] = JSON.parse(opts.body);
  const bodyObj = respond(url, opts.method || "GET");
  const text = JSON.stringify(bodyObj);
  return { status: 200, ok: true, text: async () => text, json: async () => JSON.parse(text) };
};

const settle = () => new Promise((r) => setImmediate(r));
const initialAdvancedOpen = navAdv.open;

const { route, resolveTab, nextStepFor, resultNote, watchSend, methodBadge, geometryBadge, geometryText, sensitivityText, sensitivityCell, SENS_READING, sameLevelBadge, sameLevelTable, closureLabel, closureTable } = await import(pathToFileURL(path.join(webDir, "assets", "app.js")).href);
await settle(); await settle(); await settle();

const testHashes = [
  "#/projects",
  "#/studies",
  "#/",
  "#/p/PRJ-SINT1",
  "#/p/PRJ-SINT1/units",
  "#/p/PRJ-SINT1/analysis",
  "#/m/MON-SINT1",
  "#/light",
  "#/p/PRJ-SINT1/structure",
  "#/p/PRJ-SINT1/oligomers",
  "#/p/PRJ-SINT1/tracking",
  "#/p/PRJ-SINT1/results",
  "#/p/PRJ-SINT1/datasets",
  "#/p/PRJ-SINT1/data",
  "#/env",
  "#/install",
  "#/benchmark",
  "#/manuals",
  "#/diagnosis",
  "#/ai",
  "#/updates",
];

let ENV_PROFILES = [];  // R7 (M5): trocado depois do laço principal
var RUNS = [];  // Censor (#96 r1): uma execução sintética só na visita final à aba Cálculos (rótulo da geometria)
let MAIL_ONLY = false;  // Censor (#62 r1): só a caixa de e-mail ligada, sem perfil nem caminho
const results = {};
var PROTOCOLS = {};  // R7 (M7): protocolos do estudo na aba Dados (sintéticos); var: a rota acima lê antes desta linha
var DATASETS = [];  // R7 (M7, opção c do Nexus): datasets exportados (sintéticos)
for (const hash of testHashes) {
  globalThis.location.hash = hash;
  await route();
  await settle(); await settle();
  const active = body.querySelectorAll(".sidenav a")
    .filter((a) => a.getAttribute("aria-current") === "page")
    .map((a) => a.dataset.nav);
  const h1 = find(appEl, (e) => e.tagName === "h1").map((e) => e.textContent);
  const h2 = find(appEl, (e) => e.tagName === "h2").map((e) => e.textContent);
  results[hash] = {
    active,
    advancedOpen: navAdv.open,
    crumbs: crumbsEl.textContent,
    h1,
    h2: h2.slice(0, 4),
    hasErrorCallout: find(appEl, (e) => e.className.includes("callout fail")).length > 0,
    // Novo cálculo em 3 passos (07/12): trilho, passo atual e quais painéis estão visíveis.
    steps: find(appEl, (e) => e.tagName === "ol" && e.className.includes("wz-steps"))
      .flatMap((ol) => find(ol, (e) => e.tagName === "button").map((bt) => `${bt.textContent}${bt.getAttribute("aria-current") === "step" ? " *" : ""}`)),
    panesShown: find(appEl, (e) => e.className.includes("wz-pane") && !e.hidden && e.getAttribute("hidden") === null).map((e) => e.getAttribute("id")),
    presets: find(appEl, (e) => e.getAttribute("aria-label") === "Atalhos de etapas")
      .flatMap((g) => find(g, (e) => e.tagName === "button").map((bt) => `${bt.textContent}${bt.getAttribute("aria-pressed") === "true" ? " *" : ""}`)),
    errorText: find(appEl, (e) => e.className.includes("callout fail")).map((e) => e.textContent),
    // Sprint leigo R1, item 1: o passo 2 pergunta o objetivo (caixas marcadas) e diz os tamanhos da cadeia.
    goals: find(appEl, (e) => e.tagName === "label" && String(e.className).includes("goal"))
      .map((lb) => `${find(lb, (e) => e.tagName === "strong")[0]?.textContent}${find(lb, (e) => e.tagName === "input")[0]?.getAttribute("checked") !== null ? " *" : ""}`),
    goalText: find(appEl, (e) => String(e.className).includes("goals")).map((e) => e.textContent),
    tabs: find(appEl, (e) => e.tagName === "a" && e.parentNode && String(e.parentNode.className).includes("tabs")).map((e) => [e.textContent, e.attributes.href, e.className]),
    subs: find(appEl, (e) => e.tagName === "a" && e.parentNode && String(e.parentNode.className).includes("seg")).map((e) => [e.attributes.href, e.className]),
    nextCard: find(appEl, (e) => String(e.className).includes("next-card")).map((e) => e.textContent),
  };
}
// R7 (M5, privacidade): Ambiente com um perfil fictício (RFC 2606/6761: example.org, .test) oculta endereço, usuário,
// pasta, e-mail e caminhos locais até a pessoa clicar em "mostrar"; cada visita começa oculta de novo.
ENV_PROFILES = [{ name: "calc", host: "calc.test", port: 22, username: "usuario", auth: "key", scheduler: "none",
  remote_dir: "/trabalho/usuario", unlocked: false }];
{
  // O que se vê: texto fora de <details> fechado, valor dos campos (menos os em pontos) e dicas (title). Venustas e
  // Custos (#62 r1): textContent sozinho não lê o valor de <input>, e o e-mail seguia à vista no formulário.
  const visible = (el) => {
    if (!(el instanceof Element)) return el.textContent || "";
    const parts = [];
    if (el.tagName === "input" && el.getAttribute("type") !== "password") parts.push(el.value || el.getAttribute("value") || "");
    for (const k of ["title", "aria-label", "alt"]) if (el.getAttribute(k)) parts.push(el.getAttribute(k));
    const closed = el.tagName === "details" && !el.open && el.getAttribute("open") === null;
    for (const c of el.childNodes) if (!closed || (c instanceof Element && c.tagName === "summary")) parts.push(visible(c));
    return parts.join(" ");
  };
  // E o DOM inteiro (texto, atributos e value, inclusive dentro de <details> fechado e de campo em pontos).
  const dom = (n) => [n.data ?? "", JSON.stringify(n.attributes ?? {}), String(n.value ?? ""), ...n.childNodes.map(dom)].join("\n");
  const envText = async () => { globalThis.location.hash = "#/env"; await route(); await settle(); await settle(); return visible(appEl); };
  const hidden = await envText();
  const hiddenDom = dom(appEl);
  const save = find(appEl, (e) => e.tagName === "button" && e.textContent === "Salvar caminhos")[0];
  for (const fn of save?.listeners?.click || []) await fn({ target: save });
  await settle(); await settle();
  const savedHidden = sent["PUT /api/environment/tools"]?.XTB;
  await envText();
  const mailClosed = find(appEl, (e) => e.tagName === "details" && e.textContent.includes("Ver, alterar ou desligar")).some((e) => !e.open);
  const updates = find(appEl, (e) => e.tagName === "h2").length;
  const toggle = find(appEl, (e) => e.tagName === "button" && e.textContent === "mostrar endereço e pastas")[0];
  for (const fn of toggle?.listeners?.click || []) await fn({ target: toggle });
  await settle(); await settle();
  const shown = visible(appEl);
  const shownField = find(appEl, (e) => e.tagName === "input" && e.getAttribute("aria-label") === "Caminho do xTB")[0]?.value;
  const sameToggle = toggle.isConnected && toggle.textContent === "ocultar endereço e pastas" && toggle.getAttribute("aria-pressed") === null;
  const updatesAfter = find(appEl, (e) => e.tagName === "h2").length;
  // Venustas (#62 r2): caminho digitado e não salvo também some ao ocultar; salvar oculto grava o digitado.
  const xtbField = find(appEl, (e) => e.tagName === "input" && e.getAttribute("aria-label") === "Caminho do xTB")[0];
  xtbField.value = "/home/fulano/Pasta - Grupo Ficticio/xtb";  // Venustas (#62 r3): pasta com espaço não fica na dica
  for (const fn of xtbField.listeners?.input || []) await fn({ target: xtbField });
  for (const fn of toggle.listeners?.click || []) await fn({ target: toggle });
  await settle(); await settle();
  const typedHidden = { dom: dom(appEl).includes("/home/fulano") || dom(appEl).includes("Ficticio"), hint: xtbField.getAttribute("placeholder") };
  // Venustas (#62 r3): no campo oculto, digitar e apagar não troca o caminho guardado por vazio.
  for (const v of ["x", ""]) { xtbField.value = v; for (const fn of xtbField.listeners?.input || []) await fn({ target: xtbField }); }
  typedHidden.cleared = xtbField.value === "" && xtbField.getAttribute("placeholder") === "…/xtb (oculto)";
  const saveAgain = find(appEl, (e) => e.tagName === "button" && e.textContent === "Salvar caminhos")[0];
  for (const fn of saveAgain?.listeners?.click || []) await fn({ target: saveAgain });
  await settle(); await settle();
  typedHidden.saved = sent["PUT /api/environment/tools"]?.XTB;
  const again = await envText();
  const againDom = dom(appEl);
  const has = (t) => ({ host: t.includes("calc.test"), user: t.includes("usuario@"), dir: t.includes("/trabalho/usuario"),
    mail: t.includes("pessoa@example.org"), home: t.includes("/home/fulano") });
  const { testMessage, veilPath } = await import(pathToFileURL(path.join(webDir, "assets", "pipeline.js")).href);
  const P = ENV_PROFILES[0];
  const tests = {
    ok: testMessage(P, { ok: true, message: "polycalc-ok\nno-login-7.test\n/opt/slurm/bin/sbatch" }),
    fail: testMessage(P, { ok: false, message: "ssh: connect to host <computador de cálculo> port 22: Connection timed out" }),
    changed: testMessage(P, { ok: false, message: "A chave do servidor <computador de cálculo> mudou desde a última conexão." }),
  };
  // Censor (#62 r2): com a caixa ligada, os campos nascem vazios; digitar só a senha religa com os dados atuais.
  const mailForm = find(appEl, (e) => e.tagName === "form" && find(e, (i) => i.getAttribute("name") === "password").length)[0];
  find(mailForm, (e) => e.getAttribute("name") === "password")[0].value = "senha-ficticia";
  const realFormData = globalThis.FormData;
  globalThis.FormData = function (form) { return find(form, (e) => e.tagName === "input" && e.getAttribute("name")).map((e) => [e.getAttribute("name"), e.value ?? ""]); };
  for (const fn of mailForm.listeners?.submit || []) await fn({ target: mailForm, preventDefault() {} });
  globalThis.FormData = realFormData;
  const mailSent = sent["POST /api/watch/mail"] || {};
  const mailKept = { host: mailSent.host, user: mailSent.user };
  // Venustas (#62 r3): servidor novo, digitado e não salvo, sai do campo ao ocultar e é o que vale ao salvar.
  const field = (name) => find(mailForm, (e) => e.getAttribute("name") === name)[0];
  const showAgain = find(appEl, (e) => e.tagName === "button" && e.textContent === "mostrar endereço e pastas")[0];
  const click = async (bt) => { for (const fn of bt?.listeners?.click || []) await fn({ target: bt }); await settle(); };
  await click(showAgain);
  const newMail = { blank: field("user").getAttribute("placeholder") };
  field("host").value = "imap.novo.example.org";
  for (const fn of field("host").listeners?.input || []) await fn({ target: field("host") });
  await click(showAgain);  // o mesmo botão, agora "ocultar"
  Object.assign(newMail, { dom: dom(appEl).includes("imap.novo.example.org"), hint: field("host").getAttribute("placeholder") });
  field("password").value = "senha-ficticia";
  globalThis.FormData = function (form) { return find(form, (e) => e.tagName === "input" && e.getAttribute("name")).map((e) => [e.getAttribute("name"), e.value ?? ""]); };
  for (const fn of mailForm.listeners?.submit || []) await fn({ target: mailForm, preventDefault() {} });
  globalThis.FormData = realFormData;
  Object.assign(newMail, { host: sent["POST /api/watch/mail"]?.host, user: sent["POST /api/watch/mail"]?.user });
  // Censor (#62 r3): com o caminho à vista, limpar o campo e salvar apaga o caminho de propósito.
  await click(showAgain);
  const shownXtb = find(appEl, (e) => e.tagName === "input" && e.getAttribute("aria-label") === "Caminho do xTB")[0];
  shownXtb.value = "";
  for (const fn of shownXtb.listeners?.input || []) await fn({ target: shownXtb });
  await click(find(appEl, (e) => e.tagName === "button" && e.textContent === "Salvar caminhos")[0]);
  await settle();
  const clearedShown = sent["PUT /api/environment/tools"]?.XTB;
  // Venustas (#69 r1): caminho fora de /home e /Users, com espaço, também sai do campo ao ocultar.
  await settle();
  const toggle3 = find(appEl, (e) => e.tagName === "button" && e.textContent === "mostrar endereço e pastas")[0];
  await click(toggle3);
  const xtb3 = find(appEl, (e) => e.tagName === "input" && e.getAttribute("aria-label") === "Caminho do xTB")[0];
  xtb3.value = "/Meu Grupo Ficticio/xtb";
  for (const fn of xtb3.listeners?.input || []) await fn({ target: xtb3 });
  await click(toggle3);
  const otherRoot = { dom: dom(appEl).includes("Meu Grupo"), hint: xtb3.getAttribute("placeholder"), value: xtb3.value };
  const noQueue = hidden.includes("sem fila") && !/\bnone\b/.test(hidden);   // R7 (L3): perfil sem fila não mostra "none"
  results["env-m5"] = { noQueue, hidden: has(hidden), shown: has(shown), again: has(again), toggle: !!toggle, sameToggle, mailClosed,
    keptPage: updatesAfter === updates, typedHidden, imapDom: hiddenDom.includes("imap.example.org") || againDom.includes("imap.example.org"),
    mailKept, newMail, clearedShown, otherRoot,
    veil: ["D:\\Grupo Ficticio\\orca.exe", "~/Grupo Ficticio/xtb", "/Meu Grupo/xtb", "xtb"].map(veilPath), hiddenDom: has(hiddenDom), againDom: has(againDom), savedHidden, shownField, hint: hidden.includes("endereço oculto") && hidden.includes("definida"), tests };
}
ENV_PROFILES = [];
MAIL_ONLY = true;
{
  globalThis.location.hash = "#/env"; await route(); await settle(); await settle();
  results["env-m5"].mailOnlyToggle = find(appEl, (e) => e.tagName === "button" && e.textContent === "mostrar endereço e pastas").length === 1;
}
MAIL_ONLY = false;

// Sprint leigo R1, item 3: andamento em frases (falha parcial diz o que ficou pronto; tempo típico só no caminho rápido).
const { plainProgress } = await import(pathToFileURL(path.join(webDir, "assets", "pipeline.js")).href);
const progress = {
  parcial: plainProgress({ name: "P", stage_status: { P_N1: { ff: "completed", xtb: "completed", stda: "failed" } } }, ["ff", "xtb", "stda"]).textContent,
  rapido: plainProgress({ name: "P", stage_status: { P_N1: { ff: "completed", xtb: "running", stda: "pending" } } }, ["ff", "xtb", "stda"]).textContent,
  comDft: plainProgress({ name: "P", stage_status: { P_N1: { ff: "completed", xtb: "completed", dft: "running" } } }, ["ff", "xtb", "dft"]).textContent,
  // pacote com os dois padrões: cada pasta com o seu padrão, em ordem de N e depois de padrão
  padroes: plainProgress({ name: "P", stage_status: { P_N2_syn: { xtb: "running" }, P_N1: { xtb: "completed" }, P_N2_anti: { xtb: "completed" } } }, ["xtb"]).textContent,
};

const tabMap = Object.fromEntries(["overview", "structure", "units", "oligomers", "calculations", "tracking", "results", "analysis", "data", "datasets", "xyz"].map((id) => [id, resolveTab(id)]));
const P0 = { uid: "P", n_monomers: 0, n_oligomers: 0 };
const nextSteps = {
  semUnidade: nextStepFor(P0, [], []).href,
  semOligomero: nextStepFor({ ...P0, n_monomers: 2 }, [], []).href,
  semCalculo: nextStepFor({ ...P0, n_monomers: 2, n_oligomers: 4 }, [], []).href,
  rodando: nextStepFor({ ...P0, n_monomers: 2, n_oligomers: 4 }, [{ status: "running" }], [{ status: "running" }]).href,
  comResultado: nextStepFor({ ...P0, n_monomers: 2, n_oligomers: 4 }, [{ status: "completed" }, { status: "failed" }], []).href,
  // só o pacote gerado (geometria e descritores concluídos): ainda falta calcular
  soPacote: nextStepFor({ ...P0, n_monomers: 1, n_oligomers: 3 }, [{ status: "completed", module: "ff" }, { status: "completed", module: "rdkit" }], []).href,
};
// R6 (L-4): estado do último envio no lugar de "falta calcular". Dados sintéticos.
const { lastSendState } = await import(pathToFileURL(path.join(webDir, "assets", "states.js")).href);
const pipe = (extra) => ({ uid: "PIPE-1", name: "P", project_uid: "P", mode: "remote", created_at: "2026-01-02T00:00:00Z", errors: [], ...extra });
const older = { ...pipe({ status: "completed", remote_job_id: "1" }), uid: "PIPE-0", created_at: "2026-01-01T00:00:00Z" };
const sendStates = {
  semPasta: lastSendState([older, pipe({ status: "failed" })], "P")?.kind,
  comPasta: lastSendState([pipe({ status: "failed", remote_dir: "/x/PIPE-1", errors: ["Não consegui confirmar o início em calc: sem resposta"] }), older], "P")?.kind,
  recusado: lastSendState([pipe({ status: "failed", remote_dir: "/x/PIPE-1", errors: ["Falha na submissão: sbatch: error"] })], "P")?.kind,
  antigoTempo: lastSendState([pipe({ status: "failed", errors: ["TimeoutExpired: comando"] })], "P")?.kind,
  rodando: lastSendState([pipe({ status: "running", remote_job_id: "iniciado" })], "P")?.kind,
  concluido: lastSendState([pipe({ status: "completed", remote_job_id: "1" })], "P"),
  outroEstudo: lastSendState([pipe({ status: "failed", project_uid: "Q" })], "P"),
};
// R7 (M1, M2, M3): um estado só do envio no computador de cálculo, em todas as telas do estudo. Dados sintéticos.
const { sendStatusLabel, liveSends } = await import(pathToFileURL(path.join(webDir, "assets", "states.js")).href);
const sendLabels = Object.fromEntries(Object.entries({
  semFila: pipe({ status: "submitted", remote_job_id: "321", follow: "auto", auto_follow: true }),
  semFilaParado: pipe({ status: "submitted", remote_job_id: "321", follow: "stopped", auto_follow: false }),
  semVigia: pipe({ status: "submitted", remote_job_id: "321", follow: "off", auto_follow: false }),
  semCampo: pipe({ status: "submitted", remote_job_id: "321" }),
  comFila: pipe({ status: "submitted", remote_job_id: "4242", follow: "queue", auto_follow: false }),
  rodando: pipe({ status: "running", remote_job_id: "4242", follow: "queue", auto_follow: false }),
  trazendo: pipe({ status: "collecting", remote_job_id: "321", follow: "auto", auto_follow: true }),
  concluido: pipe({ status: "completed", remote_job_id: "321" }),
  semJob: pipe({ status: "submitted" }),
  local: pipe({ status: "running", mode: "local", remote_job_id: null }),
}).map(([k, v]) => [k, sendStatusLabel(v)]));
const liveFilter = liveSends([pipe({ uid: "A", status: "running", remote_job_id: "1" }),
  pipe({ uid: "B", status: "running", remote_job_id: "1", project_uid: "Q" }), pipe({ uid: "C", status: "completed", remote_job_id: "1" }),
  pipe({ uid: "D", status: "running", mode: "local" })], "P").map((p) => p.uid);
const LIVE = { uid: "PIPE-LIVE", name: "Polímero vivo", project_uid: "PRJ-SINT1", mode: "remote", status: "running",
  remote_job_id: "321", follow: "auto", auto_follow: true, job_uid: "JOB-LIVE", enabled_stages: ["ff", "xtb", "stda"], errors: [], warnings: [],
  run_uids: [], stage_status: { P_N1: { ff: "completed", xtb: "running", stda: "pending", dft: "failed", tddft: "skipped" } }, created_at: "2026-12-02T00:00:00Z" };
PIPE_LIST = [LIVE, PIPE_FAIL];
JOBS = [{ uid: "JOB-LIVE", kind: "pipeline", status: "completed", progress: 3, total: 3, message: "", created_at: "2026-12-02T00:00:00Z" }];
const livePages = {};
const liveTicks = {};  // Venustas (#59 r1): os laços de releitura de cada aba, para rodar à mão
const realLiveInterval = globalThis.setInterval;
for (const hash of ["#/", "#/p/PRJ-SINT1", "#/p/PRJ-SINT1/calculations", "#/p/PRJ-SINT1/tracking", "#/p/PRJ-SINT1/data"]) {
  liveTicks[hash] = [];
  globalThis.setInterval = (fn, ms) => { liveTicks[hash].push([fn, ms]); return 1; };
  globalThis.location.hash = hash;
  await route();
  await settle(); await settle();
  livePages[hash] = appEl.textContent;
  if (hash === "#/") {  // lista Execuções do Novo cálculo: rótulo do envio e das etapas que ainda não rodaram
    livePages.runList = find(appEl, (e) => e.className.includes("run-item")).map((e) => e.textContent);
    livePages.dots = find(appEl, (e) => e.className.includes("dot ")).map((e) => e.getAttribute("aria-label"));
  }
}
globalThis.setInterval = realLiveInterval;
// Dados aberta: o envio passa a "Trazendo resultados" e depois termina. Só o cartão e as células do envio mudam; a
// caixa que a pessoa marcou continua a mesma (a aba não é redesenhada); terminado, o cartão some e volta o caminho.
{
  const box = find(appEl, (e) => e.tagName === "input" && e.getAttribute("type") === "checkbox")[0];
  box.checked = !box.checked;
  const mark = box.checked;
  const tick = async () => { for (const [fn] of liveTicks["#/p/PRJ-SINT1/data"]) await fn(); await settle(); };
  const cell = find(appEl, (e) => e.getAttribute("data-focus") === "send:xtb")[0];
  cell?.focus();
  PIPE_LIST = [{ ...LIVE, status: "collecting" }, PIPE_FAIL];
  await tick();
  const collecting = appEl.textContent;
  const focused = document.activeElement;
  const cellFocus = !!cell && focused !== cell && appEl.contains(focused) && focused.getAttribute("data-focus") === "send:xtb";
  document.activeElement = null;
  PIPE_LIST = [{ ...LIVE, status: "completed" }, PIPE_FAIL];
  await tick();
  livePages.dataLive = { every: liveTicks["#/p/PRJ-SINT1/data"].map(([, ms]) => ms), collecting, done: appEl.textContent,
    kept: box.isConnected && box.checked === mark, cellFocus };
  // Venustas (#59 r2): envio sem confirmação (pode estar rodando) também não manda rodar de novo; leva ao envio.
  PIPE_LIST = [{ ...LIVE, status: "failed", remote_job_id: null, errors: ["Não consegui confirmar o início em calc: sem resposta"] }, PIPE_FAIL];
  globalThis.location.hash = "#/p/PRJ-SINT1/data";
  await route();
  await settle(); await settle();
  livePages.dataLive.unconfirmed = appEl.textContent;
  // Venustas (#59 r3): o reenvio com correção passa por "Preparando", que sendOutcome não traduz: nada de "Cálculo null".
  PIPE_LIST = [LIVE, PIPE_FAIL];
  const resendTicks = [];
  globalThis.setInterval = (fn) => { resendTicks.push(fn); return 1; };
  globalThis.location.hash = "#/p/PRJ-SINT1/data";
  await route();
  await settle(); await settle();
  globalThis.setInterval = realLiveInterval;
  PIPE_LIST = [{ ...LIVE, status: "collecting" }, PIPE_FAIL];
  for (const fn of resendTicks) await fn();
  await settle();
  PIPE_LIST = [{ ...LIVE, status: "preparing" }, PIPE_FAIL];
  for (const fn of resendTicks) await fn();
  await settle();
  livePages.dataLive.resend = appEl.textContent;
}
PIPE_LIST = [PIPE_FAIL]; JOBS = [];
const { liveSendsCard, liveSendsBlock } = await import(pathToFileURL(path.join(webDir, "assets", "pipeline.js")).href);
// O bloco do cartão: troca só quando o rótulo muda, avisa quem se inscreveu e para quando o envio termina.
livePages.block = await (async () => {
  const ticks = [], pollers = new Set(), changes = [];
  const realI = globalThis.setInterval, realC = globalThis.clearInterval;
  globalThis.setInterval = (fn, ms) => { ticks.push(fn); return 91; };
  globalThis.clearInterval = (id) => { pollers.delete(id); };
  let answer = [LIVE];
  const host = liveSendsBlock("PRJ-SINT1", [LIVE], { pollers, get: async () => answer, onChange: (now) => changes.push(now.length) });
  appEl.replaceChildren(host);
  const registered = pollers.has(91);
  const seen = [host.textContent];
  await ticks[0](); seen.push(host.textContent);
  const before = find(host, (e) => e.getAttribute("data-focus") === "send:PIPE-LIVE")[0];
  before.focus();
  answer = [{ ...LIVE, status: "collecting" }]; await ticks[0](); seen.push(host.textContent);
  const after = document.activeElement;
  const focusKept = after !== before && host.contains(after) && after.getAttribute("data-focus") === "send:PIPE-LIVE";
  document.activeElement = null;
  answer = [{ ...LIVE, status: "completed" }]; await ticks[0](); seen.push(host.textContent);
  const stopped = !pollers.has(91);
  const none = liveSendsBlock("PRJ-SINT1", [], { pollers, get: async () => answer });
  let offReads = 0;
  liveSendsBlock("PRJ-SINT1", [LIVE], { pollers, get: async () => { offReads += 1; return [LIVE]; } });  // nunca na tela
  await ticks[ticks.length - 1]();
  const offScreen = { reads: offReads, stopped: !pollers.has(91) };
  globalThis.setInterval = realI; globalThis.clearInterval = realC;
  return { seen, changes, stopped, intervals: ticks.length, noneText: none.textContent, registered, focusKept, offScreen };
})();
// Venustas (#59 r1, item 5): a tarefa diz como o cálculo ficou também fora do computador de cálculo.
const { sendOutcome } = await import(pathToFileURL(path.join(webDir, "assets", "states.js")).href);
livePages.outcomes = [
  pipe({ status: "running", remote_job_id: "321", follow: "auto" }), pipe({ status: "failed", errors: ["Não consegui confirmar o início em calc: x"] }),
  pipe({ status: "failed", errors: ["Falha na submissão"] }), pipe({ status: "failed", remote_job_id: "321" }),
  pipe({ status: "completed", remote_job_id: "321" }), pipe({ status: "completed_with_warnings", remote_job_id: "321" }),
  pipe({ status: "running", mode: "local", remote_job_id: null }),
].map(sendOutcome);
livePages.card = [liveSendsCard([LIVE])?.textContent ?? null, liveSendsCard([])];  // Cálculos usa o mesmo cartão
// R7 (G1): o texto do envio diz quem confere o andamento (sem fila: o PolyCalc, sozinho; com fila: e-mail ou reserva).
// Venustas (#57 r1): parado e sem vigia também têm frase própria (campo follow da API).
const followNotes = Object.fromEntries(["auto", "queue", "stopped", "off", "noprofile", undefined].map((follow) =>
  [String(follow), lastSendState([pipe({ status: "running", remote_job_id: "4242", follow, auto_follow: follow === "auto" })], "P").note]));
// Venustas (#57 r2): a rede caiu ao trazer os resultados: a frase não promete conferir sozinho.
followNotes.collecting = lastSendState([pipe({ status: "collecting", remote_job_id: "4242", follow: "auto", auto_follow: true })], "P").note;
// R7 (G1): Visão geral e Resultados se releem enquanto o envio está no computador de cálculo e se redesenham quando ele
// sai de "Acompanhar o cálculo"; com a janela do envio aberta, esperam ela fechar.
const watch = await (async () => {
  const ticks = [], cleared = [], realInterval = globalThis.setInterval, realClear = globalThis.clearInterval;
  globalThis.setInterval = (fn, ms) => { ticks.push([fn, ms]); return 77; };
  globalThis.clearInterval = (i) => { cleared.push(i); };  // Censor (#57 r1): o laço para quando o envio sai
  const running = [pipe({ status: "running", remote_job_id: "iniciado", follow: "auto", auto_follow: true })];
  let answer = running, redraws = 0;
  const get = async () => answer;
  const id = await watchSend("P", () => { redraws += 1; }, { get });
  await ticks[0][0]();
  const whileRunning = redraws;
  // Venustas (#57 r2): o vigia parou (auto -> stopped): a frase muda e a tela se redesenha, sem esperar o fim.
  let stopRedraws = 0;
  const stopTicks = ticks.length;
  answer = running;
  await watchSend("P", () => { stopRedraws += 1; }, { get });
  answer = [pipe({ status: "running", remote_job_id: "iniciado", follow: "stopped", auto_follow: false })];
  await ticks[stopTicks][0]();
  answer = running;
  answer = [pipe({ status: "completed", remote_job_id: "iniciado" })];
  modalEl.hidden = false;
  await ticks[0][0]();
  const whileModal = redraws;
  modalEl.hidden = true;
  await ticks[0][0]();
  const nothingToWatch = await watchSend("P", () => {}, { get: async () => [pipe({ status: "failed" })] });
  // Venustas (#59 r1): o mesmo envio mudou de rótulo (fila → calculando): a Visão geral redesenha; Resultados com
  // gráficos (onLabel falso) não.
  const queued = [pipe({ status: "submitted", remote_job_id: "4242", follow: "queue" })];
  const label = { overview: 0, results: 0 };
  answer = queued;
  await watchSend("P", () => { label.overview += 1; }, { get });
  await watchSend("P", () => { label.results += 1; }, { get, onLabel: () => false });
  answer = [pipe({ status: "running", remote_job_id: "4242", follow: "queue" })];
  const clearedBefore = cleared.length;
  for (const [fn] of ticks.slice(-2)) await fn();
  label.cleared = cleared.length - clearedBefore;  // Censor (#59 r2): a Visão geral limpa o laço antigo ao redesenhar
  // Venustas (#59 r2): dois envios; o mais novo não muda e o antigo passa de fila a calculando (e depois termina): a
  // Visão geral redesenha; Resultados com gráficos não. Com o mais novo já falhado, o antigo vivo ainda é olhado.
  const OLD = { status: "submitted", remote_job_id: "1111", follow: "queue", uid: "PIPE-OLD", created_at: "2026-11-30T00:00:00Z" };
  const NEW = { status: "running", remote_job_id: "2222", follow: "auto", uid: "PIPE-NEW", created_at: "2026-12-01T00:00:00Z" };
  const two = { overview: 0, results: 0, afterFail: 0 };
  answer = [pipe(NEW), pipe(OLD)];
  await watchSend("P", () => { two.overview += 1; }, { get });
  await watchSend("P", () => { two.results += 1; }, { get, onLabel: () => false });
  answer = [pipe(NEW), pipe({ ...OLD, status: "running" })];
  for (const [fn] of ticks.slice(-2)) await fn();
  answer = [pipe({ ...NEW, status: "failed" }), pipe(OLD)];
  const failedNewest = await watchSend("P", () => { two.afterFail += 1; }, { get });
  answer = [pipe({ ...NEW, status: "failed" }), pipe({ ...OLD, status: "completed" })];
  if (failedNewest) await ticks[ticks.length - 1][0]();
  two.watchedOld = failedNewest !== null;
  label.two = two;
  // Censor (#57 r1): trocar de tela durante a 1ª leitura não deixa um laço que redesenha o estudo antigo.
  const before = ticks.length, hashBefore = globalThis.location.hash;
  const movedAway = await watchSend("P", () => {}, { get: async () => { globalThis.location.hash = "#/outra"; return running; } });
  globalThis.location.hash = hashBefore;
  globalThis.setInterval = realInterval;
  globalThis.clearInterval = realClear;
  return { id, every: ticks[0][1], whileRunning, whileModal, after: redraws, nothingToWatch, intervals: stopTicks,
    stopRedraws, cleared, movedAway, movedLoops: ticks.length - before, label };
})();
const sendStep = nextStepFor({ ...P0, n_monomers: 2, n_oligomers: 4 }, [{ status: "completed", module: "ff" }], [],
  lastSendState([pipe({ status: "failed", remote_dir: "/x/PIPE-1", errors: ["Não consegui confirmar o início em calc: sem resposta"] })], "P"));
// R7 (M7), Venustas (#61 r1): a nota do λmax em Dados só aparece quando o estudo tem espectro (sTDA ou TD-DFT).
const dataNote = {};
for (const [k, prot] of [["sem", {}], ["com", { stda: [{ protocol: "sTDA sintético", n_runs: 1, n_units: [1] }] }]]) {
  PROTOCOLS = prot;
  globalThis.location.hash = "#/p/PRJ-SINT1/data";
  await route();
  await settle(); await settle();
  dataNote[k] = appEl.textContent.includes("as colunas terminadas em _in_window");
}
PROTOCOLS = {};
// R7 (M7, opção c do Nexus): ao lado de "CSV · XLSX", o aviso de onde estão a faixa e o dicionário, só em dataset com espectro.
const xlsxNote = {};
const xlsxRow = {};  // Censor (#61 r3): a lista de datasets continua aparecendo em todos os casos (não quebra)
const XLSX_NOTE = "A faixa de comprimento de onda e a descrição das colunas estão no XLSX (abas colunas e sobre).";
for (const [k, report, config] of [["sem", {}], ["com", { window_note: true }], ["antigo", { n_rows: 2 }], ["semRelatorio", null],
  ["semConfig", { window_note: true }, null], ["configVazia", {}, {}]]) {
  DATASETS = [{ uid: "DS-SINT1", name: "sintético", n_rows: 2, n_columns: 3, created_at: "2026-12-01T10:00:00Z",
    config: config === undefined ? { modules: [{ module: "stda" }] } : config, report }];
  globalThis.location.hash = "#/p/PRJ-SINT1/datasets";
  await route();
  await settle(); await settle();
  xlsxNote[k] = appEl.textContent.includes(XLSX_NOTE);
  xlsxRow[k] = appEl.textContent.includes("DS-SINT1");
}
// R7 (M7, opção a do Nexus): link para o .sobre.json só quando o dataset tem o arquivo (datasets antigos não têm).
const sobreLink = {};
for (const [k, files] of [["com", { csv: "s.csv", xlsx: "s.xlsx", sobre: "s.sobre.json" }], ["antigo", { csv: "s.csv", xlsx: "s.xlsx" }],
  ["semArquivos", undefined]]) {
  DATASETS = [{ uid: "DS-SINT1", name: "sintético", n_rows: 2, n_columns: 3, created_at: "2026-12-01T10:00:00Z",
    config: { modules: [{ module: "stda" }] }, report: { window_note: true }, files }];
  globalThis.location.hash = "#/p/PRJ-SINT1/datasets";
  await route();
  await settle(); await settle();
  const a = [...appEl.querySelectorAll("a")].find((x) => x.textContent === "Sobre (JSON)");
  sobreLink[k] = a ? a.getAttribute("href") : null;
}
DATASETS = [];
// R7 (L4): "1 oligômero", "1 dataset" no singular (lista de estudos e trilho da visão geral). (L8): na aba Cálculos,
// primeiro o que está acontecendo (Tarefas, Execuções), depois importar e o catálogo; exemplo de pasta sem pasta de Mac.
const light = { plural: {} };
for (const n of [1, 2]) {
  Object.assign(PROJECT, { n_oligomers: n, n_datasets: n });
  globalThis.location.hash = "#/projects";
  await route(); await settle(); await settle();
  const list = appEl.textContent;
  globalThis.location.hash = "#/p/PRJ-SINT1";
  await route(); await settle(); await settle();
  const trail = find(appEl, (e) => e.tagName === "ol" && e.className === "trail").map((e) => e.textContent)[0] ?? "";
  light.plural[n] = { list: list.includes(n === 1 ? "· 1 oligômero · 1 dataset ·" : "· 2 oligômeros · 2 datasets ·"),
    trail: trail.includes(n === 1 ? "1oligômero" : "2oligômeros") && !(n === 1 && trail.includes("1oligômeros")) };
}
Object.assign(PROJECT, { n_oligomers: 1, n_datasets: 0 });
RUNS = [{ uid: "RUN-GEO1", module: "stda", polymer: "Sintético", variant: "full", n_units: 1, status: "completed",
  mode: "imported", warnings: [], errors: [], method_warnings: [], protocol_signature: "", n_results: 0, n_states: 0,
  created_at: "2026-01-01T00:00:00", geometry_characterization: { state: "not_minimum",
    label: "não é mínimo: otimizada por xTB, 1 modo imaginário além de 50 cm⁻¹", origin_stage: "xtb",
    origin_sha256: "b".repeat(64), origin_matches: true },
  same_level: { pattern: "anti", lowest: false, rows: [
    { uid: "RUN-GEO2", pattern: "syn", energy_rel_kcal_mol: 0, gap_eV: 3.9, delta_gap_eV: 0 },
    { uid: "RUN-GEO1", pattern: "anti", energy_rel_kcal_mol: 0.627509474, gap_eV: 4, delta_gap_eV: 0.1 }] } }];
globalThis.location.hash = "#/p/PRJ-SINT1/calculations";
await route(); await settle(); await settle();
// Censor (#96 r1, item 4): o selo está ligado à lista e ao detalhe, e o detalhe tem a linha "Geometria"
const geometryWiring = {
  listBadge: find(appEl, (e) => e.tagName === "span" && e.textContent === "não é mínimo").length,
  // Pedido 0320, 4b e 5b: o selo "há estrutura de menor energia" também está ligado à lista
  sameLevelListBadge: find(appEl, (e) => e.tagName === "span" && e.textContent === "há estrutura de menor energia").length,
};
find(appEl, (e) => e.tagName === "a" && e.textContent === "RUN-GEO1")[0]
  ?.dispatchEvent({ type: "click", preventDefault() {} });
await settle(); await settle(); await settle();
const dts = find(modalBody, (e) => e.tagName === "dt");
const geoDt = dts.find((e) => e.textContent === "Geometria");
geometryWiring.detailBadge = find(modalBody, (e) => e.tagName === "span" && e.textContent === "não é mínimo").length;
// Censor (#97 r1, item 4): o selo também está no cabeçalho do detalhe da estrutura que não é a mais baixa
geometryWiring.sameLevelDetailBadge = find(modalBody, (e) => e.tagName === "span" && e.textContent === "há estrutura de menor energia").length;
geometryWiring.sameLevelRows = find(modalBody, (e) => e.tagName === "h3" && e.textContent === "Mesmo oligômero no mesmo nível")
  .length ? find(modalBody, (e) => e.tagName === "tr").map((tr) => find(tr, (e) => e.tagName === "td").map((td) => td.textContent))
    .filter((cells) => cells.length === 4) : null;
geometryWiring.detailRow = geoDt ? geoDt.parentNode.childNodes[geoDt.parentNode.childNodes.indexOf(geoDt) + 1].textContent : null;
const sensDt = dts.find((e) => e.textContent === "Sensibilidade à partida");
geometryWiring.sensRow = sensDt ? sensDt.parentNode.childNodes[sensDt.parentNode.childNodes.indexOf(sensDt) + 1].textContent : null;
// Venustas (#98 r1): a dica "como ler" só aparece com o teste concluído (o RUN-GEO1 sai incompleto).
geometryWiring.sensTip = sensDt ? find(sensDt.parentNode.childNodes[sensDt.parentNode.childNodes.indexOf(sensDt) + 1], (e) => e.tagName === "button" && e.getAttribute("aria-label") === "Ajuda: como ler").length : null;
geometryWiring.sensAfterGeometry = sensDt && geoDt ? dts.indexOf(sensDt) === dts.indexOf(geoDt) + 1 : null;
light.calcOrder = find(appEl, (e) => (e.tagName === "h2" || e.tagName === "h3")
  && ["Tarefas", "Execuções", "Importar resultados de uma pasta", "Módulos disponíveis"].includes(e.textContent)).map((e) => e.textContent);
light.placeholder = find(appEl, (e) => e.tagName === "input" && (e.getAttribute("placeholder") || "").startsWith("pasta com as saídas"))
  .map((e) => e.getAttribute("placeholder"));
light.macPath = find(appEl, (e) => (e.getAttribute?.("placeholder") || "").includes("/Users/")).length;
console.log(JSON.stringify({
  light,
  geometryWiring,
  dataNote, xlsxNote, xlsxRow, sobreLink,
  tabMap, nextSteps, progress, sendStates, followNotes, watch, sendLabels, livePages, liveFilter, sendStep: { title: sendStep.title, open: sendStep.open, button: sendStep.button },
  // R5 (G1): ficha do xTB com IP/EA explica os níveis de orbital; sem IP/EA ou fora do xTB, nada.
  // Pedido 0320, item 3: selo do método efetivo. Sem aviso, nada; com aviso, o selo e a dica sem o caminho completo.
  methodBadges: (() => {
    const badge = methodBadge({ method_warnings: ["WARNING: synthetic option — file /home/x/scratch/a.tmp ignored"] });
    return { none: methodBadge({ method_warnings: [] }), missing: methodBadge({}),
      text: badge?.textContent ?? null, title: badge?.getAttribute?.("title") ?? null };
  })(),
  // Pedido 0320, itens 4 a 6: rótulo da geometria. Selo só quando não é mínimo; o texto do detalhe traz a partida.
  geometry: (() => {
    const g = (state, label, extra = {}) => ({ geometry_characterization: { state, label, ...extra } });
    const notMin = g("not_minimum", "não é mínimo: otimizada por xTB, 1 modo imaginário além de 50 cm⁻¹",
      { origin_stage: "ff", origin_sha256: "a".repeat(64) });
    const badge = geometryBadge(notMin);
    const text = (x) => (typeof x === "string" ? x : x.textContent);
    const detail = geometryText(notMin);
    return { none: geometryBadge({}), min: geometryBadge(g("minimum", "mínimo: x")), unchar: geometryBadge(g("uncharacterized", "y")),
      text: badge?.textContent ?? null, title: badge?.getAttribute?.("title") ?? null,
      detail: text(detail), shaTitle: find(detail, (e) => e.getAttribute?.("title")).map((e) => e.getAttribute("title")),
      detailNone: geometryText({}),
      detailNoSha: text(geometryText(g("uncharacterized", "ponto estacionário não caracterizado: otimizada por DFT, sem frequências",
        { origin_stage: "xtb", origin_sha256: null }))),
      detailRestart: text(geometryText(g("uncharacterized", "ponto estacionário não caracterizado: otimizada por DFT, sem frequências",
        { origin_stage: "xtb", origin_sha256: null, origin_matches: false }))),
      detailNoOrigin: text(geometryText(g("minimum", "mínimo: x"))) };
  })(),
  // Pedido 0320, 4b e 5b: selo só na estrutura que não é a mais baixa; tabela lado a lado no detalhe
  sameLevel: (() => {
    const rows = [{ uid: "B", pattern: "syn", energy_rel_kcal_mol: 0, gap_eV: 3.9, delta_gap_eV: 0 },
      { uid: "A", pattern: "anti", energy_rel_kcal_mol: 1.25, gap_eV: null, delta_gap_eV: null }];
    const notLow = sameLevelBadge({ uid: "A", same_level: { pattern: "anti", lowest: false, rows } });
    const table = sameLevelTable({ uid: "B", same_level: { pattern: "syn", lowest: true, rows } });
    return { none: sameLevelBadge({}), lowest: sameLevelBadge({ uid: "B", same_level: { pattern: "syn", lowest: true, rows } }),
      text: notLow?.textContent ?? null, cls: notLow?.getAttribute?.("class") ?? null, title: notLow?.getAttribute?.("title") ?? null,
      tableNone: sameLevelTable({}),
      // Censor (#97 r1, item 4): a mais alta com gap menor dá Δgap negativo; o que arredonda para zero sai sem sinal
      negCells: find(sameLevelTable({ uid: "A", same_level: { pattern: "anti", lowest: false, rows: [
        { uid: "B", pattern: "syn", energy_rel_kcal_mol: 0, gap_eV: 4, delta_gap_eV: 0 },
        { uid: "A", pattern: "anti", energy_rel_kcal_mol: 0.004, gap_eV: 3.9, delta_gap_eV: -0.1 },
        { uid: "C", pattern: "syn", energy_rel_kcal_mol: 2, gap_eV: 4, delta_gap_eV: -0.0001 }] } }), (e) => e.tagName === "tr")
        .map((tr) => find(tr, (e) => e.tagName === "td").map((td) => td.textContent)).filter((c) => c.length),
      cells: find(table, (e) => e.tagName === "tr").map((tr) => find(tr, (e) => e.tagName === "td").map((td) => td.textContent))
        .filter((c) => c.length) };
  })(),
  // Pedido 1616, item 1: tabela "Fechamento da otimização" no detalhe (números sintéticos).
  closure: (() => {
    const c = { converged: true, closure: "overachieved", overachieved: "step", message: "Synthetic step convergence is overachieved.",
      criteria: [{ item: "Energy change", value: -0.000002, tolerance: 0.000005, ratio: 0.4, converged: true },
        { item: "MAX step", value: 0.006, tolerance: 0.004, ratio: 1.5, converged: false }] };
    const t = closureTable({ metadata: { optimization_closure: c } });
    const empty = closureTable({ metadata: { optimization_closure: { ...c, closure: "todos os critérios", message: null, criteria: [] } } });
    return { none: closureTable({}), noMeta: closureTable({ metadata: null }),
      label: closureLabel(c), plain: closureLabel({ closure: "tudo menos a energia" }), nullLabel: closureLabel(null),
      title: find(t, (e) => e.tagName === "h3").map((e) => e.textContent),
      text: t.textContent.includes("Classe: overachieved (passo).") && t.textContent.includes("Synthetic step convergence is overachieved."),
      cells: find(t, (e) => e.tagName === "tr").map((tr) => find(tr, (e) => e.tagName === "td").map((td) => td.textContent))
        .filter((x) => x.length),
      emptyText: empty.textContent.includes("Tabela de critérios não encontrada na saída."),
      // significado da classe em frase simples, classe em destaque (strong) e unidades do ORCA
      meaning: t.textContent.includes("algum outro critério pode passar dela"),
      meaningAll: empty.textContent.includes("Todos os critérios da última tabela ficaram dentro da tolerância."),
      strong: find(t, (e) => e.tagName === "strong").map((e) => e.textContent),
      units: t.textContent.includes("energia em Eh, gradiente em Eh/bohr, passo em bohr") };
  })(),
  // Pedido 0320, item 7: teste de sensibilidade à partida no detalhe (números sintéticos).
  sensitivity: (() => {
    const s = (extra) => ({ start_sensitivity: { state: "ok", shift_deg: 20, n_torsions: 2, dihedral_mean_abs_deg: 1.25,
      dihedral_max_abs_deg: 2.5, delta_energy_kcal_mol: 0.123, delta_gap_eV: -0.0123, note: null, ...extra } });
    return { none: sensitivityText({}), ok: sensitivityText(s({})), one: sensitivityText(s({ n_torsions: 1 })),
      noEnergy: sensitivityText(s({ delta_energy_kcal_mol: null })),
      negative: sensitivityText(s({ delta_energy_kcal_mol: -1.5, delta_gap_eV: 0.02 })),
      tiny: sensitivityText(s({ shift_deg: 12.5, delta_energy_kcal_mol: -0.0004, delta_gap_eV: 0.0005 })),
      incomplete: sensitivityText(s({ state: "incomplete", note: "a deslocada não convergiu" })),
      noNote: sensitivityText(s({ state: "incomplete", note: null })),
      okTip: (() => { const c = sensitivityCell(s({})); return Array.isArray(c) ? c.map((x) => (typeof x === "string" ? x : x.textContent)) : c; })(),
      reading: SENS_READING };
  })(),
  resultNotes: (() => {
    const ok = (key) => ({ key, status: "ok", value: 1.0 });
    const vipea = [ok("HOMO_eV"), ok("IP_eV"), ok("EA_eV")];
    const empty = [ok("HOMO_eV"), { key: "IP_eV", status: "missing", value: null }, { key: "EA_eV", status: "missing", value: null }];
    return [resultNote("xtb", "HOMO_eV", vipea), resultNote("xtb", "hl_gap_eV", vipea), resultNote("xtb", "HOMO_eV", [ok("HOMO_eV")]),
      resultNote("dft", "HOMO_eV", vipea), resultNote("xtb", "HOMO_eV", empty)];
  })(),
  // R6 (E-2): na ficha do sTDA/TD-DFT, a faixa escrita e o λmax do resumo (todos os estados). Estados sintéticos.
  windowNotes: (() => {
    const uv = [{ state: 1, wavelength_nm: 300, oscillator_strength: 0.02 }, { state: 4, wavelength_nm: 210.4, oscillator_strength: 0.9 }];
    const vis = [{ state: 1, wavelength_nm: 480.6, oscillator_strength: 1.1 }, { state: 2, wavelength_nm: 230, oscillator_strength: 0.1 }];
    return [resultNote("stda", "strongest_wavelength_nm_in_window", [], uv), resultNote("tddft", "strongest_wavelength_nm_in_window", [], vis),
      resultNote("stda", "strongest_f_in_window", [], uv), resultNote("stda", "strongest_wavelength_nm_in_window", [], []),
      resultNote("xtb", "strongest_wavelength_nm_in_window", [], uv)];
  })(),
  initialAdvancedOpen,
  results,
  aiAutoCalled: apiCalls.some((c) => c.includes("/ask-ai")),
}));
