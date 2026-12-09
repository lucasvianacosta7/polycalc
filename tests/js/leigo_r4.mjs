// Sprint leigo R4: cartão de resultados (gap fundamental × gap óptico, 1/2/3 unidades), Convergência com N (abre no λ,
// reta dentro do gráfico, faixa nunca "—" sem motivo), eixos do espectro, nome de arquivo com acento e o motivo do
// selo "Atenção". DOM mínimo e API falsa com dados SINTÉTICOS (números inventados, nenhum resultado de pesquisa).
// Uso: node leigo_r4.mjs <pasta web/assets>  → imprime um JSON com o que a tela mostrou.
import { pathToFileURL } from "node:url";
import path from "node:path";

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  append(...items) {
    for (const item of items) {
      if (item === null || item === undefined || item === false) continue;
      const n = item instanceof Node ? item : new Text(String(item)); n.parentNode = this; this.childNodes.push(n);
    }
  }
  replaceChildren(...items) { this.childNodes = []; this.append(...items); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); }
}
class Text extends Node { constructor(t) { super(); this.data = t; } get textContent() { return this.data; } }
class Element extends Node {
  constructor(tag) { super(); this.tagName = tag; this.attributes = {}; this.listeners = {}; this.style = {}; }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === "value") this.value = String(v); }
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
  fire(type, extra = {}) { for (const fn of this.listeners[type] || []) fn({ target: this, preventDefault() {}, stopPropagation() {}, ...extra }); }
  querySelectorAll() { return []; }
}
globalThis.Node = Node;
globalThis.HTMLElement = Element;
globalThis.document = {
  createElement: (tag) => new Element(tag), createElementNS: (_ns, tag) => new Element(tag), createTextNode: (t) => new Text(t),
  addEventListener() {}, getElementById: () => new Element("div"), activeElement: null, documentElement: new Element("html"), querySelector: () => null,
};
globalThis.window = { dispatchEvent() {}, addEventListener() {} };
globalThis.location = { hash: "#/", reload() {} };
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
globalThis.sessionStorage = globalThis.localStorage;

