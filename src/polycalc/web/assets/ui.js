// Utilitários de interface: criação de elementos, modal, toast, visualizador molecular e gráfico.

import { stateLabel, stateOf } from "./states.js";

const SVG_NS = "http://www.w3.org/2000/svg";

// Modo apresentação: ?apresentacao=1 liga (fica guardado no navegador), ?apresentacao=0 desliga.
// Esconde da tela o que é de operação (instalação, ambiente, filas, novo cálculo) e as análises que pedem dado experimental.
export function presentationMode() {
  try {
    const q = new URLSearchParams(location.search).get("apresentacao");
    if (q !== null) localStorage.setItem("polycalc.apresentacao", q === "0" ? "0" : "1");
    return localStorage.getItem("polycalc.apresentacao") === "1";
  } catch {
    return false;
  }
}

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "html") el.innerHTML = value; // usado apenas para SVG gerado pelo RDKit no servidor
    else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else if (key === "style" && typeof value === "object") Object.assign(el.style, value);
    else if (value === true) el.setAttribute(key, "");
    else el.setAttribute(key, value);
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined) continue;
    if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

// Glifos de estado vazio: traço fino de fórmula estrutural, sem cor própria
// (currentColor), só decoração. Anel = estrutura; cadeia = sequência; unidade repetida = polímero; cadeia lateral = ramificação.
const GLYPHS = {
  ring: [["polygon", { points: "24,10 36.1,17 36.1,31 24,38 11.9,31 11.9,17" }],
    ["path", { d: "M24 13.9 32.7 18.96M32.7 29.04 24 34.1M15.3 29.04V18.96" }]],
  chain: [["polyline", { points: "6,32 15,18 24,28 33,14 42,24" }]],
  repeat: [["path", { d: "M14 8H9V40H14M34 8H39V40H34" }],
    ["polygon", { points: "24,16 30.9,20 30.9,28 24,32 17.1,28 17.1,20" }]],
  sidechain: [["path", { d: "M8 28 L18 22 L28 28 L40 21" }],
    ["path", { d: "M18 22 L18 11 L26 7" }],
    ["circle", { cx: "28", cy: "14", r: "1.6" }]],
};
export function glyph(kind, cls = "glyph") {
  return s("svg", { class: cls, viewBox: "0 0 48 48", "aria-hidden": "true", focusable: "false" },
    ...GLYPHS[kind].map(([tag, attrs]) => s(tag, attrs)));
}

let hexSeq = 0;
// v1.2 · malha "blueprint": hexágonos (56×48,5) + sub-grade ortogonal fina (14 px, 25 %) + cruzetas de
// registro "+" a cada 112 px. Tudo em currentColor; a cor e a opacidade vêm do CSS (.hex-bg).
export function blueprintSchematicBg(cls = "hex-bg") {
  const id = ++hexSeq;
  const hexId = `hexmesh-${id}`, gridId = `bpgrid-${id}`, crossId = `bpcross-${id}`;
  return s("svg", { class: cls, "aria-hidden": "true", focusable: "false" },
    s("defs", {},
      s("pattern", { id: hexId, width: "56", height: "48.5", patternUnits: "userSpaceOnUse" },
        s("polygon", { points: "28,2 50,14.5 50,34 28,46.5 6,34 6,14.5", fill: "none", stroke: "currentColor", "stroke-width": "0.8" })),
      s("pattern", { id: gridId, width: "14", height: "14", patternUnits: "userSpaceOnUse" },
        s("path", { d: "M 14 0 L 0 0 0 14", fill: "none", stroke: "currentColor", "stroke-width": "0.5", opacity: "0.25" })),
      s("pattern", { id: crossId, width: "112", height: "112", patternUnits: "userSpaceOnUse" },
        s("path", { d: "M 0 -5 L 0 5 M -5 0 L 5 0", fill: "none", stroke: "currentColor", "stroke-width": "0.8" }),
        s("path", { d: "M 112 -5 L 112 5 M 107 0 L 117 0", fill: "none", stroke: "currentColor", "stroke-width": "0.8" }))),
    s("rect", { width: "100%", height: "100%", fill: `url(#${gridId})` }),
    s("rect", { width: "100%", height: "100%", fill: `url(#${hexId})` }),
    s("rect", { width: "100%", height: "100%", fill: `url(#${crossId})` }));
}

