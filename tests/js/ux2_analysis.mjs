// UX v2, lotes 1A e 1B: abre a aba Análises num DOM mínimo, com a API respondida por dados SINTÉTICOS (nenhum dado real).
// Projeto de teste: 4 polímeros; em N = 1 todos têm HOMO/LUMO, em N = 2 só P3HT; espectro só em P3HT e PTQ10 (N = 1);
// D18 e PM6 com pipeline rodando (TD-DFT, N = 1). A API falsa imita a do 1B: coverage, default_n, status, missing e
// espectro na janela de exibição (window_nm), com eixo comum quando a tela pede window_min_nm/window_max_nm.
// Revisões do 1B: cenário "pacote" (pacote pronto, falha, sem cálculo e os motivos nos Espectros) e cenário "fora"
// (estado claro fora de 50–2000 nm: n_bright = 1, nenhum estado claro no eixo).
// Uso: node ux2_analysis.mjs <pasta web/assets>  → imprime um JSON com o que a tela mostrou.
import { pathToFileURL } from "node:url";
import path from "node:path";

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  append(...items) {
    for (const item of items) { const n = item instanceof Node ? item : new Text(String(item)); n.parentNode = this; this.childNodes.push(n); }
  }
  replaceChildren(...items) { this.childNodes = []; this.append(...items); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
}
class Text extends Node { constructor(t) { super(); this.data = t; } get textContent() { return this.data; } }
class Element extends Node {
  constructor(tag) { super(); this.tagName = tag; this.attributes = {}; this.listeners = {}; this.style = {}; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) { delete this.attributes[k]; }
  get className() { return this.attributes.class || ""; }
  set className(v) { this.attributes.class = v; }
  get classList() {
    const el = this, list = () => el.className.split(/\s+/).filter(Boolean);
    return { contains: (c) => list().includes(c), add: (c) => { el.className = [...new Set([...list(), c])].join(" "); },
      remove: (c) => { el.className = list().filter((x) => x !== c).join(" "); },
      toggle: (c, on) => { (on ?? !list().includes(c)) ? this.add(c) : this.remove(c); } };
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  fire(type, extra = {}) {
    for (const fn of this.listeners[type] || []) fn({ target: this, preventDefault() {}, stopPropagation() {}, ...extra });
  }
}
globalThis.Node = Node;
globalThis.HTMLElement = Element;
globalThis.document = {
  createElement: (tag) => new Element(tag), createElementNS: (_ns, tag) => new Element(tag),
  createTextNode: (t) => new Text(t), addEventListener() {}, getElementById: () => new Element("div"), activeElement: null,
};
globalThis.window = { dispatchEvent() {} };

// ---- API falsa (dados sintéticos) ----
// Cenário "base": 4 polímeros; N = 1 todos com xTB, só P3HT e PTQ10 com TD-DFT e espectro; N = 2 só P3HT.
// Cenário "grande": 10 polímeros (A01…A10), todos com espectro em N = 1; A01 só com estado escuro (f < 0,01) no eixo.
const TD = "TD-DFT teste/base";
const level = (homo, lumo, label = "xTB") => ({ label, module: label === "xTB" ? "xtb" : "tddft", run_uid: `RUN-${label}`,
  homo, lumo, gap: lumo - homo, origin: { homo: "sintético", lumo: "sintético" } });
const span = (lo, hi) => Array.from({ length: hi - lo + 1 }, (_, i) => lo + i);
const band = (grid, center) => grid.map((x) => Math.exp(-(((x - center) / 12) ** 2)));
// Janela de exibição como a do servidor: estado claro ± 50 nm (2 × FWHM de 25), ou a janela pedida.
const spectrum = (p, center, bright = true, win = null) => {
  const [lo, hi] = win || [center - 50, center + 50];
  const grid = span(lo, hi);
  return { label: TD, module: "tddft", variant: "truncated", run_uid: `RUN-${p}`, wavelength_nm: grid, intensity: band(grid, center),
    window_nm: [lo, hi], n_states: 2, n_below: 1, n_above: 0, n_bright_outside: 0, cut: false, n_bright: bright ? 1 : 0,
    sticks: [{ state: 1, energy_eV: 1239.84 / center, wavelength_nm: center, oscillator_strength: bright ? 0.5 : 0.005 }] };
};
const STATUS = [{ polymer: "D18", state: "running", running: [{ stage: "tddft", n_units: 1 }] }, { polymer: "P3HT", state: "done", running: [] },
  { polymer: "PM6", state: "running", running: [{ stage: "tddft", n_units: 1 }] }, { polymer: "PTQ10", state: "done", running: [] }];
const SCENARIOS = {
  base: {
    polymers: ["D18", "P3HT", "PM6", "PTQ10"], n_units: [1, 2],
    levels: (n) => (n === 1 ? ["D18", "P3HT", "PM6", "PTQ10"] : ["P3HT"]).map((p, i) => ({ polymer: p, variant: "truncated", experimental: {},
      series: [level(-5 - i * 0.1, -2 - i * 0.1), ...(n === 1 && ["P3HT", "PTQ10"].includes(p) ? [level(-5.5, -1.5, TD)] : [])] })),
    spectra: (p, n, win) => (n === 1 && ["P3HT", "PTQ10"].includes(p) ? [spectrum(p, p === "P3HT" ? 300 : 340, true, win)] : []),
    coverage: { 1: ["P3HT", "PTQ10"], 2: [] }, names: { 1: ["D18", "P3HT", "PM6", "PTQ10"], 2: ["P3HT"] }, default_n: 1, status: STATUS,
    missing: (n) => (n === 2 ? [{ polymer: "D18", reason: "running" }, { polymer: "PM6", reason: "running" }, { polymer: "PTQ10", reason: "no_n" }] : []),
  },
  grande: {
    polymers: Array.from({ length: 10 }, (_, i) => `A${String(i + 1).padStart(2, "0")}`), n_units: [1],
    levels: () => SCENARIOS.grande.polymers.map((p, i) => ({ polymer: p, variant: "truncated", experimental: {}, series: [level(-5 - i * 0.05, -2)] })),
    // A01: estados só abaixo de 250 nm (a curva no eixo seria só a cauda de um pico a 200 nm).
    spectra: (p, _n, win) => [p === "A01" ? spectrum(p, 200, false, win) : spectrum(p, 300 + 5 * Number(p.slice(1)), true, win)],
    coverage: { 1: Array.from({ length: 10 }, (_, i) => `A${String(i + 1).padStart(2, "0")}`) }, default_n: 1, status: [],
    missing: () => [],
  },
  // D18 rodando (DFT, N = 2); PM6 com pacote pronto (modo pacote, ninguém executa); PTQ10 com o último pipeline falho;
  // Q1 só com xTB em N = 1; Q2 só em N = 2; X9 sem pipeline e sem resultado. Espectro só em P3HT (N = 1).
  pacote: {
    polymers: ["D18", "P3HT", "PTQ10", "Q1", "Q2"], n_units: [1, 2],
    levels: (n) => (n === 1 ? ["D18", "P3HT", "PTQ10", "Q1"] : ["Q2"]).map((p, i) => ({ polymer: p, variant: "truncated", experimental: {}, series: [level(-5 - i * 0.1, -2)] })),
    spectra: (p, n, win) => (n === 1 && p === "P3HT" ? [spectrum(p, 300, true, win)] : []),
    coverage: { 1: ["P3HT"], 2: [] }, names: { 1: ["D18", "P3HT", "PTQ10", "Q1"], 2: ["Q2"] }, default_n: 1,
    status: [{ polymer: "D18", state: "running", running: [{ stage: "dft", n_units: 2 }] }, { polymer: "P3HT", state: "done", running: [] },
      { polymer: "PM6", state: "ready", running: [] }, { polymer: "PTQ10", state: "failed", running: [] }, { polymer: "Q1", state: "done", running: [] },
      { polymer: "Q2", state: "done", running: [] }, { polymer: "X9", state: "none", running: [] }],
    missing: (n) => (n === 1 ? [{ polymer: "PM6", reason: "ready" }] : []),
  },
  // B01: o único estado claro está a 2300 nm; o servidor desloca a janela para 1900–2000 e o eixo só tem um estado escuro.
  fora: {
    polymers: ["B01"], n_units: [1],
    levels: () => [{ polymer: "B01", variant: "truncated", experimental: {}, series: [level(-5, -2)] }],
    spectra: (p, _n, win) => [{ ...spectrum(p, 1950, false, win || [1900, 2000]), n_bright: 1, n_bright_outside: 1, n_below: 0, n_above: 1 }],
    coverage: { 1: ["B01"] }, names: { 1: ["B01"] }, default_n: 1, status: [], missing: () => [],
  },
};
let SC = SCENARIOS.base;
const calls = [];
function route(url) {
  const u = new URL(url, "http://x"); const q = Object.fromEntries(u.searchParams);
  calls.push(u.pathname.split("/").pop() + (q.n_units ? `?n=${q.n_units}` : "") + (q.window_min_nm ? `&w=${q.window_min_nm}-${q.window_max_nm}` : ""));
  if (u.pathname.endsWith("/overview")) {
    const coverage = Object.fromEntries(Object.entries(SC.coverage).map(([n, list]) => [n, { spectra_polymers: list, spectra: list.length,
      ...(SC.names ? { names: SC.names[n] } : {}) }]));
    return { coverage, default_n: SC.default_n, status: SC.status, pending: SC.status.filter((x) => x.state === "running").map((x) => x.polymer),
      n_units: SC.n_units, variants: ["truncated"], polymers: SC.polymers, experimental_keys: [], min_points: 3, n_runs: 7,
      n_structure_mismatch: 0, quantities: { homo: { label: "HOMO" }, lumo: { label: "LUMO" }, gap: { label: "Gap" } },
      labels: [{ label: "xTB", module: "xtb", n_runs: 5, quantities: ["gap", "homo", "lumo"], n_units: SC.n_units, has_spectrum: false },
        { label: TD, module: "tddft", n_runs: 2, quantities: ["gap", "homo", "lumo"], n_units: [1], has_spectrum: true }] };
  }
  if (u.pathname.endsWith("/levels")) {
    const n = Number(q.n_units), polymers = SC.levels(n);
    return { n_units: n, variant: q.variant, polymers, missing: SC.missing(n), labels: [...new Set(polymers.flatMap((p) => p.series.map((s) => s.label)))].sort() };
  }
  if (u.pathname.endsWith("/spectra")) {
    return { polymer: q.polymer, n_units: Number(q.n_units), fwhm_nm: Number(q.fwhm_nm), note: "Nota sintética.", series: SC.spectra(q.polymer, Number(q.n_units), q.window_min_nm ? [Number(q.window_min_nm), Number(q.window_max_nm)] : null) };
  }
  throw new Error(`rota não prevista no teste: ${url}`);
}
globalThis.fetch = async (url) => { const body = JSON.stringify(route(url)); return { status: 200, ok: true, text: async () => body }; };

// ---- utilitários de leitura do DOM falso ----
const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };
const find = (root, pred) => walk(root).filter(pred);
const has = (el, cls) => el.className.split(/\s+/).includes(cls);
const settle = () => new Promise((r) => setTimeout(r, 20));
const notes = (root) => find(root, (e) => e.getAttribute("role") === "note").map((e) => e.textContent);
const tableOf = (root) => {
  const tbl = find(root, (e) => e.tagName === "table").pop();
  if (!tbl) return null;
  return { head: find(tbl, (e) => e.tagName === "th").map((e) => e.textContent),
    first: find(find(tbl, (e) => e.tagName === "tbody")[0], (e) => e.tagName === "td").slice(0, 2).map((e) => e.textContent) };
};
function readSpectra(root) {
  const svg = find(root, (e) => e.tagName === "svg" && has(e, "chart"))[0];
  const curves = svg ? find(svg, (e) => e.tagName === "path" && has(e, "line")) : [];
  const xTicks = !svg ? [] : find(svg, (e) => e.tagName === "text" && e.getAttribute("text-anchor") === "middle" && !has(e, "axis-label")).map((e) => Number(e.textContent.replace(",", ".")));
  return { curves: curves.map((p) => p.childNodes.map((c) => c.textContent).join("")), style: svg ? svg.getAttribute("style") : null,
    aria: svg ? svg.getAttribute("aria-label") : null, xMin: Math.min(...xTicks), xMax: Math.max(...xTicks), notes: notes(root),
    empty: find(root, (e) => has(e, "empty")).map((e) => e.textContent), table: tableOf(root),
    muted: find(root, (e) => e.tagName === "p" && has(e, "muted")).map((e) => e.textContent),
    origin: find(root, (e) => has(e, "origin-note")).map((e) => e.textContent),
    dashed: curves.map((c) => has(c, "dashed")), legendDashed: find(root, (e) => has(e, "swatch") && has(e, "dashed")).length };
}
const select = (root, id) => find(root, (e) => e.tagName === "select" && e.getAttribute("id") === id)[0];
const choose = async (root, id, value) => { const s = select(root, id); s.value = value; s.fire("change"); await settle(); };
const tab = async (root, name) => { find(root, (e) => e.tagName === "button" && e.textContent === name)[0].fire("click"); await settle(); };