// ---- API falsa: "Polímero 1" com sTDA e xTB em N = 1, 2 e 3 (números inventados) ----
const LAMBDA = { 1: 300, 2: 360, 3: 400 };
let COINCIDE = false;
let THRESHOLD = 0.01;  // Censor (#55 r1): o corte escrito no cartão vem do espectro, não de um 0,01 fixo  // R5: o estado fraco fica abaixo do limiar e a 1ª permitida passa a ser o pico
const GAP = { 1: 5.2, 2: 4.6, 3: 4.3 };
const spectrum = (n) => {
  const c = LAMBDA[n], grid = Array.from({ length: 101 }, (_, i) => c - 50 + i);
  return { label: "sTDA-xTB", module: "stda", run_uid: `RUN-S${n}`, wavelength_nm: grid, intensity: grid.map((x) => 0.8 * Math.exp(-(((x - c) / 12) ** 2))),
    // O pico (f = 0,8) não é a 1ª excitação permitida: antes dele vem um estado fraco, mas permitido (f = 0,05 ≥ 0,01),
    // 60 nm mais longe (Venustas, #45 r1: o gap óptico é o dessa 1ª, não o do pico). E um estado escuro ainda antes.
    window_nm: [c - 50, c + 80], n_states: 4, n_bright: 3, threshold: THRESHOLD, sticks: [
      { state: 1, energy_eV: 1239.84193 / (c + 70), wavelength_nm: c + 70, oscillator_strength: 0.001 },
      { state: 2, energy_eV: 1239.84193 / (c + 60), wavelength_nm: c + 60, oscillator_strength: COINCIDE ? 0.005 : 0.05 },
      { state: 3, energy_eV: 1239.84193 / c, wavelength_nm: c, oscillator_strength: 0.8 },
      { state: 4, energy_eV: 1239.84193 / (c - 40), wavelength_nm: c - 40, oscillator_strength: 0.1 }] };
};
let CONV_N = [1, 2, 3];
let LUMO_UP = 0;   // R7 (L6): LUMO acima de zero (EA negativa), sintético
let LEVELS = { label: "xTB", module: "xtb" };   // Censor (#64, 4): níveis de DFT, onde LUMO não é −EA
const SPEC_PRM = { method: "stda", solvation: "alpb", solvent: "chloroform" };
function route(url) {
  const u = new URL(url, "http://x"); const q = Object.fromEntries(u.searchParams);
  if (u.pathname.endsWith("/overview")) {
    return { n_units: [1, 2, 3], default_n: 3, variants: ["truncated"], polymers: ["Polímero 1"], experimental_keys: [], min_points: 3, n_runs: 6,
      n_structure_mismatch: 0, coverage: { 1: { spectra_polymers: ["Polímero 1"] }, 2: { spectra_polymers: ["Polímero 1"] }, 3: { spectra_polymers: ["Polímero 1"] } },
      status: [], quantities: { homo: { label: "HOMO" }, lumo: { label: "LUMO" }, gap: { label: "Gap" }, e_lmax: { label: "λmax (energia da transição mais forte)" } },
      labels: [{ label: "xTB", module: "xtb", n_runs: 3, quantities: ["gap", "homo", "lumo"], n_units: [1, 2, 3] },
        { label: "sTDA-xTB", module: "stda", n_runs: 3, quantities: ["e_lmax"], n_units: [1, 2, 3], has_spectrum: true }] };
  }
  if (u.pathname.endsWith("/levels")) {
    const n = Number(q.n_units);
    return { n_units: n, polymers: [{ polymer: "Polímero 1", experimental: {}, series: [{ ...LEVELS, run_uid: `RUN-X${n}`, homo: -6.0, lumo: -6.0 + GAP[n] + LUMO_UP, gap: GAP[n], origin: {} }] }], missing: [] };
  }
  // R6 (E-4): oligômeros do estudo e parâmetros da execução dos níveis. Dados sintéticos.
  if (u.pathname.endsWith("/oligomers")) {
    return [1, 2, 3].map((n) => ({ polymer: "Polímero 1", variant: "truncated", n_units: n, formula: `C${5 * n}H${4 * n + 2}S${n}`, end_group_treatment: "hydrogen" }));
  }
  if (u.pathname.startsWith("/api/runs/RUN-X")) return { parameters: { method: "gfn2", solvation: "none" } };
  // sTDA: a fase do espectro vem da execução dele; aqui com solvente, para a linha dizer de qual etapa é cada fase.
  if (u.pathname.startsWith("/api/runs/RUN-S")) return { parameters: SPEC_PRM };
  if (u.pathname.endsWith("/spectra")) return { polymer: q.polymer, n_units: Number(q.n_units), series: [spectrum(Number(q.n_units))] };
  if (u.pathname.endsWith("/convergence")) {
    const pts = CONV_N.map((n) => ({ n, value: 1239.84193 / (LAMBDA[n] || 420 + n) }));
    const fit = pts.length >= 3 ? { intercept: 2.5, slope: 2.0, r2: 0.99, n: pts.length } : null;
    return { quantity: q.quantity, label: q.label, polymers: [{ polymer: "Polímero 1", points: pts, fit,
      range: pts.length >= 4 ? [2.4, 2.6] : null, reason: fit ? null : "São precisos 3 pontos para a reta em 1/N; há 2." }], asked: q.quantity };
  }
  throw new Error(`rota não prevista no teste: ${url}`);
}
const asked = [];
globalThis.fetch = async (url) => {
  const u = new URL(url, "http://x"); if (u.pathname.endsWith("/convergence")) asked.push(u.searchParams.get("quantity"));
  const b = JSON.stringify(route(url)); return { status: 200, ok: true, text: async () => b, json: async () => JSON.parse(b) };
};