export function mount(target, ...children) {
  target.replaceChildren();
  append(target, children);
}

let toastTimer;
export function toast(message, kind = "info") {
  const el = document.getElementById("toast");
  el.className = `toast ${kind === "error" ? "error" : ""}`;
  // Erro é lido na hora por leitor de tela; aviso comum espera a fala atual (revisão de UX A3).
  el.setAttribute("role", kind === "error" ? "alert" : "status");
  el.setAttribute("aria-live", kind === "error" ? "assertive" : "polite");
  el.hidden = false;
  el.textContent = message; // depois de mostrar: região viva anuncia o texto novo
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), kind === "error" ? 12000 : 3500);
}

let lastModalOpener = null;
const FOCUSABLE = 'a[href], button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])';

function modalFocusables(card) {
  return [...card.querySelectorAll(FOCUSABLE)].filter((el) => el.offsetParent !== null || el === document.activeElement);
}

export function openModal(...children) {
  const modal = document.getElementById("modal");
  if (modal.hidden) lastModalOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  mount(document.getElementById("modal-body"), ...children);
  // O diálogo ganha o nome do primeiro título (revisão de UX A3); sem título, fica o rótulo genérico do HTML.
  const card = modal.querySelector(".modal-card");
  const title = document.querySelector("#modal-body h2, #modal-body h3");
  if (title) { title.id ||= "modal-title"; card.setAttribute("aria-labelledby", title.id); card.removeAttribute("aria-label"); }
  else { card.removeAttribute("aria-labelledby"); card.setAttribute("aria-label", "Janela"); }
  modal.hidden = false;
  const focusables = modalFocusables(card);
  const firstBody = focusables.find((el) => !el.classList.contains("modal-close")) || focusables[0] || card;
  firstBody.focus();
}

export function closeModal() {
  const modal = document.getElementById("modal");
  if (modal.hidden) return;
  modal.hidden = true;
  if (lastModalOpener && lastModalOpener.isConnected) lastModalOpener.focus();
  lastModalOpener = null;
}

document.addEventListener("click", (ev) => {
  const modal = document.getElementById("modal");
  if (ev.target === modal || ev.target.closest?.(".modal-close")) closeModal();
});
document.addEventListener("keydown", (ev) => {
  const modal = document.getElementById("modal");
  if (modal.hidden) return;
  if (ev.key === "Escape") { closeModal(); return; }
  if (ev.key === "Tab") {
    const card = modal.querySelector(".modal-card");
    const items = modalFocusables(card);
    if (!items.length) { ev.preventDefault(); card.focus(); return; }
    const first = items[0];
    const last = items[items.length - 1];
    if (ev.shiftKey && (document.activeElement === first || !card.contains(document.activeElement))) {
      ev.preventDefault(); last.focus();
    } else if (!ev.shiftKey && (document.activeElement === last || !card.contains(document.activeElement))) {
      ev.preventDefault(); first.focus();
    }
  }
});

// Rótulo e classe de estado vêm de states.js (E13-S02). Outros selos (modo, planejado, ponta) passam o rótulo.
const MODE_LABEL = { compute: "calculado no PolyCalc", import: "importação de saídas", planned: "planejado" };

export function badge(status, label) {
  const state = stateOf(status);
  if (state && !label) return h("span", { class: `badge ${state}` }, stateLabel(status));
  return h("span", { class: `badge ${state || status}` }, label || MODE_LABEL[status] || status);
}

// Visualizador de log (design system, p. 8): fundo grafite, fonte mono, rolável e focável por teclado.
export function logViewer(lines, { label = "Log de execução" } = {}) {
  const rows = (Array.isArray(lines) ? lines : String(lines || "").split("\n")).filter((l) => l !== "");
  const stamp = /^(\d{1,2}:\d{2}:\d{2})\s+(.*)$/;
  return h("pre", { class: "log-viewer", role: "log", tabindex: "0", "aria-label": label },
    rows.length ? rows.map((line) => {
      const m = stamp.exec(line);
      return h("div", { class: "log-line" }, m ? [h("span", { class: "log-time" }, m[1]), hidePaths(m[2])] : hidePaths(line));
    }) : h("div", { class: "log-line log-time" }, "(sem mensagens)"));
}