const assets = path.resolve(process.argv[2]);
const { ANSWER, tabAnalysis } = await import(pathToFileURL(path.join(assets, "analysis.js")).href);
ANSWER.show = false;  // os cenários abaixo leem os gráficos; o cartão de resposta tem o cenário próprio, no fim
const { levelDiagram } = await import(pathToFileURL(path.join(assets, "charts.js")).href);

// Cenário base
const body = new Element("div");
await tabAnalysis({ uid: "PRJ-TESTE" }, body);
await settle();
const selectedN = find(select(body, "an-unidades-n-"), (e) => e.tagName === "option" && e.getAttribute("selected") !== null).map((e) => e.getAttribute("value"));
const levelSvg = find(body, (e) => e.tagName === "svg" && has(e, "levels"))[0];
const strip = find(body, (e) => has(e, "coverage-strip"))[0];
const out = {
  strip: strip ? { text: strip.textContent, cls: strip.className, role: strip.getAttribute("role") } : null,
  levels: {
    n: selectedN, categories: find(levelSvg, (e) => e.tagName === "text" && has(e, "category")).map((e) => e.textContent),
    rotated: find(levelSvg, (e) => e.tagName === "text" && has(e, "category") && e.getAttribute("transform")).length,
    viewBox: levelSvg.getAttribute("viewBox"), style: levelSvg.getAttribute("style"), notes: notes(body),
    legends: find(body, (e) => has(e, "chart-legend")).length,
    chipSwatches: find(body, (e) => e.tagName === "button" && has(e, "chip") && find(e, (x) => has(x, "swatch")).length).length,
  },
};
// Toggle de nível por gráfico (07/12): abre no xTB; "Sobrepor níveis" volta à escolha livre por protocolo.
const toggleOf = (root) => find(root, (e) => has(e, "level-toggle")).map((tg) => find(tg, (e) => e.tagName === "button")
  .map((bt) => `${bt.textContent}${bt.getAttribute("aria-pressed") === "true" ? " *" : ""}`));