const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };
const find = (root, pred) => walk(root).filter(pred);
const has = (el, cls) => el.className.split(/\s+/).includes(cls);
const settle = () => new Promise((r) => setTimeout(r, 20));
const assets = path.resolve(process.argv[2]);
const imp = (f) => import(pathToFileURL(path.join(assets, f)).href);
const { tabAnalysis, safeFileName, opticalGap, transitionShares, pairCategory, wavefunctionNote, scaleNote, importReport, homoText, calculatedLine, POSITIVE_LUMO_NOTE } = await imp("analysis.js");
const { xyChart } = await imp("charts.js");
const { spectrumChart, SPECTRUM_Y_LABEL } = await imp("ui.js");
const { warningReasons } = await imp("pipeline.js");
const out = {};
// Venustas (#55 r1): fase igual nas duas etapas diz uma vez; sTDA sem registro de solvatação não ganha fase inventada.
out.phases = [calculatedLine({ n: 2, prm: { solvation: "none" }, specPrm: { solvation: "none" } }),
  calculatedLine({ n: 2, prm: { solvation: "none" }, specPrm: { method: "stda" } }),
  calculatedLine({ n: 2, prm: { solvation: "cpcmx", solvent: "water" }, specPrm: { solvation: "cpcmx", solvent: "water" } })];

// 1) Cartão: abre em 3 unidades (default_n), com os dois gaps lado a lado e a tabela por tamanho.
const body = new Element("div");
await tabAnalysis({ uid: "PRJ-R4" }, body);
await settle(); await settle();
const card = find(body, (e) => e.tagName === "section" && has(e, "answer"))[0];
const sizes = find(card, (e) => has(e, "answer-sizes"))[0];
out.card = {
  items: find(card, (e) => has(e, "answer-item")).map((e) => e.textContent),
  explain: find(card, (e) => e.tagName === "p" && e.textContent.startsWith("O gap fundamental")).map((e) => e.textContent),
  calcLine: find(card, (e) => e.tagName === "p" && has(e, "calc-line")).map((e) => e.textContent),
  sizeHead: sizes ? find(sizes, (e) => e.tagName === "th").map((e) => e.textContent) : [],
  sizeRows: sizes ? find(sizes, (e) => e.tagName === "tr").slice(1).map((tr) => find(tr, (e) => e.tagName === "td").map((td) => td.textContent)) : [],
  limit: sizes ? find(sizes, (e) => e.getAttribute("role") === "note").map((e) => e.textContent)[0] : null,
};
// "Abrir Convergência com N" leva à sub-aba, que abre no λmax.
find(card, (e) => e.tagName === "button" && e.textContent === "Abrir Convergência com N")[0].fire("click");
await settle(); await settle();
const conv = () => {
  const svg = find(body, (e) => e.tagName === "svg" && has(e, "chart") && (e.getAttribute("aria-label") || "").includes("em função de"))[0];
  const tbl = find(body, (e) => e.tagName === "table").pop();
  const head = find(tbl, (e) => e.tagName === "th").map((e) => e.textContent);
  const row = find(find(tbl, (e) => e.tagName === "tbody")[0], (e) => e.tagName === "td").map((e) => e.textContent);
  const line = find(svg, (e) => e.tagName === "line" && has(e, "dashed"))[0];
  const yTicks = find(svg, (e) => e.tagName === "text" && e.getAttribute("text-anchor") === "end").map((e) => Number(e.textContent.replace(",", ".")));
  return { asked: asked.at(-1), aria: svg.getAttribute("aria-label"), head, row, clip: line ? line.getAttribute("clip-path") : null,
    // Y do intercepto (2,5 eV) dentro do eixo y: entre a menor e a maior marca.
    yMin: Math.min(...yTicks), yMax: Math.max(...yTicks) };
};
out.conv3 = conv();
// Com 4 tamanhos há faixa, em eV e em nm.
CONV_N = [1, 2, 3, 4];
const sel = find(body, (e) => e.tagName === "select" && e.getAttribute("id") === "an-eixo-x")[0];
sel.value = "inv"; sel.fire("change");
await settle(); await settle();
out.conv4 = conv();