// Privacidade nas telas (R5, Nexus): capturas de tela vão para figuras de artigo. Só exibição: o dado gravado não muda.
// - /Users/<nome>, /home/<usuário> e C:\Users\<nome> (mesmo com espaço no nome) somem;
// - um caminho com a pasta do pacote (PIPE-…) aparece dali em diante; outro caminho vira só o nome do arquivo ou "…";
// - usuário@host vira texto neutro.
// - caminho entre aspas (‘ ’, “ ”) ou parênteses também: o "(" abre caminho depois de espaço, aspas, "=", ":" ou ","
//   (Censor, #48 r4) ou, colado a qualquer coisa, antes de uma pasta de cluster (/scratch, /lustre…: Venustas, #50);
//   depois de um átomo e antes de outra coisa, como no SMILES C(/C=C/…), não;
// - no fim do caminho fica só arquivo de extensão conhecida ou o programa (xtb, orca…), nunca um login "nome.sobrenome".
// Não pega unidades (Eh/bohr, 1/N), nem SMILES: "[" não abre caminho, "(" só depois de separador e [C@H] não é
// usuário@host; /users/ dentro de URL (http/https) não é pasta pessoal, mas /gpfs/home/<usuário> é. Regex lineares
// (Custos, #48: \b inicial no usuário@host era quadrático).
const HOME_DIR = /(?<!https?:\/\/[^\s"'<>]{0,200})(?:[A-Za-z]:)?[/\\](?:Users|home)[/\\](?:[^/\\\n"'<>:;,()=‘’“”]{1,64}(?=[/\\])|[^/\\\n"'<>:;,()=‘’“”]{1,64}$|[^/\\\s"'<>:;,()=‘’“”]+)/gi;
const SEG = "[^\\s\"'()<>,;:[\\]/\\\\‘’“”]+";
const ABS_PATH = new RegExp(`((?:^|[\\s"'=:,‘“])\\(?|\\((?=/(?:scratch|prj|work|data|mnt|lustre|gpfs|nfs|export|storage|projects?)/))((?:…(?:[/\\\\]${SEG})+|(?:~|[A-Za-z]:)?(?:[/\\\\]${SEG}){2,})[/\\\\]?)`, "g");
// R6 (Venustas): IP solto (ex.: "connect to host <IP> port 22") também some.
// Censor (#51 r1): "(?!\.?\d)" aceita o ponto final da frase ("conectar a <IP>."); "1.2.3.4.5" continua de fora.
const IPV4 = /(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)/g;
const USER_AT_HOST = /(?<![A-Za-z0-9._\[@-])[A-Za-z0-9._-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*/g;
// Só extensões de arquivo conhecidas: "ana.souza" (login nome.sobrenome) não é arquivo (Venustas, #48 r3).
const FILE_EXT = /\.(out|log|err|inp|xyz|gbw|csv|json|txt|sh|cube|png|zip|molden|hess|engrad|opt|exe|py|dat|toml)$/i;
const PROGRAMS = /^(xtb|stda|xtb4stda|orca|dftb\+|obabel|crest|python3?)(\.exe)?$/i;
function shortPath(p) {
  const parts = p.split(/[/\\]/).filter((x) => x && x !== "…" && x !== "~" && !/^[A-Za-z]:$/.test(x));
  const pkg = parts.findIndex((x) => /^PIPE-/.test(x));
  if (pkg >= 0) return `…/${parts.slice(pkg).join("/")}`;
  const last = parts.at(-1) || "";
  if (PROGRAMS.test(last)) return `…/${last}`;  // linha de comando: o programa fica (Venustas, #48 r3)
  return FILE_EXT.test(last) ? `…/${last}` : "…";
}
export function hidePaths(text) {
  if (text == null) return text;
  return String(text)
    .replace(HOME_DIR, "…")
    .replace(ABS_PATH, (_m, lead, p) => lead + shortPath(p))
    .replace(USER_AT_HOST, "<usuário>@<computador de cálculo>")
    .replace(IPV4, "<endereço IP>");
}
// Objeto para a tela (Parâmetros, Metadados): esconde valor por valor, antes de serializar (o JSON dobra as barras do
// Windows) e sem tocar em SMILES, onde "/" é ligação dupla (Venustas, #48 r1).
export function hideJson(obj, space) {
  return JSON.stringify(obj, (k, v) => (typeof v === "string" && !/smiles/i.test(k) ? hidePaths(v) : v), space);
}

export function fmt(value, digits = 4) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return "—";
    if (Number.isInteger(value)) return String(value);
    const abs = Math.abs(value);
    if (abs !== 0 && (abs < 1e-3 || abs >= 1e6)) return value.toExponential(3);
    return value.toFixed(digits).replace(/\.?0+$/, "");
  }
  return String(value);
}

// O banco guarda as datas em UTC sem fuso ("2026-11-30T14:37:32"); sem o "Z", o navegador as leria como hora local.
export function parseDate(iso) {
  const text = String(iso);
  return new Date(/T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(text) ? `${text}Z` : text);
}

export function fmtDate(iso) {
  if (!iso) return "—";
  const d = parseDate(iso);
  return d.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

export function table(columns, rows, { empty = "Nada para mostrar." } = {}) {
  if (!rows.length) return h("div", { class: "empty" }, empty);
  return h("div", { class: "table-wrap" },
    h("table", {},
      h("thead", {}, h("tr", {}, columns.map((c) => h("th", { title: c.title || "" }, c.label)))),
      h("tbody", {}, rows.map((row) => h("tr", {}, columns.map((c) => {
        const content = c.render ? c.render(row) : fmt(row[c.key]);
        return h("td", { class: c.class || "" }, content);
      }))))));
}

// ---------------------------------------------------------------------------
// Visualizador molecular com átomos clicáveis
// ---------------------------------------------------------------------------

// v1.2 · faixa-régua de instrumento (topo dos visualizadores): ticks por CSS + telemetria à direita.
export function instrumentRuler(...parts) {
  return h("div", { class: "mol-ruler", "aria-hidden": "true" }, h("span", { class: "mol-ruler-tel" }, parts.filter(Boolean).join(" · ")));
}

const MOL_PAD = 28;            // margem de segurança no viewBox: nenhuma plaqueta é cortada na borda
const RING_R = 13;             // anel vazado das pontas [*:1]/[*:2]
const TAG_W = 42, TAG_H = 18;  // plaqueta do rótulo

function pairsOf(d) {
  const n = (String(d || "").match(/-?\d+(?:\.\d+)?/g) || []).map(Number);
  const out = [];
  for (let i = 0; i + 1 < n.length; i += 2) out.push([n[i], n[i + 1]]);
  return out;
}

// Lê o SVG do RDKit sem depender de layout (funciona com o nó ainda fora do documento):
// ligações viram segmentos; números dos átomos e rótulos (class "note" / "atom-N") viram caixas.
function readDepiction(svgHost) {
  const segments = [], boxes = [];
  for (const path of svgHost.querySelectorAll("path")) {
    const pts = pairsOf(path.getAttribute("d"));
    if (!pts.length) continue;
    const cls = (path.getAttribute("class") || "").trim();
    if (/(^|\s)note(\s|$)/.test(cls) || /^atom-\d+$/.test(cls)) {
      const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
      boxes.push({ x0: Math.min(...xs) - 2, y0: Math.min(...ys) - 2, x1: Math.max(...xs) + 2, y1: Math.max(...ys) + 2 });
    } else {
      for (let i = 0; i + 1 < pts.length; i += 1) segments.push([pts[i], pts[i + 1]]);
    }
  }
  return { segments, boxes };
}

const rectsOverlap = (a, b) => a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;
function segHitsRect([[ax, ay], [bx, by]], r) {
  for (let i = 0; i <= 10; i += 1) {
    const x = ax + ((bx - ax) * i) / 10, y = ay + ((by - ay) * i) / 10;
    if (x >= r.x0 && x <= r.x1 && y >= r.y0 && y <= r.y1) return true;
  }
  return false;
}

// Escolhe, entre 8 direções × 2 distâncias, a posição da plaqueta com menos colisões
// (átomos, ligações, números, outra plaqueta, borda) e a mais "para fora" da molécula.
function placeTag(atom, atoms, geometry, placed, bounds, centroid, TAG_W, TAG_H) {
  const outward = Math.atan2(atom.y - centroid.y, atom.x - centroid.x);
  const ownBonds = geometry.segments.filter(([p, q]) =>
    Math.hypot(p[0] - atom.x, p[1] - atom.y) < 1.5 || Math.hypot(q[0] - atom.x, q[1] - atom.y) < 1.5);
  const ownAngles = ownBonds.map(([p, q]) => {
    const far = Math.hypot(p[0] - atom.x, p[1] - atom.y) < 1.5 ? q : p;
    return Math.atan2(far[1] - atom.y, far[0] - atom.x);
  });
  let best = null;
  for (let k = 0; k < 8; k += 1) {
    const theta = (k * Math.PI) / 4;
    const ux = Math.cos(theta), uy = Math.sin(theta);
    const support = (Math.abs(ux) * TAG_W) / 2 + (Math.abs(uy) * TAG_H) / 2;
    for (const gap of [8, 22]) {
      const dist = RING_R + gap + support;
      const cx = atom.x + ux * dist, cy = atom.y + uy * dist;
      const rect = { x0: cx - TAG_W / 2, y0: cy - TAG_H / 2, x1: cx + TAG_W / 2, y1: cy + TAG_H / 2 };
      let score = (gap === 8 ? 0 : 4) + 6 * (1 - Math.cos(theta - outward));
      score += geometry.boxes.filter((b) => rectsOverlap(rect, b)).length * 60;
      score += geometry.segments.filter((sg) => segHitsRect(sg, rect)).length * 40;
      score += atoms.filter((o) => o.idx !== atom.idx
        && o.x > rect.x0 - 8 && o.x < rect.x1 + 8 && o.y > rect.y0 - 8 && o.y < rect.y1 + 8).length * 80;
      score += placed.filter((r) => rectsOverlap(rect, { x0: r.x0 - 4, y0: r.y0 - 4, x1: r.x1 + 4, y1: r.y1 + 4 })).length * 100;
      if (rect.x0 < bounds.x0 || rect.y0 < bounds.y0 || rect.x1 > bounds.x1 || rect.y1 > bounds.y1) score += 200;
      // a linha guia não deve correr junto de uma ligação do próprio átomo
      for (const ang of ownAngles) {
        const diff = Math.abs(Math.atan2(Math.sin(theta - ang), Math.cos(theta - ang)));
        if (diff < 0.45) score += 30;
      }
      if (!best || score < best.score) best = { score, rect, theta, cx, cy };
    }
  }
  return best;
}

export function moleculeViewer(depiction, { selectable = [], selection = {}, onPick = null, interactive = false, maxHeight = null } = {}) {
  const svgHost = h("div", { class: "svg-host", html: depiction.svg });
  const W = depiction.width, H = depiction.height;
  // Desenho reduzido na tela (maxHeight em px, como no passo 1): plaqueta e texto crescem na mesma proporção, para o
  // rótulo [*:n] continuar com ~11 px na tela.
  const k = maxHeight ? Math.max(1, (H + 2 * MOL_PAD) / maxHeight) : 1;
  const tagW = TAG_W * k, tagH = TAG_H * k;
  const expanded = `${-MOL_PAD} ${-MOL_PAD} ${W + 2 * MOL_PAD} ${H + 2 * MOL_PAD}`;
  const rdkitSvg = svgHost.querySelector("svg");
  if (rdkitSvg) {
    // Mesmo viewBox do overlay e escala 1:1: o desenho não encolhe, só ganha margem para as plaquetas.
    rdkitSvg.setAttribute("viewBox", expanded);
    rdkitSvg.setAttribute("width", `${W + 2 * MOL_PAD}px`);
    rdkitSvg.setAttribute("height", `${H + 2 * MOL_PAD}px`);
  }
  const overlay = s("svg", { class: "overlay", viewBox: expanded, preserveAspectRatio: "xMidYMid meet" });
  const selectableSet = new Set(selectable);
  const geometry = readDepiction(svgHost);
  const atoms = depiction.atoms || [];
  const real = atoms.filter((a) => !a.map_number);
  const centroid = real.length
    ? { x: real.reduce((t, a) => t + a.x, 0) / real.length, y: real.reduce((t, a) => t + a.y, 0) / real.length }
    : { x: W / 2, y: H / 2 };
  const bounds = { x0: -MOL_PAD + 2, y0: -MOL_PAD + 2, x1: W + MOL_PAD - 2, y1: H + MOL_PAD - 2 };
  const placed = [];
  const tags = [];
  for (const atom of atoms) {
    if (atom.map_number) continue;
    let cls = "";
    if (selection.tail === atom.idx) cls = "tail";
    else if (selection.head === atom.idx) cls = "head";
    else if (interactive) cls = selectableSet.has(atom.idx) ? "selectable" : "disabled";
    if (!interactive && !cls) continue;
    const title = `${atom.symbol}${atom.idx}${atom.total_hs ? ` · ${atom.total_hs} H` : " · sem H"}`;
    const marked = cls === "tail" || cls === "head";
    const circle = s("circle", { cx: atom.x, cy: atom.y, r: marked ? RING_R : 11, class: cls },
      s("title", {}, interactive && !selectableSet.has(atom.idx) ? `${title} — não pode receber conexão` : title));
    if (interactive && onPick) {
      circle.addEventListener("click", () => { if (selectableSet.has(atom.idx)) onPick(atom.idx); });
      if (selectableSet.has(atom.idx)) {
        // R7 (acessibilidade): a escolha das pontas também pelo teclado (Tab até o átomo, Enter ou espaço).
        circle.setAttribute("tabindex", "0");
        circle.setAttribute("role", "button");
        circle.setAttribute("data-focus", `atom:${atom.idx}`);
        circle.setAttribute("aria-label", `Átomo ${title}${marked ? `, marcado como ${cls === "tail" ? "cauda" : "cabeça"}` : ""}`);
        circle.addEventListener("keydown", (e) => {
          if (e.key !== "Enter" && e.key !== " ") return;
          e.preventDefault();
          onPick(atom.idx);
        });
      }
    }
    overlay.append(circle);
    if (marked) {
      const spot = placeTag(atom, atoms, geometry, placed, bounds, centroid, tagW, tagH);
      placed.push(spot.rect);
      const label = cls === "tail" ? "[*:1]" : "[*:2]";
      tags.push(s("g", { class: `tag ${cls}` },
        s("line", { x1: atom.x + Math.cos(spot.theta) * RING_R, y1: atom.y + Math.sin(spot.theta) * RING_R, x2: spot.cx, y2: spot.cy }),
        s("rect", { x: spot.rect.x0, y: spot.rect.y0, width: tagW, height: tagH, rx: 4 * k }),
        s("text", { x: spot.cx, y: spot.cy, "text-anchor": "middle", "dominant-baseline": "central", class: cls,
          style: k > 1 ? `font-size:${(11 * k).toFixed(1)}px` : null }, label)));
    }
  }
  overlay.append(...tags);  // plaquetas por último: nunca ficam sob um anel
  const stage = h("div", { class: "mol-stage" }, svgHost, overlay);
  return h("div", { class: "mol-viewer" }, instrumentRuler("2D · RDKit", `${real.length} átomos`), stage);
}

export function legend({ indices = true } = {}) {
  return h("div", { class: "legend" },
    h("span", {}, h("i", { style: { background: "var(--tail)" } }), "Cauda [*:1] — liga-se à unidade anterior"),
    h("span", {}, h("i", { style: { background: "var(--head)" } }), "Cabeça [*:2] — liga-se à próxima unidade"),
    indices ? h("span", {}, "Os números no desenho são os índices dos átomos no SMILES.") : null);
}

// Sprint leigo R1, item 7: para que serve o PolyCalc, numa frase (tela de entrada e passo 1 do Novo cálculo).
export const PURPOSE = "Cole o SMILES de uma unidade do seu polímero e descubra o espectro de absorção e os orbitais HOMO e LUMO.";

// ---------------------------------------------------------------------------
// Gráfico de espectro (curva alargada + barras dos estados)
// ---------------------------------------------------------------------------

// Passo "redondo" (1, 2, 2,5, 5 × 10^k) que dá pelo menos `min` marcas num intervalo de largura `span`.
export function spectrumTickStep(span, min = 4) {
  if (!(span > 0)) return 1;
  let step = 10 ** Math.ceil(Math.log10(span));
  for (let guard = 0; guard < 40 && span / step < min; guard += 1) {
    const mag = 10 ** Math.floor(Math.log10(step) + 1e-9), lead = Number((step / mag).toPrecision(3));
    step = lead === 1 ? mag / 2 : lead === 5 ? mag * 2.5 : lead === 2.5 ? mag * 2 : mag;
  }
  return Number(step.toPrecision(6));
}

// R7 (L5): "f / intensidade" não dizia o que é f. As barras são a força do oscilador de cada estado e a curva é a soma
// das gaussianas com essa altura (parsers/spectra.py: broadened_spectrum), na mesma escala.
export const SPECTRUM_Y_LABEL = "força do oscilador (f)";

export function spectrumChart(spectrum, { width = 760, height = 260 } = {}) {
  const pad = { l: 56, r: 12, t: 12, b: 34 };
  const xs = spectrum.wavelength_nm;
  const ys = spectrum.intensity;
  const sticks = spectrum.sticks || [];
  const xMin = xs[0], xMax = xs[xs.length - 1];
  const yMax = Math.max(1e-9, ...ys, ...sticks.map((st) => st.oscillator_strength));
  const X = (x) => pad.l + ((x - xMin) / (xMax - xMin)) * (width - pad.l - pad.r);
  const Y = (y) => height - pad.b - (y / yMax) * (height - pad.t - pad.b);
  const path = xs.map((x, i) => `${i ? "L" : "M"}${X(x).toFixed(1)},${Y(ys[i]).toFixed(1)}`).join("");
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "Espectro calculado" });
  svg.append(s("line", { class: "axis", x1: pad.l, y1: height - pad.b, x2: width - pad.r, y2: height - pad.b }));
  svg.append(s("line", { class: "axis", x1: pad.l, y1: pad.t, x2: pad.l, y2: height - pad.b }));
  // Sprint leigo R4, item 4: pelo menos 4 marcas numeradas no eixo x (antes, 100 em 100 nm: numa janela estreita só
  // aparecia "200"), micro-ticks na metade do passo e o eixo y numerado em f.
  const step = spectrumTickStep(xMax - xMin);
  for (let x = Math.ceil(xMin / step) * step; x <= xMax; x += step) {
    svg.append(s("line", { class: "axis", x1: X(x), y1: height - pad.b, x2: X(x), y2: height - pad.b + 4 }));
    svg.append(s("text", { x: X(x), y: height - pad.b + 16, "text-anchor": "middle" }, x));
  }
  for (let x = Math.ceil(xMin / (step / 2)) * (step / 2); x <= xMax; x += step / 2) {
    if (x % step !== 0) svg.append(s("line", { class: "tick-minor", x1: X(x), y1: height - pad.b, x2: X(x), y2: height - pad.b + 3 }));
  }
  const yStep = spectrumTickStep(yMax, 3);
  for (let i = 0; i * yStep <= yMax * (1 + 1e-9); i += 1) {
    const y = Number((i * yStep).toPrecision(6));
    svg.append(s("line", { class: "axis", x1: pad.l - 4, y1: Y(y), x2: pad.l, y2: Y(y) }));
    svg.append(s("text", { x: pad.l - 6, y: Y(y) + 4, "text-anchor": "end" }, String(y).replace(".", ",")));
  }
  svg.append(s("text", { x: (width + pad.l) / 2, y: height - 4, "text-anchor": "middle" }, "comprimento de onda (nm)"));
  svg.append(s("text", { x: 12, y: (height - pad.b) / 2, transform: `rotate(-90 12 ${(height - pad.b) / 2})`, "text-anchor": "middle" }, SPECTRUM_Y_LABEL));
  for (const st of sticks) {
    svg.append(s("line", { class: "stick", x1: X(st.wavelength_nm), y1: Y(0), x2: X(st.wavelength_nm), y2: Y(st.oscillator_strength) },
      s("title", {}, `estado ${st.state}: ${st.wavelength_nm.toFixed(1)} nm, f = ${st.oscillator_strength}`)));
  }
  svg.append(s("path", { class: "curve", d: path }));
  return svg;
}

// Sprint leigo R1, item 5: baixar a figura como PNG. O SVG da tela usa classes e variáveis de CSS; a cópia leva os
// estilos calculados em cada elemento, para a imagem sair igual fora da página (fundo do cartão ou da página, 2× a resolução).
const SVG_STYLE = ["fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-opacity", "fill-opacity", "opacity",
  "font-family", "font-size", "font-weight", "text-anchor", "dominant-baseline", "visibility", "display"];
// Primeira cor de fundo não transparente acima do gráfico (o cartão, a página); branco se não houver nenhuma.
export function backgroundBehind(el) {
  for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
    const bg = getComputedStyle(node).backgroundColor;
    if (bg && bg !== "transparent" && !/^rgba\(.*,\s*0\)$/.test(bg)) return bg;
  }
  return "white";
}
export async function downloadSvgAsPng(svg, filename, { scale = 2 } = {}) {
  const box = svg.viewBox?.baseVal;
  const width = box?.width || svg.clientWidth || 760, height = box?.height || svg.clientHeight || 260;
  const copy = svg.cloneNode(true);
  const from = [svg, ...svg.querySelectorAll("*")], to = [copy, ...copy.querySelectorAll("*")];
  // Sprint leigo R4, item 4 (preferência da Venustas, #43): a figura sai sempre clara. Os estilos são lidos com o tema
  // claro só durante a cópia (síncrono, sem pintura no meio) e o tema da tela volta em seguida.
  const root = document.documentElement, theme = root?.dataset?.theme;
  if (theme) delete root.dataset.theme;
  let background;
  try {
    from.forEach((el, i) => {
      const cs = getComputedStyle(el);
      to[i].setAttribute("style", SVG_STYLE.map((k) => `${k}:${cs.getPropertyValue(k)}`).join(";"));
    });
    background = backgroundBehind(svg);
  } finally { if (theme) root.dataset.theme = theme; }
  copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  copy.setAttribute("width", width);
  copy.setAttribute("height", height);
  // data: e não blob: — a política de segurança da página (img-src 'self' data:) bloqueia imagem vinda de blob:.
  const url = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(copy));
  const img = new Image();
  await new Promise((ok, fail) => { img.onload = ok; img.onerror = fail; img.src = url; });
  const canvas = document.createElement("canvas");
  canvas.width = width * scale; canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = background;  // fundo claro do cartão (lido com o tema claro, como os rótulos)
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((ok) => canvas.toBlob(ok, "image/png"));
  downloadBlob(blob, filename);
}
// Célula de CSV: texto que a planilha abriria como fórmula (começa com = + - @, tabulação ou retorno) ganha o prefixo ';
// números, mesmo em texto ("-1,5", "2e-3"), ficam como estão.
export function spreadsheetSafe(c) {
  const t = String(c);
  return /^[=+\-@\t\r]/.test(t) && !/^[+-]?(\d+([.,]\d*)?|[.,]\d+)([eE][+-]?\d+)?$/.test(t) ? `'${t}` : t;
}
export function downloadBlob(blob, filename) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function parseNList(text) {
  const out = new Set();
  for (const part of String(text).split(/[,;\s]+/)) {
    if (!part) continue;
    const range = part.match(/^(\d+)-(\d+)$/);
    if (range) {
      for (let i = Number(range[1]); i <= Number(range[2]); i++) out.add(i);
    } else if (/^\d+$/.test(part)) out.add(Number(part));
  }
  return [...out].filter((n) => n >= 1 && n <= 50).sort((a, b) => a - b);
}