out.levels.toggle = toggleOf(body);
await tab(body, "Sobrepor níveis");
out.levelsOverlay = { notes: notes(body), toggle: toggleOf(body),
  chipSwatches: find(body, (e) => e.tagName === "button" && has(e, "chip") && find(e, (x) => has(x, "swatch")).length).length };
await tab(body, "Espectros");
out.spectra = readSpectra(body);
out.spectra.toggle = toggleOf(body);
await choose(body, "an-pol-mero", "P3HT");
out.spectraOne = readSpectra(body);
await tab(body, "Níveis de energia");
await choose(body, "an-unidades-n-", "2");
out.levelsN2 = { notes: notes(body) };
out.calls = calls.splice(0);

// Cenário grande: a leitura para nos 6 primeiros polímeros com espectro; A01 não vira curva falsa.
SC = SCENARIOS.grande;
const big = new Element("div");
await tabAnalysis({ uid: "PRJ-TESTE-2" }, big);
await settle();
await tab(big, "Espectros");
const bigCalls = calls.splice(0).filter((c) => c.startsWith("spectra"));
out.big = { ...readSpectra(big), calls: bigCalls.filter((c) => !c.includes("&w=")).length, commonAxisCalls: bigCalls.filter((c) => c.includes("&w=")).length };
// Só A01 escolhido: estado vazio que diz por quê.
await choose(big, "an-pol-mero", "A01");
out.blindOnly = readSpectra(big);