// 2) xyChart: reta que vai até 1/N = 0 entra no domínio y (antes saía do gráfico).
const chart = xyChart({ series: [{ label: "a", cls: "series-1", points: [{ x: 1, y: 5 }, { x: 0.5, y: 4.5 }, { x: 1 / 3, y: 4.3 }] }],
  lines: [{ cls: "series-1", dashed: true, x1: 0, y1: 3.0, x2: 1, y2: 5 }], xLabel: "1/N", yLabel: "E (eV)", xDomain: [0, 1.02] });
const ys = find(chart, (e) => e.tagName === "text" && e.getAttribute("text-anchor") === "end").map((e) => Number(e.textContent.replace(",", ".")));
const dashed = find(chart, (e) => e.tagName === "line" && has(e, "dashed"))[0];
out.xy = { yMin: Math.min(...ys), yMax: Math.max(...ys), clip: dashed.getAttribute("clip-path"), clipPaths: find(chart, (e) => e.tagName === "clipPath").length };

// 3) Espectro numa janela estreita (250–390 nm): várias marcas numeradas no x e números no y.
const sp = spectrumChart({ wavelength_nm: Array.from({ length: 141 }, (_, i) => 250 + i), intensity: Array.from({ length: 141 }, () => 0.1),
  sticks: [{ state: 1, wavelength_nm: 300, oscillator_strength: 0.6 }] });
const texts = find(sp, (e) => e.tagName === "text").map((e) => [e.getAttribute("text-anchor"), e.textContent]);
out.spectrum = { x: texts.filter(([a, t]) => a === "middle" && /^\d+$/.test(t)).map(([, t]) => Number(t)),
  y: texts.filter(([a]) => a === "end").map(([, t]) => t),
  // R7 (L5): o eixo y diz o que é f
  yLabel: find(sp, (e) => e.tagName === "text" && (e.getAttribute("transform") || "").startsWith("rotate(-90")).map((e) => e.textContent),
  yLabelConst: SPECTRUM_Y_LABEL };

// 4) Nome de arquivo e gap óptico.
out.names = [safeFileName("Polímero 1_N3_resultados.csv"), safeFileName("Açaí/ç?*_N1_espectro.png")];
out.optical = [opticalGap({ sticks: [{ wavelength_nm: 400, oscillator_strength: 0.5 }] }),
  opticalGap({ threshold: 0.2, sticks: [{ energy_eV: 2.0, wavelength_nm: 620, oscillator_strength: 0.1 }, { energy_eV: 2.5, wavelength_nm: 496, oscillator_strength: 0.5 }] }),
  opticalGap(null), opticalGap({ sticks: [{ energy_eV: 2.0, oscillator_strength: 0.001 }] })];

// 5) "Atenção" com motivo: aviso do centro de massa em 2 tamanhos, frase simples e o que afeta.
const reason = warningReasons({ status: "completed_with_warnings", warnings: [], errors: [], run_warnings: [{ kind: "quad_origin",
  text: "A geometria final do xTB ficou com o centro de massa fora da origem.", affects: "Afeta só o quadrupolo.", fix: "Ligue a opção.",
  where: ["xtb · 2 unidades", "xtb · 3 unidades"], details: ["texto técnico"] }] });