export function debounce(fn, ms = 350) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

// Dica "?" (revisão de UX 2026-11-18): o conceito difícil fica a um clique, sem poluir a tela.
// Abre um balão flutuante junto ao botão; Esc ou clique fora fecha. Mesmo visual do "?" dos parâmetros.
let tipSeq = 0;
export function helpTip(text, label = "Ajuda") {
  const id = `tip-${++tipSeq}`;
  const bubble = h("div", { class: "help-bubble floating", id, role: "note", hidden: true }, h("p", {}, text));
  const btn = h("button", { type: "button", class: "help-btn", "aria-expanded": "false", "aria-controls": id,
    "aria-label": `Ajuda: ${label}`, title: "Ajuda" }, "?");
  const wrap = h("span", { class: "help-tip" }, btn, bubble);
  const close = () => { bubble.hidden = true; btn.classList.remove("on"); btn.setAttribute("aria-expanded", "false"); };
  btn.addEventListener("click", (e) => {
    e.preventDefault(); e.stopPropagation();
    const open = bubble.hidden;
    bubble.hidden = !open; btn.classList.toggle("on", open); btn.setAttribute("aria-expanded", String(open));
    if (open) {
      const off = (ev) => { if (!wrap.contains(ev.target) || ev.key === "Escape") { close(); document.removeEventListener("click", off); document.removeEventListener("keydown", off); } };
      setTimeout(() => { document.addEventListener("click", off); document.addEventListener("keydown", off); });
    }
  });
  return wrap;
}