// Diagramas avulsos: 1 polímero (largura mínima de 760, nome na horizontal) e 20 polímeros de nome longo (largura do conteúdo).
const one = { n_units: 1, polymers: [{ polymer: "A", experimental: {}, series: ["p1", "p2", "p3"].map((l) => level(-5, -2, l)) }] };
const svg1 = levelDiagram(one, ["p1", "p2", "p3"], { showExperimental: false });
out.single = { viewBox: svg1.getAttribute("viewBox"), style: svg1.getAttribute("style") };
const many = { n_units: 1, polymers: Array.from({ length: 20 }, (_, i) => ({ polymer: `Polimero-longo-${i}`, experimental: {}, series: ["p1", "p2", "p3"].map((l) => level(-5, -2, l)) })) };
const svg20 = levelDiagram(many, ["p1", "p2", "p3"], { showExperimental: false });
out.many = { viewBox: svg20.getAttribute("viewBox"), rotated: find(svg20, (e) => has(e, "category") && e.getAttribute("transform")).length };
// Revisões do 1B: pacote pronto, falha e sem cálculo na faixa; motivos nos Níveis e nos Espectros.
SC = SCENARIOS.pacote;
const pkg = new Element("div");
await tabAnalysis({ uid: "PRJ-TESTE-3" }, pkg);
await settle();
const pkgStrip = find(pkg, (e) => has(e, "coverage-strip"))[0];
out.pacote = { strip: { text: pkgStrip.textContent, cls: pkgStrip.className }, levelNotes: notes(pkg) };
await tab(pkg, "Espectros");
out.pacote.spectra = readSpectra(pkg);
calls.splice(0);