out.reason = { text: reason.textContent, role: reason.getAttribute("role"), details: find(reason, (e) => e.tagName === "details").length };
out.reasonEmpty = warningReasons({ status: "completed_with_warnings", warnings: [], errors: [], run_warnings: [] })?.textContent ?? null;
out.reasonOk = warningReasons({ status: "completed", warnings: [], errors: [], run_warnings: [] });
// 6) R5 (G2): porcentagens = peso × 100 e o resto; soma > 1 (arredondamento) normaliza.
out.shares = [transitionShares([{ weight: 0.5 }, { weight: 0.2 }, { weight: 0.1 }]),
  transitionShares([{ weight: 0.7 }, { weight: 0.35 }]), transitionShares([]),
  transitionShares([{ weight: 0.285 }, { weight: 0.285 }, { weight: 0.425 }])];
// Cálculo irrestrito: o par de cada spin tem a cor do par sem spin; par fora da lista vai para "outros".
out.pairCats = [{ from: "HOMO", to: "LUMO" }, { from: "HOMO β", to: "LUMO β" }, { from: "HOMO−1 α", to: "LUMO+1 α" },
  { from: "HOMO−3", to: "LUMO" }, { from: "7", to: "8" }].map(pairCategory);
// Pedido 0820 A3: o aviso de função de onda misturada vem pronto do servidor e vira nota; sem aviso, nada aparece.
const wfNote = wavefunctionNote({ wavefunction_note: "Mistura tipos de função de onda: teste." });
out.wfNote = { text: wfNote.textContent, cls: wfNote.className, role: wfNote.getAttribute("role"),
  none: [wavefunctionNote({ wavefunction_note: null }), wavefunctionNote({}), wavefunctionNote(null)] };
// Pedido 1205: o aviso de escala de referência também vem pronto do servidor; sem aviso, nada aparece.
const scNote = scaleNote({ scale_note: "Escalas misturadas: teste." });
out.scNote = { text: scNote.textContent, cls: scNote.className, role: scNote.getAttribute("role"),
  none: [scaleNote({ scale_note: null }), scaleNote({}), scaleNote(null)] };
const rep = (extra) => importReport({ n_values: 2, n_polymers: 1, keys: ["HOMO_eV"], unmatched: [], ...extra });
out.importReports = [rep({ scale_refused: ["P1"] }), rep({ scale_refused: [] }), rep({}), rep({ unmatched: ["X"] })]
  .map((e) => ({ cls: e.className, text: e.textContent }));
out.homoTexts = [homoText({ homo_index: 2 }), homoText({ homo_index: 2, homo_index_beta: 1 }),
  homoText({ homo_index: 2, homo_index_beta: null })];
// 7) R5 (menor 1): quando a 1ª permitida é o próprio pico, o cartão diz que coincide (e que nem sempre coincide).
COINCIDE = true;
THRESHOLD = 0.02;
const body2 = new Element("div");
await tabAnalysis({ uid: "PRJ-R5" }, body2);
await settle(); await settle();
const card2 = find(body2, (e) => e.tagName === "section" && has(e, "answer"))[0];
out.coincide = find(card2, (e) => has(e, "answer-item")).map((e) => e.textContent)[4];
// 8) R7 (L6): com o LUMO do xTB acima de zero, a tabela por tamanho traz a ressalva; abaixo de zero, não.
const lumoNote = async () => {
  const b = new Element("div");
  await tabAnalysis({ uid: "PRJ-R7" }, b);
  await settle(); await settle();
  const c = find(b, (e) => e.tagName === "section" && has(e, "answer"))[0];
  const sz = find(c, (e) => has(e, "answer-sizes"))[0];
  return sz ? find(sz, (e) => e.getAttribute("role") === "note" && e.textContent === POSITIVE_LUMO_NOTE).length : null;
};
out.lumoNote = { below: await lumoNote() };
LUMO_UP = 10;
out.lumoNote.above = await lumoNote();
LEVELS = { label: "DFT", module: "dft" };
out.lumoNote.dftAbove = await lumoNote();
LEVELS = { label: "xTB", module: "xtb" };
LUMO_UP = 0;
console.log(JSON.stringify(out));