// Estado claro fora de 50–2000 nm: não é "nenhum estado com f ≥ 0,01".
SC = SCENARIOS.fora;
const off = new Element("div");
await tabAnalysis({ uid: "PRJ-TESTE-4" }, off);
await settle();
await tab(off, "Espectros");
out.fora = readSpectra(off);
calls.splice(0);

// Sprint leigo R1, item 5: cartão de resposta no topo (λmax da transição mais forte; níveis de DFT/TD-DFT antes do xTB).
SC = SCENARIOS.base;
ANSWER.show = true;
const ans = new Element("div");
await tabAnalysis({ uid: "PRJ-TESTE-5" }, ans);
await settle(); await settle();
const card = () => find(ans, (e) => has(e, "answer") && e.tagName === "section")[0];
const items = () => find(card(), (e) => has(e, "answer-item")).map((e) => e.textContent);
out.answer = { first: items(), buttons: find(card(), (e) => e.tagName === "button" && !has(e, "on") && e.textContent.startsWith("Baixar"))
  .map((b) => `${b.textContent}${b.getAttribute("disabled") !== null && b.getAttribute("disabled") !== "false" ? " (desligado)" : ""}`) };
const pol = find(card(), (e) => e.tagName === "select" && e.getAttribute("aria-label") === "Polímero")[0];
pol.value = "P3HT"; pol.fire("change");
await settle(); await settle();
out.answer.p3ht = items();
out.answer.note = find(card(), (e) => e.tagName === "p" && e.textContent.startsWith("Níveis do")).map((e) => e.textContent);
out.answer.chart = find(card(), (e) => e.tagName === "svg").length;

// Tabela baixada do cartão: nome de polímero inventado que a planilha abriria como fórmula sai com o prefixo '.
const blobs = [];
URL.createObjectURL = (b) => { blobs.push(b); return "blob:teste"; };
URL.revokeObjectURL = () => {};
document.body = new Element("body");
Element.prototype.click = function () {};
Element.prototype.remove = function () {};
const HOSTIL = '=HYPERLINK("x")';
SC = { ...SCENARIOS.fora, polymers: [HOSTIL], coverage: { 1: [HOSTIL] }, names: { 1: [HOSTIL] },
  levels: () => [{ polymer: HOSTIL, variant: "truncated", experimental: {}, series: [level(-5, -2)] }] };
const fx = new Element("div");
await tabAnalysis({ uid: "PRJ-TESTE-6" }, fx);
await settle(); await settle();
find(fx, (e) => e.tagName === "button" && e.textContent === "Baixar tabela (CSV)")[0].fire("click");
out.answer.csv = blobs.length ? (await blobs[0].text()).replace(/^\ufeff/, "").split("\n") : null;
console.log(JSON.stringify(out));
