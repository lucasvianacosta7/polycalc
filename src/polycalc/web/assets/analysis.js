// Análises e gráficos de um projeto (E14) e benchmark de tempos (E09-S01).
// Toda estatística vem do servidor (services/analysis.py); aqui só se desenha e se mostra a tabela equivalente.

import { api } from "./api.js";
import { lastSendState } from "./states.js";
import { TIME_TICKS, fmtDuration, fmtNumber, legend, levelDiagram, seriesClass, xyChart } from "./charts.js";
import { downloadBlob, downloadSvgAsPng, h, helpTip, hidePaths, mount, presentationMode, spectrumChart, spreadsheetSafe, table, toast }
  from "./ui.js";

const SUBVIEWS = [
  ["levels", "Níveis de energia"], ["spectra", "Espectros"], ["parity", "Método × método"],
  ["experimental", "Cálculo × experimento"], ["convergence", "Convergência com N"], ["cost", "Custo × precisão"],
  ["transitions", "Transições"], ["external", "Outras grandezas"],
];
// E23: categorias de par orbital nas barras de contribuição (o resto vai em "outros")
const PAIRS = ["HOMO→LUMO", "HOMO−1→LUMO", "HOMO→LUMO+1", "HOMO−1→LUMO+1"];
const EXP_DEFAULT = { homo: "HOMO_eV", lumo: "LUMO_eV", gap: "Eg_eV", e_opt: "Eg_eV" };
const EXP_LABEL = { HOMO_eV: "HOMO experimental", LUMO_eV: "LUMO experimental", Eg_eV: "Eg experimental",
  Eg_electro_eV: "Eg eletroquímico", lambda_max_nm: "λmax", lambda_onset_nm: "λonset", lambda_max2_nm: "λmax 2" };
// UX v2 (1B): nome curto de cada etapa do pipeline, para a faixa de cobertura.
const STAGE_NAME = { ff: "geometria", xtb: "xTB", stda: "sTDA", dftb: "DFTB", dft: "DFT", tddft: "TD-DFT", md: "MD", scan: "varredura" };
// IRIS (1B): "ready" é pacote pronto para baixar (modo pacote): ninguém executa, não é "rodando".
const READY_TEXT = "pacote pronto; execute e importe os resultados";
const MISSING_WHY = { running: "rodando", ready: READY_TEXT, failed: "o pipeline falhou", no_n: "sem cálculo neste N",
  no_levels: "sem HOMO/LUMO", no_spectrum: "sem sTDA nem TD-DFT" };
const andList = (xs) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} e ${xs[xs.length - 1]}`);
// "D18 e PM6 (rodando); PTQ10 (sem cálculo neste N)": agrupa por motivo, na ordem em que os motivos aparecem.
const whyText = (missing) => {
  const groups = new Map();
  for (const m of missing) groups.set(m.reason, [...(groups.get(m.reason) || []), m.polymer]);
  return [...groups].map(([why, names]) => (why ? `${andList(names)} (${MISSING_WHY[why] || why})` : andList(names))).join("; ");
};
const F_MIN = 0.01;  // mesmo limiar de SpectrumSettings.oscillator_threshold: curva só com algum estado de f ≥ 0,01 no eixo
const query = (params) => new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== "")).toString();

function picker(label, options, value, onChange) {
  const id = `an-${label.replace(/\W+/g, "-").toLowerCase()}`;
  return h("div", {}, h("label", { for: id }, label),
    h("select", { id, onchange: (e) => onChange(e.target.value) },
      options.map(([v, text]) => h("option", { value: v, selected: String(v) === String(value) }, text))));
}

function statCards(stats, unit = "eV") {
  if (!stats) return null;
  const card = (k, v, u) => h("div", { class: "stat" }, h("div", { class: "k" }, k), h("span", { class: "v" }, v), u ? h("span", { class: "u" }, u) : null);
  return h("div", { class: "stat-row" },
    card("r de Pearson", stats.r === null ? "—" : fmtNumber(stats.r, 3)), card("MAE", fmtNumber(stats.mae, 3), unit),
    card("Viés médio", fmtNumber(stats.bias, 3), unit), card("RMSE", fmtNumber(stats.rmse, 3), unit), card("Pontos", stats.n));
}

// Pedido 1616 (adendo 2): o par fica marcado quando qualquer um dos dois lados tem bandeira (concluído com aviso,
// fórmula que não confere). Com par marcado, o resumo sai em duas versões: com todos e sem os marcados.
export function parityStats(data) {
  const block = (stats, reason) => (stats ? statCards(stats) : h("div", { class: "callout warn" }, reason));
  if (!data.n_flagged) return [block(data.stats, data.reason)];
  const n = data.n_flagged;
  return [
    h("p", { class: "origin-note" }, `${n} ${n === 1 ? "par marcado" : "pares marcados"}: em um dos dois protocolos o cálculo terminou com aviso ou a fórmula da saída não confere com a esperada. ${n === 1 ? "Ele continua" : "Eles continuam"} no gráfico (anel vazio) e na tabela; o resumo sai com e sem ${n === 1 ? "ele" : "eles"}.`),
    h("h3", {}, "Todos os pares"), block(data.stats, data.reason),
    h("h3", {}, "Sem os pares marcados"), block(data.stats_unflagged, data.reason_unflagged),
  ];
}

// Pontos da paridade. Com par marcado, ele vira uma série à parte, de anel vazio: a forma (e não só a cor) o distingue.
export function paritySeries(data, label) {
  const point = (p) => ({ x: p.x, y: p.y, text: data.points.length <= 12 ? p.polymer : null,
    title: `${p.polymer}: ${fmtNumber(p.x, 3)} × ${fmtNumber(p.y, 3)} eV${p.flagged ? ` · par marcado (${p.flags.join("; ")})` : ""}` });
  if (!data.n_flagged) return [{ label, cls: seriesClass(0), points: data.points.map(point) }];
  return [{ label: `${label} (sem marca)`, cls: seriesClass(0), points: data.points.filter((p) => !p.flagged).map(point) },
    { label: `${label} (par marcado)`, cls: seriesClass(0), hollow: true, points: data.points.filter((p) => p.flagged).map(point) }];
}

function dataTable(columns, rows, summary = "Tabela dos dados do gráfico") {
  return h("details", { class: "data-table" }, h("summary", {}, `${summary} (${rows.length} linha${rows.length === 1 ? "" : "s"})`),
    table(columns, rows, { empty: "Sem dados." }));
}

const eV = (v) => (v === null || v === undefined ? "—" : fmtNumber(v, 3));

// ---------------------------------------------------------------------------
// Aba "Análises" do projeto
// ---------------------------------------------------------------------------

// Toggle de nível de cálculo por gráfico (maquete 03 aprovada, 07/12/2026): cada gráfico tem o seu seletor; os botões
// vêm dos métodos presentes nos dados, com quantos polímeros têm cada um, e "Sobrepor níveis" desenha todos juntos.
export const METHOD_ORDER = ["xtb", "stda", "dftb", "dft", "tddft"];
export const METHOD_NAME = { xtb: "xTB", stda: "sTDA-xTB", dftb: "DFTB+", dft: "DFT", tddft: "TD-DFT" };
export function methodsPresent(labels, moduleOf, haveOf, total) {
  const ids = [...new Set(labels.map(moduleOf))];
  ids.sort((a, b) => (METHOD_ORDER.indexOf(a) + 1 || 99) - (METHOD_ORDER.indexOf(b) + 1 || 99));
  return ids.map((id) => ({ id, name: METHOD_NAME[id] || id || "outro", have: haveOf(id), total }));
}
export function levelToggle(chart, methods, current, onPick) {
  if (!methods.length) return null;
  const btn = (id, label, extra, aria) => h("button", { type: "button", class: current === id ? "on" : "", "aria-pressed": String(current === id),
    "aria-label": aria, onclick: () => { if (current !== id) onPick(id); } }, label, extra);
  return h("div", { class: "level-toggle" }, h("span", { "aria-hidden": "true" }, "Nível de cálculo"),
    h("div", { class: "seg small", role: "group", "aria-label": `Nível de cálculo do gráfico ${chart}` },
      methods.map((m) => btn(m.id, m.name, h("span", { class: "cnt", "aria-hidden": "true" }, `${m.have}/${m.total}`),
        `${m.name}: ${m.have} de ${m.total} polímeros`)),
      methods.length > 1 ? btn("", "Sobrepor níveis", null, "Sobrepor níveis: todos os métodos juntos") : null));
}

// ---------------------------------------------------------------------------
// Sprint leigo R1, item 5: a resposta primeiro (λmax, HOMO, LUMO e gap, com unidade e o que cada um quer dizer)
// ---------------------------------------------------------------------------

const LEVEL_PREFERENCE = ["dft", "tddft", "xtb"];      // orbitais de DFT quando há; senão −IP/−EA do xTB
const SPECTRUM_PREFERENCE = ["tddft", "stda"];
const rank = (order, module) => { const i = order.indexOf(module); return i < 0 ? 99 : i; };
export function pickLevels(series) {
  return [...series].sort((a, b) => rank(LEVEL_PREFERENCE, a.module) - rank(LEVEL_PREFERENCE, b.module))[0] || null;
}
export function pickSpectrum(series) {
  return [...series].filter((x) => (x.sticks || []).length)
    .sort((a, b) => rank(SPECTRUM_PREFERENCE, a.module) - rank(SPECTRUM_PREFERENCE, b.module))[0] || null;
}
export function strongestState(sticks) {
  return (sticks || []).reduce((best, x) => ((x.oscillator_strength || 0) > (best?.oscillator_strength || 0) ? x : best), null);
}
const units = (n) => `${n} unidade${n > 1 ? "s" : ""}`;

export const ANSWER = { show: true };  // o teste da aba desliga para ler só os gráficos de baixo

// Sprint leigo R4, item 1: gap óptico = energia da 1ª excitação permitida (f ≥ limiar), não a do pico: o pico pode ser
// uma transição mais alta (Venustas, #45 r1). E = hc/λ quando só há λ. hc em eV·nm: o mesmo valor de
// polycalc/constants.py (SI de 2019, exato); o teste test_constantes_unicas confere que os dois são iguais.
export const HC_EV_NM = 1239.8419843320025;
// R7 (L6): mesma leitura da nota do gráfico de níveis (−EA acima de zero no xTB).
export const POSITIVE_LUMO_NOTE = "−EA (LUMO) acima de zero = EA negativa: neste nível de cálculo o elétron a mais não fica preso à molécula (ânion não ligado).";
const energyOf = (st) => (Number.isFinite(st?.energy_eV) ? st.energy_eV : st?.wavelength_nm > 0 ? HC_EV_NM / st.wavelength_nm : null);
export function firstAllowed(spec) {
  const limit = Number.isFinite(spec?.threshold) ? spec.threshold : 0.01;
  return (spec?.sticks || []).filter((st) => (st.oscillator_strength || 0) >= limit && energyOf(st) !== null)
    .reduce((best, st) => (!best || energyOf(st) < energyOf(best) ? st : best), null);
}
export function opticalGap(spec) {
  return energyOf(firstAllowed(spec));
}
// Nome de arquivo: troca só o que não é letra, número, "_", "." ou "-" (acentos ficam: "Polímero 1" → "Polímero_1").
// R5 (G2): porcentagem de cada par = peso × 100, sem reescalar os pares listados para somar 100%. A saída lista só
// parte do vetor (sTDA: até 3 pares, amplitude²; ORCA: pesos acima de um limiar); o que falta é o "resto" (fundo da
// barra). Arredondamento pelos maiores restos: pares + resto somam 100, nunca 101. Se a soma passar de 1 (arredondamento
// da saída, ou RPA / TD-DFT sem TDA, onde ΣX² pode passar de 1), os pares são normalizados e não há resto. Estado sem
// pares listados: nada a mostrar, nem resto.
export function transitionShares(contributions) {
  const list = contributions || [];
  const listed = list.reduce((a, c) => a + (c.weight || 0), 0);
  const total = Math.max(1, listed);
  const raw = list.map((c) => (100 * (c.weight || 0)) / total);
  const shares = raw.map(Math.floor);
  const target = list.length ? Math.round(raw.reduce((a, b) => a + b, 0)) : 0;
  const order = raw.map((v, i) => [v - shares[i], i]).sort((a, b) => b[0] - a[0]);
  const missing = target - shares.reduce((a, b) => a + b, 0);
  for (let k = 0; k < missing && k < order.length; k += 1) shares[order[k][1]] += 1;
  return { total, rest: list.length ? Math.max(0, 100 - target) : 0, shares };
}
// Cor do par na barra: a mesma para α e β (cálculo irrestrito: "HOMO β→LUMO β" é o par HOMO→LUMO do spin β).
export function pairCategory(c) {
  const bare = (label) => String(label).replace(/ [αβ]$/, "");
  const k = PAIRS.indexOf(`${bare(c.from)}→${bare(c.to)}`);
  return k < 0 ? 4 : k;
}
// Venustas (#84 r1): saída irrestrita tem um HOMO por spin; a nota mostra os dois (só o α contradiria "cada spin").
export function homoText(data) {
  return "homo_index_beta" in data
    ? `HOMO α = orbital ${data.homo_index}, HOMO β = orbital ${data.homo_index_beta ?? "—"}.`
    : `HOMO = orbital ${data.homo_index}.`;
}
// R6 (E-4): o resumo diz que molécula foi calculada: fórmula e tamanho, cadeias laterais, pontas, fase e métodos.
// Só o que o estudo registrou (oligômero e parâmetros da execução); o que falta não aparece.
// Venustas (#55 r1): "se houver" (um polímero sem cadeia lateral também é "truncated").
const VARIANT_TEXT = { truncated: "cadeias laterais alquílicas, se houver, trocadas por CH3",
  truncated_h: "cadeias laterais alquílicas, se houver, trocadas por H", full: "cadeias laterais completas" };
const ENDS_TEXT = { hydrogen: "pontas da cadeia com H" };
const SOLVATION_NAME = { cpcmx: "CPCM-X" };  // Venustas (#55 r2): o nome do modelo tem hífen
// Fase de uma execução pelos parâmetros dela; null quando a etapa não registra solvatação (não se afirma o que não se sabe).
function phaseOf(prm) {
  if (!prm || !("solvation" in prm)) return null;
  const solv = String(prm.solvation || "none");
  return solv === "none" ? "em gás (sem solvente)"
    : `com solvente implícito ${SOLVATION_NAME[solv] || solv.toUpperCase()}${prm.solvent ? ` (${hidePaths(String(prm.solvent))})` : ""}`;
}
// Venustas (#55 r1): a fase vem das duas execuções (níveis e espectro); diferentes ou só uma conhecida, diz de qual é.
// Pedido 0820 A3: comparação que junta função de onda de simetria quebrada com outro tipo avisa (texto do servidor).
export function wavefunctionNote(data) {
  return data && data.wavefunction_note ? h("div", { class: "callout warn small", role: "note" }, data.wavefunction_note) : null;
}
// Pedido 1205: HOMO/LUMO experimentais de escalas de referência diferentes, sem escala ou convertidos (texto do servidor).
export function scaleNote(data) {
  return data && data.scale_note ? h("div", { class: "callout warn small", role: "note" }, data.scale_note) : null;
}

// Relatório da importação do CSV experimental: amarelo quando há nome sem unidade ou referência recusada (pedido 1205).
export function importReport(out) {
  const refused = out.scale_refused || [];
  return h("div", { class: `callout ${out.unmatched.length || refused.length ? "warn" : ""}` },
    `${out.n_values} valores importados de ${out.n_polymers} polímeros (${out.keys.join(", ")}).`,
    out.unmatched.length ? h("div", {}, "Nomes sem unidade correspondente no projeto: ", h("strong", {}, out.unmatched.join(", ")), ". Use o mapa de nomes e importe de novo.") : null,
    refused.length ? h("div", {}, "Referência contra o vácuo ignorada (precisa ser um número negativo em eV, como -1,5) em: ", h("strong", {}, refused.join(", ")), ". Esses valores não serão convertidos; corrija a coluna ref_vs_vacuo_eV e importe de novo.") : null);
}

export function calculatedLine({ n, formula = null, variant = null, ends = null, prm = null, specPrm = null, methods = [] }) {
  const parts = [formula ? `${formula} (${units(n)})` : units(n), VARIANT_TEXT[variant], ENDS_TEXT[ends]];
  const lv = phaseOf(prm), sp = phaseOf(specPrm);
  if (lv && sp && lv === sp) parts.push(lv);
  else parts.push(lv ? `níveis ${lv}` : null, sp ? `espectro ${sp}` : null);
  const used = [...new Set(methods.filter(Boolean))];
  if (used.length) parts.push(used.join(" + "));
  return `O que foi calculado: ${parts.filter(Boolean).join(" · ")}.`;
}
export const safeFileName = (name) => String(name).replace(/[^\p{L}\p{N}_.-]+/gu, "_");

export function answerCard({ base, ov, variant, onConvergence = null }) {
  const polymers = ov.polymers || [];
  if (!polymers.length || !(ov.n_units || []).length) return null;
  const host = h("section", { class: "card answer", "aria-label": "Resultados em resumo" });
  const a = { polymer: polymers[0], n: ov.default_n ?? ov.n_units[0] };
  const cache = new Map();  // "polímero|N" → leitura dos níveis e do espectro (trocar de N não relê o que já veio)
  const read = (polymer, n) => {
    const key = `${polymer}|${n}`;
    if (!cache.has(key)) {
      const q = (extra) => query({ n_units: n, variant, ...extra });
      cache.set(key, Promise.all([
        api.get(`${base}/analysis/levels?${q({ polymers: polymer })}`).catch(() => null),
        api.get(`${base}/analysis/spectra?${q({ polymer })}`).catch(() => null)]).then(([lv, sp]) => {
        const levels = pickLevels(lv?.polymers?.find((p) => p.polymer === polymer)?.series || []);
        const spec = pickSpectrum(sp?.series || []);
        return { levels, spec, peak: spec ? strongestState(spec.sticks) : null };  // gap óptico: opticalGap(spec)
      }));
    }
    return cache.get(key);
  };
  // E-4: oligômero (fórmula, variante, pontas) e parâmetros da execução dos níveis (fase), lidos uma vez por tamanho.
  let oligomers = null;
  const infoCache = new Map();
  const runOf = (uid) => (uid ? api.get(`/api/runs/${encodeURIComponent(uid)}`).catch(() => null) : null);
  const calcInfo = (polymer, n, levels, spec) => {
    const key = `${polymer}|${n}|${levels?.run_uid || ""}|${spec?.run_uid || ""}`;
    if (!infoCache.has(key)) {
      oligomers ??= api.get(`${base}/oligomers`).catch(() => []);
      infoCache.set(key, Promise.all([oligomers, runOf(levels?.run_uid), runOf(spec?.run_uid)]).then(([list, run, specRun]) => {
        const o = (list || []).find((x) => x.polymer === polymer && x.n_units === n && (!variant || x.variant === variant));
        return { formula: o?.formula || null, variant: o?.variant || variant || null, ends: o?.end_group_treatment || null,
          prm: run?.parameters || null, specPrm: specRun?.parameters || null };
      }));
    }
    return infoCache.get(key);
  };
  async function draw() {
    const sizes = ov.n_units.slice(0, 6);
    const [cur, ...bySize] = await Promise.all([read(a.polymer, a.n), ...sizes.map((n) => read(a.polymer, n))]);
    const { levels, spec, peak } = cur;
    const chart = spec ? spectrumChart(spec) : null;
    // Casas fixas no cartão (R2, T11): "-8,00 eV" ao lado de "-5,43 eV", não "-8 eV".
    const info = await calcInfo(a.polymer, a.n, levels, spec);
    const value = (v, digits) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(digits).replace(".", ","));
    const line = (name, v, unit, meaning) => h("div", { class: "answer-item" },
      h("span", { class: "k" }, name), h("span", { class: "v" }, value(v, unit === "nm" ? 0 : 2), v === null || v === undefined ? null : h("span", { class: "u" }, ` ${unit}`)),
      h("span", { class: "small muted" }, meaning));
    const xtbLevels = levels?.module === "xtb";
    const gapName = !levels || xtbLevels ? "Gap fundamental (IP − EA)" : "Gap HOMO–LUMO";
    const eOpt = opticalGap(spec);
    // R6 (E-1): no xTB o resumo usa −IP e −EA; o nome do cartão diz isso antes do "HOMO"/"LUMO" (a ficha tem os orbitais).
    const homoName = xtbLevels ? "−IP (HOMO)" : "HOMO";
    const lumoName = xtbLevels ? "−EA (LUMO)" : "LUMO";
    const threshold = String(Number.isFinite(spec?.threshold) ? spec.threshold : 0.01).replace(".", ",");
    const rows = [
      ["λmax", peak?.wavelength_nm, "nm", spec?.label], [homoName, levels?.homo, "eV", levels?.label],
      [lumoName, levels?.lumo, "eV", levels?.label], [gapName, levels?.gap, "eV", levels?.label],
      ["Gap óptico (1ª excitação permitida)", eOpt, "eV", spec?.label]];
    const csv = () => downloadBlob(new Blob(["\ufeff" + ["polimero,n_unidades,grandeza,valor,unidade,metodo",
      ...rows.filter((r) => r[1] !== null && r[1] !== undefined).map((r) => [a.polymer, a.n, r[0], r[1], r[2], r[3] || ""]
        .map((c) => `"${spreadsheetSafe(c).replace(/"/g, '""')}"`).join(","))].join("\n")], { type: "text/csv;charset=utf-8" }),
    safeFileName(`${a.polymer}_N${a.n}_resultados.csv`));
    const png = () => chart && downloadSvgAsPng(chart, safeFileName(`${a.polymer}_N${a.n}_espectro.png`)).catch(() => toast("Não deu para gerar a imagem.", "error"));
    const nChips = h("div", { class: "seg small", role: "group", "aria-label": "Tamanho da cadeia" },
      ov.n_units.map((n) => h("button", { type: "button", class: n === a.n ? "on" : "", "aria-pressed": String(n === a.n),
        onclick: () => { a.n = n; draw(); } }, units(n))));
    const pick = polymers.length > 1 ? h("select", { "aria-label": "Polímero", style: { width: "auto" },
      onchange: (e) => { a.polymer = e.target.value; draw(); } }, polymers.map((p) => h("option", { value: p, selected: p === a.polymer }, p))) : null;
    // Sprint leigo R4, item 3: os tamanhos lado a lado, com o limite numa frase (pedaços curtos, não o polímero).
    const sizeRows = sizes.map((n, i) => ({ n, ...bySize[i] })).filter((r) => r.peak || r.levels);
    const perSize = sizeRows.length ? h("div", { class: "answer-sizes" },
      table([{ label: "Tamanho", render: (r) => (r.n === a.n ? h("strong", {}, units(r.n)) : units(r.n)) },
        { label: "λmax (nm)", class: "num", render: (r) => value(r.peak?.wavelength_nm, 0) },
        // R6 (E-8): HOMO e LUMO também por tamanho, com o mesmo nome do cartão.
        { label: `${homoName}, eV`, class: "num", render: (r) => value(r.levels?.homo, 2) },
        { label: `${lumoName}, eV`, class: "num", render: (r) => value(r.levels?.lumo, 2) },
        { label: "Gap óptico, eV", class: "num", render: (r) => value(opticalGap(r.spec), 2) },
        { label: `${gapName}, eV`, class: "num", render: (r) => value(r.levels?.gap, 2) }], sizeRows),
      // R7 (L6): a ressalva do LUMO acima de zero, que só aparecia no gráfico de níveis, também junto da tabela.
      xtbLevels && sizeRows.some((r) => r.levels?.lumo > 0) ? h("p", { class: "small", role: "note", style: { margin: "6px 0 0" } }, POSITIVE_LUMO_NOTE) : null,
      h("p", { class: "small", role: "note", style: { margin: "6px 0 0" } }, sizeRows.length > 1
        ? "Os valores ainda mudam com o tamanho: são pedaços curtos, não o valor do polímero. A estimativa para a cadeia longa está em Convergência com N."
        : "Só um tamanho calculado: é um pedaço curto, não o valor do polímero. Para estimar a cadeia longa, calcule mais tamanhos (Convergência com N).",
      onConvergence ? [" ", h("button", { type: "button", class: "link small", onclick: () => onConvergence() }, "Abrir Convergência com N")] : null)) : null;
    mount(host,
      h("div", { class: "row" }, h("h2", { style: { margin: 0 } }, `${a.polymer} · resultados`), pick, h("span", { class: "spacer" }), nChips),
      h("div", { class: "answer-grid" },
        line("Absorve mais em λmax", peak?.wavelength_nm, "nm", peak
          ? `onde esta cadeia de ${units(a.n)} mais absorve: a transição mais forte entre todos os estados calculados, sem limite de faixa (${spec.label})${peak.wavelength_nm < 400 ? "; ultravioleta, fora do visível" : ""}`
          : `sem espectro com ${units(a.n)}`),
        line(homoName, levels?.homo, "eV", xtbLevels ? "o negativo da energia para tirar um elétron (é de onde ele sai)" : "de onde o elétron sai"),
        line(lumoName, levels?.lumo, "eV", xtbLevels ? "o negativo da energia ganha ao pôr um elétron (é para onde ele vai)" : "para onde ele vai"),
        // R6 (E-16): a frase antiga ("menos a para pôr um") ficava truncada.
        line(gapName, levels?.gap, "eV", xtbLevels ? "energia para tirar um elétron menos a energia ganha ao pôr um" : "diferença de energia entre os dois"),
        // R5 (menor 1): quando a 1ª permitida é o próprio pico, "não é o pico" ficaria falso.
        // R6 (E-6): o corte de f que define "absorve luz" aparece no texto.
        line("Gap óptico", eOpt, "eV", eOpt === null ? `sem espectro com ${units(a.n)}`
          : peak && Math.abs(energyOf(peak) - eOpt) < 0.005
            ? `energia do 1º estado com f ≥ ${threshold} (a 1ª transição que absorve luz); aqui coincide com o pico λmax, mas nem sempre coincide`
            : `energia do 1º estado com f ≥ ${threshold} (a 1ª transição que absorve luz; não é o pico λmax)`)),
      h("p", { class: "small calc-line", style: { margin: "6px 0 0" } },
        calculatedLine({ n: a.n, ...info, methods: [levels?.label, spec?.label] })),
      levels || peak ? h("p", { class: "small", style: { margin: "6px 0 0" } },
        !levels || xtbLevels
          ? "O gap fundamental (IP − EA) e o gap óptico medem coisas diferentes: no fundamental o elétron sai da molécula; no óptico ele só sobe de nível, por isso o óptico costuma ser menor. Num espectro medido, o gap óptico costuma ser lido no início (borda) da absorção, não no pico."
          : "O gap HOMO–LUMO vem dos orbitais; o gap óptico vem do espectro. Num espectro medido, o gap óptico costuma ser lido no início (borda) da absorção, não no pico.") : null,
      levels ? h("p", { class: "small muted", style: { margin: "6px 0 0" } }, xtbLevels
        ? `Níveis do ${levels.label}: no xTB, HOMO e LUMO são −IP e −EA verticais (energia para tirar e para pôr um elétron); não são orbitais de DFT.`
        : `Níveis do ${levels.label} (orbitais).`)
        : h("p", { class: "small muted", style: { margin: "6px 0 0" } }, `Sem HOMO/LUMO com ${units(a.n)}.`),
      perSize,
      h("div", { class: "row", style: { marginTop: "10px" } },
        h("button", { type: "button", class: "secondary small", disabled: !chart, onclick: png }, "Baixar figura (PNG)"),
        h("button", { type: "button", class: "secondary small", onclick: csv }, "Baixar tabela (CSV)")),
      chart ? h("div", { class: "answer-chart" }, chart,
        h("p", { class: "small muted" }, "Curva alargada só para visualização; as barras são as transições calculadas.")) : null);
  }
  mount(host, h("p", { class: "small muted" }, "Lendo os resultados…"));
  draw();
  return host;
}

export async function tabAnalysis(project, body) {
  const base = `/api/projects/${project.uid}`;
  // Grandezas calculadas fora do PolyCalc e curvas experimentais (CSVs locais da home) vêm junto com o overview, em
  // paralelo: não atrasam o primeiro gráfico. A sub-aba Outras grandezas só aparece quando há linhas ou recusas.
  const [ov, ext, expCurves] = await Promise.all([
    api.get(`${base}/analysis/overview`),
    api.get(`${base}/analysis/external`).catch(() => ({ rows: [], errors: [] })),
    api.get(`${base}/analysis/experimental-curves`).catch(() => ({ curves: [], errors: [] })),
  ]);
  if (!ov.labels.length) {
    // R6 (L-4): depois de um envio, o estado dele no lugar de "falta calcular" (que mandava calcular de novo).
    const send = lastSendState(await api.get("/api/pipeline?limit=50").catch(() => []), project.uid);
    if (send) {
      mount(body, h("div", { class: "empty" },
        h("p", {}, h("strong", {}, `Ainda não há resultados. ${send.title}.`)),
        h("p", { class: "small" }, send.note),
        h("p", {}, h("button", { type: "button", class: "ops", onclick: async () => (await import("./pipeline.js")).showPipeline(send.uid) },
          "Abrir o envio"))));
      return;
    }
    mount(body, h("div", { class: "empty" },
      h("p", {}, h("strong", {}, "Ainda não há resultados: falta calcular.")),
      h("p", {}, h("a", { class: "button ops", href: "#/" }, "Calcular agora")),
      h("p", { class: "small" }, "Já calculou em outro lugar? Importe as saídas de xTB, sTDA, DFT ou TD-DFT na aba Cálculos.")));
    return;
  }
  const st = {
    sub: "levels", n: null,
    variant: ov.variants.length === 1 ? ov.variants[0] : (ov.variants.includes("truncated") ? "truncated" : ov.variants[0]),
    quantity: "homo", fwhm: 25, normalize: true, xAxis: "inv", polymer: null, showExp: true,
    levelLabels: null, x: null, y: null, convLabel: null, convPolymer: "", convQuantity: null, expKey: null,
    showExpCurves: true,
    polymers: null,  // E22: polímeros nos gráficos (null = todos)
    specAll: true, specLabel: null,  // UX v2: espectro abre com todos os polímeros que têm espectro, um protocolo por vez
    specMethod: null, levelMethod: null,  // toggle de nível por gráfico: null = escolha padrão; "" = sobrepor níveis
  };
  const moduleOf = (label) => ov.labels.find((l) => l.label === label)?.module || "";
  const chartHead = (title, toggle) => h("div", { class: "chart-head" }, h("h2", {}, title), toggle);
  const polyParam = () => (st.polymers ? st.polymers.join(",") : null);
  // UX v2: leituras desta aba guardadas por 30 s, para trocar de seletor sem repetir a mesma consulta.
  const memo = new Map();
  const get = (url) => {
    const hit = memo.get(url);
    if (hit && Date.now() - hit.at < 30000) return hit.p;
    const p = api.get(url);
    memo.set(url, { at: Date.now(), p });
    p.catch(() => memo.delete(url));
    return p;
  };
  const levelsUrl = (n) => `${base}/analysis/levels?${query({ n_units: n, variant: st.variant, polymers: polyParam() })}`;
  const spectraUrl = (p, fwhm = st.fwhm, win = null) => `${base}/analysis/spectra?${query({ polymer: p, n_units: st.n, variant: st.variant, fwhm_nm: fwhm,
    window_min_nm: win ? win[0] : null, window_max_nm: win ? win[1] : null })}`;
  // UX v2 (1B): quem tem espectro em cada N vem do servidor (overview.coverage); sem isso, lê polímero por polímero.
  const withSpectrum = (pool) => {
    const cov = ov.coverage && ov.coverage[String(st.n)];
    return cov ? pool.filter((p) => cov.spectra_polymers.includes(p)) : pool;
  };
  const shown = () => st.polymers || ov.polymers;
  const missingNote = (names, what) => (names.length
    ? h("div", { class: "callout warn small", role: "note" }, `${what} com N = ${st.n}: ${names.join(", ")}.`) : null);
  // UX v2 (1B): "Sem HOMO/LUMO com N = 2: D18 e PM6 (rodando); PTQ10 (sem cálculo neste N)."
  const whyNote = (missing, what) => (missing.length
    ? h("div", { class: "callout warn small", role: "note" }, `${what} com N = ${st.n}: ${whyText(missing)}.`) : null);
  // IRIS (1B): nos Espectros, o mesmo motivo dos Níveis (rodando, pacote pronto, falhou, sem cálculo neste N).
  const stateOf = new Map((ov.status || []).map((x) => [x.polymer, x.state]));
  const spectrumWhy = (p) => {
    const state = stateOf.get(p);
    if (["running", "ready", "failed"].includes(state)) return state;
    const names = ov.coverage && ov.coverage[String(st.n)] && ov.coverage[String(st.n)].names;
    return names ? (names.includes(p) ? "no_spectrum" : "no_n") : null;   // servidor antigo: sem motivo
  };

  // N padrão = o N com mais polímeros com resultado (empate: o maior N). Antes era 4 ou o maior N, que num teste em
  // andamento é o menos completo. Se o servidor já disser qual é (default_n), vale o do servidor.
  if (Number.isInteger(ov.default_n) && ov.n_units.includes(ov.default_n)) st.n = ov.default_n;
  else if (ov.n_units.length === 1) st.n = ov.n_units[0];
  else {
    const counts = await Promise.all(ov.n_units.map((n) => get(levelsUrl(n))
      .then((d) => d.polymers.filter((p) => p.series.length).length).catch(() => -1)));
    let top = -2;
    ov.n_units.forEach((n, i) => { if (counts[i] >= top) { top = counts[i]; st.n = n; } });
  }

  // Espectro de cada polímero neste N (a mesma leitura serve aos Espectros e às Transições). Lê só até achar `need`
  // polímeros com espectro: cada bloco pede o que ainda falta, em paralelo (num projeto grande, não lê todos).
  async function spectraOf(polymers, need = 6, fwhm = st.fwhm, counts = (d) => d.series.length > 0) {
    const out = [];
    let found = 0, i = 0;
    while (i < polymers.length && found < need) {
      const block = polymers.slice(i, i + need - found);
      i += block.length;
      const parts = await Promise.all(block.map((p) => get(spectraUrl(p, fwhm)).then((d) => ({ ...d, polymer: p }))));
      out.push(...parts);
      found += parts.filter(counts).length;
    }
    return { parts: out, complete: i >= polymers.length };
  }
  const host = h("div");
  const nav = h("div", { class: "seg", role: "group", "aria-label": "Tipo de análise" });
  const withQ = (q) => ov.labels.filter((l) => l.quantities.includes(q)).map((l) => l.label);
  const nPicker = () => picker("Unidades (N)", ov.n_units.map((n) => [n, `N = ${n}`]), st.n, (v) => { st.n = Number(v); draw(); });
  const variantPicker = () => (ov.variants.length > 1
    ? picker("Variante", ov.variants.map((v) => [v, v === "truncated" ? "truncada (capeada)" : v === "full" ? "completa" : v]), st.variant, (v) => { st.variant = v; draw(); })
    : null);
  const quantityPicker = (allowed) => picker("Grandeza", allowed.map((q) => [q, ov.quantities[q].label]), st.quantity, (v) => { st.quantity = v; draw(); });

  async function drawLevels() {
    const data = await get(levelsUrl(st.n));
    // Protocolos com cálculo neste N mas sem nenhuma grandeza de nível (ex.: g-xTB sem IP/EA): diz por que não aparecem.
    const noLevels = ov.labels.filter((l) => !l.quantities.length && l.n_units.includes(st.n) && l.module === "xtb").map((l) => l.label);
    const withData = data.polymers.filter((p) => p.series.length);
    const methods = methodsPresent(data.labels, moduleOf,
      (m) => withData.filter((p) => p.series.some((sr) => moduleOf(sr.label) === m)).length, withData.length);
    if (st.levelMethod === null || (st.levelMethod && !methods.some((m) => m.id === st.levelMethod))) {
      st.levelMethod = methods.some((m) => m.id === "xtb") ? "xtb" : (methods[0]?.id ?? "");
    }
    if (!st.levelTouched) st.levelLabels = data.labels.slice(0, 4);  // sem escolha explícita, mostra os protocolos deste N
    // Um nível escolhido = os protocolos desse método; "Sobrepor níveis" = a escolha livre por protocolo (até 6).
    const chosen = st.levelMethod ? data.labels.filter((l) => moduleOf(l) === st.levelMethod).slice(0, 6)
      : st.levelLabels.filter((l) => data.labels.includes(l));
    const hasExp = data.polymers.some((p) => p.experimental.homo || p.experimental.lumo);
    const checks = h("div", { class: "chips", role: "group", "aria-label": "Protocolos no diagrama" },
      data.labels.map((label) => h("button", { type: "button", class: `chip with-swatch ${chosen.includes(label) ? "on" : ""}`, "aria-pressed": String(chosen.includes(label)),
        onclick: () => { st.levelTouched = true; st.levelLabels = chosen.includes(label) ? chosen.filter((l) => l !== label) : [...chosen, label].slice(-6); draw(); } },
      chosen.includes(label) ? h("i", { class: `swatch ${seriesClass(chosen.indexOf(label))}`, "aria-hidden": "true" }) : null, label)));
    // UX v2: polímero no diagrama sem algum dos protocolos marcados (ex.: só xTB enquanto o DFT roda) é dito, não some.
    const partial = new Map();
    for (const p of data.polymers.filter((x) => x.series.length)) {
      const lack = chosen.filter((l) => !p.series.some((sr) => sr.label === l));
      if (lack.length) partial.set(lack.join("\u0000"), [...(partial.get(lack.join("\u0000")) || []), p.polymer]);
    }
    const partialNote = partial.size ? h("div", { class: "callout warn small", role: "note" },
      [...partial].map(([lack, names]) => `Parcial com N = ${st.n}: ${andList(names)} sem ${andList(lack.split("\u0000"))}.`).join(" ")) : null;
    const rows = data.polymers.flatMap((p) => [
      ...p.series.filter((sr) => chosen.includes(sr.label)).map((sr) => ({ polymer: p.polymer, source: sr.label, homo: sr.homo, lumo: sr.lumo, gap: sr.gap, note: Object.values(sr.origin)[0] || "" })),
      ...(p.experimental.homo || p.experimental.lumo ? [{ polymer: p.polymer, source: "Experimental", homo: p.experimental.homo?.mean ?? null,
        lumo: p.experimental.lumo?.mean ?? null, gap: p.experimental.gap?.mean ?? null, note: `${p.experimental.homo?.n || p.experimental.lumo?.n} medida(s)` }] : []),
    ]);
    return [
      chartHead("Níveis de energia (HOMO e LUMO)", levelToggle("Níveis de energia", methods, st.levelMethod, (id) => { st.levelMethod = id; draw(); })),
      h("div", { class: "analysis-controls" }, nPicker(), variantPicker(),
        hasExp ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: st.showExp, onchange: (e) => { st.showExp = e.target.checked; draw(); } }), "mostrar experimental") : null),
      wavefunctionNote(data),
      scaleNote(data),
      st.levelMethod ? null : h("div", {}, h("label", {}, "Protocolos (até 6)"), checks),
      hasExp && st.showExp ? legend([{ label: "Experimental", cls: "experimental", dashed: true }]) : null,
      data.missing ? whyNote(data.missing, "Sem HOMO/LUMO")
        : missingNote(shown().filter((p) => !data.polymers.some((x) => x.polymer === p && x.series.length)), "Sem HOMO/LUMO"),
      partialNote,
      h("div", { class: "chart-scroll" }, levelDiagram(data, chosen, { showExperimental: hasExp && st.showExp })),
      noLevels.length ? h("p", { class: "small muted", role: "note" }, `${andList(noLevels)}: sem HOMO/LUMO neste gráfico: a saída não traz IP/EA (no xTB eles vêm da opção --vipea; o g-xTB não os calcula). A geometria dele é usada nos espectros sTDA, em Espectros e em Convergência com N.`) : null,
      h("p", { class: "origin-note" }, "Cada polímero tem uma coluna por protocolo: traço de baixo = HOMO, traço de cima = LUMO. No xTB os níveis são −IP e −EA verticais (LUMO acima de zero = EA negativa: ânion não ligado neste nível); no DFT e no TD-DFT, os orbitais do estado fundamental. Níveis experimentais aparecem tracejados e nunca entram na série calculada. Valor ausente fica sem traço."),
      dataTable([{ label: "Polímero", key: "polymer" }, { label: "Origem", key: "source" }, { label: "HOMO (eV)", class: "num", render: (r) => eV(r.homo) },
        { label: "LUMO (eV)", class: "num", render: (r) => eV(r.lumo) }, { label: "Gap (eV)", class: "num", render: (r) => eV(r.gap) }, { label: "Como foi obtido", key: "note" }], rows),
    ];
  }

  async function drawSpectra() {
    // UX v2: sem escolha, sobrepõe os polímeros com espectro neste N (até 6), um protocolo por vez (o que mais polímeros têm).
    const pool = st.polymers ? st.polymers : st.specAll ? ov.polymers : [st.polymer];
    // 1B: a janela do eixo vem do servidor, ajustada aos estados (só exibição). Só conta como vaga quem tem algum estado
    // com f ≥ 0,01 no eixo (sugestão da THEMIS): quem não tem vira aviso, não curva.
    const bright = (sr) => sr.sticks.some((x) => (x.oscillator_strength ?? 0) >= F_MIN);
    // THEMIS (1B): "sem estado claro" vem de n_bright === 0 (todos os estados), não dos estados do eixo. Com estado claro
    // fora de 50–2000 nm, o aviso diz isso. Servidor antigo (sem n_bright): decide pelos estados do eixo.
    const dark = (sr) => (Number.isInteger(sr.n_bright) ? sr.n_bright === 0 : !bright(sr));
    const drawable = (d) => d.series.some(bright);
    const candidates = withSpectrum(pool);
    const { parts: fetched, complete } = await spectraOf(candidates, 6, st.fwhm, drawable);
    // Sem espectro = o servidor já disse que não tem (coverage) ou a leitura voltou vazia; quem não foi lido não entra.
    const noSpectrum = pool.filter((p) => !candidates.includes(p) || fetched.some((d) => d.polymer === p && !d.series.length));
    const withSpec = fetched.filter((d) => d.series.length);
    let slots = 0;
    let parts = withSpec.filter((d) => !drawable(d) || ++slots <= 6);
    const labels = [...new Set(parts.flatMap((d) => d.series.map((sr) => sr.label)))].sort();
    const cover = (l) => parts.filter((d) => d.series.some((sr) => sr.label === l)).length;
    const mostCovered = (ls) => ls.reduce((a, b) => (cover(b) > cover(a) ? b : a));
    const methods = methodsPresent(labels, moduleOf,
      (m) => parts.filter((d) => d.series.some((sr) => moduleOf(sr.label) === m)).length, parts.length);
    if (st.specMethod === null || (st.specMethod && !methods.some((m) => m.id === st.specMethod))) {
      st.specMethod = labels.length ? moduleOf(mostCovered(labels)) : "";
    }
    // Nível escolhido: um protocolo desse método (o que mais polímeros têm); "Sobrepor níveis": todos os protocolos.
    const inMethod = st.specMethod ? labels.filter((l) => moduleOf(l) === st.specMethod) : labels;
    let label = st.specLabel;
    if (!st.specMethod) label = "";
    else if (label === null || !inMethod.includes(label)) label = inMethod.length ? mostCovered(inMethod) : "";
    const multi = parts.length > 1;
    const tag = (sr) => (multi && !label ? `${sr.polymer} · ${sr.label}` : multi ? sr.polymer : sr.label);
    const pick = (ps) => ps.flatMap((d) => d.series.filter((sr) => !label || sr.label === label).map((sr) => ({ ...sr, polymer: d.polymer })));
    let curves = pick(parts);
    // Curvas sobrepostas com janelas diferentes: pede de novo no eixo comum (a soma de gaussianas é a mesma, só a grade muda).
    const wins = curves.filter(bright).map((sr) => sr.window_nm).filter(Boolean);
    if (wins.length > 1 && new Set(wins.map((w) => w.join("-"))).size > 1) {
      const win = [Math.min(...wins.map((w) => w[0])), Math.max(...wins.map((w) => w[1]))];
      const again = await Promise.all(parts.map((d) => get(spectraUrl(d.polymer, st.fwhm, win)).then((x) => ({ ...x, polymer: d.polymer }))));
      parts = again;
      curves = pick(parts);
    }
    const blind = curves.filter((sr) => !bright(sr));
    const drawn = curves.filter(bright).slice(0, 6);
    const nDrawable = curves.length - blind.length;
    const shownPolymers = new Set(drawn.map((sr) => sr.polymer));
    const expShown = st.showExpCurves && drawn.length ? expCurves.curves.filter((c) => shownPolymers.has(c.polymer)) : [];
    // A curva experimental tem unidade arbitrária: com "normalizar", pico = 1 como as calculadas; sem, o pico dela fica na
    // altura da maior curva calculada (a nota diz isso).
    const expScale = st.normalize ? 1 : Math.max(1e-12, ...drawn.flatMap((sr) => sr.intensity));
    const spans = [...drawn.map((sr) => sr.window_nm).filter(Boolean), ...expShown.map((c) => [c.wavelength_nm[0], c.wavelength_nm[c.wavelength_nm.length - 1]])];
    const xDomain = drawn.length && drawn[0].window_nm ? [Math.min(...spans.map((w) => w[0])), Math.max(...spans.map((w) => w[1]))] : undefined;
    const series = drawn.map((sr, i) => {
      const top = Math.max(1e-12, ...sr.intensity);
      // IRIS: as séries 1 e 2 são dois azuis; a 2ª vai tracejada para não depender só da cor.
      return { label: tag(sr), cls: seriesClass(i), line: true, markers: false, dashed: i === 1,
        points: sr.wavelength_nm.map((x, k) => ({ x, y: st.normalize ? sr.intensity[k] / top : sr.intensity[k] })) };
    }).concat(expShown.map((c, j) => {
      const top = Math.max(1e-12, ...c.intensity);
      return { label: `Experimental · ${multi ? `${c.polymer} · ` : ""}${c.label}`, cls: seriesClass(drawn.length + j), line: true, markers: false, dashed: true,
        points: c.wavelength_nm.map((x, k) => ({ x, y: (c.intensity[k] / top) * expScale })) };
    }));
    const who = (sr) => (!multi ? sr.label : label ? sr.polymer : `${sr.polymer} · ${sr.label}`);
    const outside = (sr) => (sr.n_below ?? 0) + (sr.n_above ?? 0);
    const out = drawn.filter((sr) => outside(sr) > 0).map((sr) => `${who(sr)}, ${outside(sr)} de ${sr.n_states} estados${sr.n_bright_outside ? "" : " (todos com f < 0,01)"}`);
    const cut = drawn.filter((sr) => sr.cut).map(who);
    const rows = drawn.flatMap((sr) => sr.sticks.map((stick) => ({ polymer: sr.polymer, label: sr.label, ...stick })));
    const fwhm = h("input", { id: "an-fwhm", type: "number", min: 1, max: 200, step: 1, value: st.fwhm,
      onchange: (e) => { st.fwhm = Math.min(200, Math.max(1, Number(e.target.value) || 25)); draw(); } });
    const where = pool.length === 1 ? ` para ${pool[0]}` : "";
    const blindName = (sr) => (multi ? who(sr) : labels.length > 1 && !label ? `${sr.polymer} · ${sr.label}` : sr.polymer);
    const notShown = (n) => (n > 1 ? "curvas não mostradas" : "curva não mostrada");
    const darkOnes = blind.filter(dark), offAxis = blind.filter((sr) => !dark(sr));
    const blindText = [
      darkOnes.length ? `${andList(darkOnes.map(blindName))}: nenhum estado com f ≥ 0,01; ${notShown(darkOnes.length)}.` : "",
      offAxis.length ? `${andList(offAxis.map(blindName))}: estado com f ≥ 0,01 fora do eixo possível (50–2000 nm); ${notShown(offAxis.length)}.` : "",
    ].filter(Boolean).join(" ");
    // IRIS: os avisos de cima viram um só (quem não tem espectro, quem não tem o protocolo, quem não tem estado claro).
    const noSpecText = pool.length > 1 && noSpectrum.length
      ? `Sem espectro com N = ${st.n}: ${whyText(noSpectrum.map((p) => ({ polymer: p, reason: spectrumWhy(p) })))}.` : "";
    const lacking = label ? parts.filter((d) => !d.series.some((sr) => sr.label === label)).map((d) => d.polymer) : [];
    const lackText = lacking.length ? `Sem ${label} com N = ${st.n}: ${lacking.join(", ")}.` : "";
    const top = [noSpecText, lackText, drawn.length ? blindText : ""].filter(Boolean).join(" ");
    return [
      chartHead("Espectro de absorção", levelToggle("Espectro de absorção", methods, st.specMethod, (id) => { st.specMethod = id; st.specLabel = null; draw(); })),
      h("div", { class: "analysis-controls" },
        st.polymers ? h("div", { class: "small muted" }, `Polímeros marcados acima: ${st.polymers.length}.`)
          : picker("Polímero", [["*", "todos com espectro"], ...ov.polymers.map((p) => [p, p])], st.specAll ? "*" : st.polymer,
            (v) => { st.specAll = v === "*"; if (!st.specAll) st.polymer = v; draw(); }),
        st.specMethod && inMethod.length > 1 ? picker("Protocolo", inMethod.map((l) => [l, l]), label, (v) => { st.specLabel = v; draw(); }) : null,
        nPicker(), variantPicker(),
        h("div", {}, h("label", { for: "an-fwhm" }, "Largura FWHM (nm)"), fwhm),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: st.normalize, onchange: (e) => { st.normalize = e.target.checked; draw(); } }), "normalizar cada curva"),
        expCurves.curves.length ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: st.showExpCurves, onchange: (e) => { st.showExpCurves = e.target.checked; draw(); } }), "mostrar curvas experimentais") : null),
      top ? h("div", { class: "callout warn small", role: "note" }, top) : null,
      expCurves.errors?.length ? h("div", { class: "callout warn small", role: "note" }, `Linhas recusadas em curvas_experimentais.csv: ${expCurves.errors.join("; ")}`) : null,
      !complete ? h("p", { class: "small muted" }, "Mostrando os 6 primeiros polímeros com espectro. Escolha outros em “Polímeros no gráfico”.") : null,
      nDrawable > 6 ? h("p", { class: "small muted" }, `Mostrando 6 de ${nDrawable} curvas. Escolha um nível de cálculo.`) : null,
      drawn.length ? legend(series) : null,
      drawn.length
        ? xyChart({ series, xDomain, width: 960, xLabel: "Comprimento de onda (nm)", yLabel: st.normalize ? "Intensidade normalizada" : "Intensidade (força de oscilador alargada)",
          ariaLabel: `Espectros calculados${parts.length === 1 ? ` de ${parts[0].polymer}` : ""}, N = ${st.n}${label ? `, ${label}` : ""}: ${series.map((sr) => sr.label).join("; ")}`, xTickFormat: (v) => fmtNumber(v, 0) })
        : h("div", { class: "empty" }, blind.length ? blindText : `Nenhum espectro (sTDA ou TD-DFT)${where} com N = ${st.n}.`),
      out.length || cut.length ? h("div", { class: "callout warn small", role: "note" },
        [out.length ? `Fora do eixo (só a cauda aparece): ${out.join("; ")}.` : "", cut.length ? `Curva cortada na borda: ${andList(cut)}.` : ""].filter(Boolean).join(" ")) : null,
      expShown.length ? h("p", { class: "origin-note" }, `Tracejadas: curvas experimentais do polímero (${st.normalize ? "normalizadas" : "pico na altura da maior curva calculada; unidade arbitrária"}; ${expShown.map((c) => `${c.label}${c.note ? ` — ${c.note}` : ""}`).join("; ")}). O oligômero calculado com N = ${st.n} é uma cadeia curta: quanto menor N, mais para o UV ele absorve; o polímero real, de cadeia longa, absorve no visível. Compare a tendência com N, não o pico de um N só.`) : null,
      h("p", { class: "origin-note" }, `Gaussiana, FWHM ${fmtNumber(st.fwhm, 0)} nm. Eixo ajustado aos estados com f ≥ 0,01. Só para visualização; não é previsão experimental. O λmax do resumo (também no CSV baixado dele) usa todos os estados. Já as colunas terminadas em _in_window, nas tabelas montadas na aba Dados, usam só 250–1200 nm e podem dar outro número nos tamanhos pequenos.`),
      rows.length ? dataTable([{ label: "Polímero", key: "polymer" }, { label: "Protocolo", key: "label" }, { label: "Estado", key: "state" }, { label: "λ (nm)", class: "num", render: (r) => fmtNumber(r.wavelength_nm, 1) },
        { label: "E (eV)", class: "num", render: (r) => fmtNumber(r.energy_eV, 3) }, { label: "f", class: "num", render: (r) => fmtNumber(r.oscillator_strength, 4) }], rows, "Estados excitados") : null,
    ];
  }

  async function drawParity() {
    const allowed = Object.keys(ov.quantities).filter((q) => withQ(q).length >= 2);
    if (!allowed.length) return [h("div", { class: "empty" }, "São precisos dois protocolos com a mesma grandeza para comparar (ex.: xTB e TD-DFT).")];
    if (!allowed.includes(st.quantity)) st.quantity = allowed[0];
    const labels = withQ(st.quantity);
    if (!labels.includes(st.x)) st.x = labels[0];
    if (!labels.includes(st.y) || st.y === st.x) st.y = labels.find((l) => l !== st.x);
    const data = await api.get(`${base}/analysis/parity?${query({ quantity: st.quantity, x: st.x, y: st.y, n_units: st.n, variant: st.variant , polymers: polyParam()})}`);
    const q = ov.quantities[st.quantity];
    return [
      h("div", { class: "analysis-controls" }, quantityPicker(allowed),
        picker("Eixo x", labels.map((l) => [l, l]), st.x, (v) => { st.x = v; draw(); }),
        picker("Eixo y", labels.map((l) => [l, l]), st.y, (v) => { st.y = v; draw(); }), nPicker(), variantPicker()),
      wavefunctionNote(data),
      ...parityStats(data),
      xyChart({ diagonal: true, xLabel: `${q.label} — ${st.x} (eV)`, yLabel: `${q.label} — ${st.y} (eV)`,
        ariaLabel: `Paridade de ${q.label}: ${st.y} contra ${st.x}, ${data.points.length} polímeros`,
        series: paritySeries(data, `${st.y} × ${st.x}`) }),
      data.n_flagged ? legend([{ label: "Par sem marca", cls: seriesClass(0) }, { label: "Par marcado (anel vazio)", cls: seriesClass(0), hollow: true }]) : null,
      h("p", { class: "origin-note" }, "A reta tracejada é y = x. Só entram polímeros que têm o valor nos dois protocolos. Viés médio = média de (y − x)."),
      dataTable([{ label: "Polímero", key: "polymer" }, { label: `${st.x} (eV)`, class: "num", render: (r) => eV(r.x) }, { label: `${st.y} (eV)`, class: "num", render: (r) => eV(r.y) },
        { label: "y − x (eV)", class: "num", render: (r) => eV(r.y - r.x) },
        ...(data.n_flagged ? [{ label: "Par marcado", render: (r) => (r.flagged ? `sim (${r.flags.join("; ")})` : "não") }] : [])], data.points),
    ];
  }

  function experimentalImport() {
    const file = h("input", { type: "file", accept: ".csv,text/csv", id: "an-exp-file" });
    const map = h("textarea", { id: "an-exp-map", rows: 3, placeholder: "nome na tabela = nome da unidade no projeto (um por linha)\nex.: D18-B = D18" });
    const report = h("div");
    const send = h("button", { type: "button", onclick: async () => {
      if (!file.files[0]) { toast("Escolha o arquivo CSV com os dados experimentais.", "error"); return; }
      const nameMap = Object.fromEntries(map.value.split("\n").map((l) => l.split("=").map((x) => x.trim())).filter((p) => p.length === 2 && p[0] && p[1]));
      send.disabled = true;
      try {
        const out = await api.post(`${base}/experimental/import-csv`, { content: await file.files[0].text(), filename: file.files[0].name, name_map: nameMap });
        mount(report, importReport(out));
        Object.assign(ov, await api.get(`${base}/analysis/overview`));
        memo.clear();  // os níveis trazem o experimental: não reaproveitar a leitura antiga
        if (!out.unmatched.length) draw();
      } catch (err) { toast(err.message, "error"); } finally { send.disabled = false; }
    } }, "Importar tabela");
    return h("details", { class: "advanced", open: !ov.experimental_keys.length },
      h("summary", {}, "Importar dados experimentais (CSV)"),
      h("p", { class: "small muted" }, "Uma linha por medida, com uma coluna de polímero e colunas como E HOMO (eV), E LUMO (eV), Eg (eV), λmax (nm). Vírgula decimal é aceita; várias linhas do mesmo polímero são repetições (média e desvio). Opcional, em cada linha: escala_referencia (rótulo livre da escala da fonte, ex.: Fc/Fc+) e ref_vs_vacuo_eV (nível do par de referência contra o vácuo adotado pela fonte, em eV, negativo)."),
      h("div", { class: "field" }, h("label", { for: "an-exp-file" }, "Arquivo"), file),
      h("div", { class: "field" }, h("label", { for: "an-exp-map" }, "Mapa de nomes ", h("span", { class: "hint" }, "(opcional)")), map),
      send, report);
  }

  async function drawExperimental() {
    if (!ov.experimental_keys.length) return [h("div", { class: "empty" }, "Este projeto ainda não tem dados experimentais."), experimentalImport()];
    const allowed = Object.keys(ov.quantities).filter((q) => withQ(q).length);
    if (!allowed.includes(st.quantity)) st.quantity = allowed[0];
    if (!ov.experimental_keys.includes(st.expKey)) st.expKey = ov.experimental_keys.includes(EXP_DEFAULT[st.quantity]) ? EXP_DEFAULT[st.quantity] : ov.experimental_keys[0];
    const data = await api.get(`${base}/analysis/experimental?${query({ quantity: st.quantity, exp_key: st.expKey, n_units: st.n, variant: st.variant , polymers: polyParam()})}`);
    const q = ov.quantities[st.quantity];
    const expName = EXP_LABEL[st.expKey] || st.expKey;
    const series = data.series.map((sr, i) => ({ label: sr.label, cls: seriesClass(i),
      points: sr.points.map((p) => ({ x: p.exp, y: p.calc, xErr: p.exp_std || 0, title: `${p.polymer} · ${sr.label}: experimental ${fmtNumber(p.exp, 3)}${p.exp_std ? ` ± ${fmtNumber(p.exp_std, 3)}` : ""} (${p.exp_n} medida${p.exp_n > 1 ? "s" : ""}) × calculado ${fmtNumber(p.calc, 3)}` })) }));
    const rows = data.series.flatMap((sr) => sr.points.map((p) => ({ label: sr.label, ...p })));
    return [
      h("div", { class: "analysis-controls" },
        picker("Grandeza calculada", allowed.map((v) => [v, ov.quantities[v].label]), st.quantity, (v) => { st.quantity = v; st.expKey = null; draw(); }),
        picker("Medida experimental", ov.experimental_keys.map((k) => [k, EXP_LABEL[k] || k]), st.expKey, (v) => { st.expKey = v; draw(); }), nPicker(), variantPicker()),
      wavefunctionNote(data),
      scaleNote(data),
      legend(series),
      xyChart({ diagonal: true, series, xLabel: `${expName} (medido)`, yLabel: `${q.label} (calculado, eV)`,
        ariaLabel: `${q.label} calculado contra ${expName}, ${data.series.length} protocolos` }),
      table([{ label: "Protocolo", key: "label" }, { label: "Pontos", class: "num", render: (r) => r.points.length },
        { label: "r de Pearson", class: "num", render: (r) => (r.stats && r.stats.r !== null ? fmtNumber(r.stats.r, 3) : "—") },
        { label: "MAE (eV)", class: "num", render: (r) => (r.stats ? fmtNumber(r.stats.mae, 3) : "—") },
        { label: "Viés médio (eV)", class: "num", render: (r) => (r.stats ? fmtNumber(r.stats.bias, 3) : "—") },
        { label: "Observação", render: (r) => r.reason || "" }], data.series, { empty: "Nenhum polímero tem as duas informações (calculada e experimental) com esta seleção." }),
      h("p", { class: "origin-note" }, "Eixo x: média das medidas experimentais (barra = desvio-padrão das repetições). Eixo y: valor calculado. O experimental nunca entra na série calculada; viés = média de (calculado − experimental). Atenção ao comparar gap fundamental calculado com gap óptico medido: são grandezas diferentes."),
      dataTable([{ label: "Polímero", key: "polymer" }, { label: "Protocolo", key: "label" }, { label: "Experimental", class: "num", render: (r) => eV(r.exp) },
        { label: "± desvio", class: "num", render: (r) => eV(r.exp_std) }, { label: "Medidas", class: "num", key: "exp_n" }, { label: "Calculado", class: "num", render: (r) => eV(r.calc) }], rows),
      experimentalImport(),
    ];
  }

  async function drawConvergence() {
    // Sprint leigo R4, item 3: abre no λmax (energia da transição mais forte), a pergunta do leigo; a grandeza daqui é
    // só desta sub-aba (as outras continuam em HOMO).
    const allowed = Object.keys(ov.quantities).filter((q) => withQ(q).length);
    if (!allowed.includes(st.convQuantity)) st.convQuantity = allowed.includes("e_lmax") ? "e_lmax" : allowed[0];
    const quantity = st.convQuantity;
    const lambda = quantity === "e_lmax";
    const labels = withQ(quantity);
    if (!labels.includes(st.convLabel)) st.convLabel = labels.slice().sort((a, b) => ov.labels.find((l) => l.label === b).n_units.length - ov.labels.find((l) => l.label === a).n_units.length)[0];
    const data = await api.get(`${base}/analysis/convergence?${query({ quantity, label: st.convLabel, variant: st.variant , polymers: polyParam()})}`);
    const shown = data.polymers.filter((p) => !st.convPolymer || p.polymer === st.convPolymer);
    const inv = st.xAxis === "inv";
    const series = shown.map((p, i) => ({ label: p.polymer, cls: seriesClass(i), line: !inv,
      points: p.points.map((pt) => ({ x: inv ? 1 / pt.n : pt.n, y: pt.value, title: `${p.polymer}, N = ${pt.n}: ${fmtNumber(pt.value, 3)} eV${lambda ? ` (${fmtNumber(HC_EV_NM / pt.value, 0)} nm)` : ""}` })) }));
    const lines = inv ? shown.filter((p) => p.fit).map((p) => {
      const xMax = Math.max(...p.points.map((pt) => 1 / pt.n));
      return { cls: seriesClass(shown.indexOf(p)), dashed: true, x1: 0, y1: p.fit.intercept, x2: xMax, y2: p.fit.intercept + p.fit.slope * xMax,
        title: `${p.polymer}: N → ∞ = ${fmtNumber(p.fit.intercept, 3)} eV (R² = ${fmtNumber(p.fit.r2, 3)}, ${p.fit.n} pontos)` };
    }) : [];
    const q = quantity === "gap" && /^(xTB|g-xTB)\b/.test(st.convLabel || "") ? { ...ov.quantities.gap, label: "Gap fundamental (IP−EA)" } : ov.quantities[quantity];
    const nm = (eV) => (eV > 0 ? fmtNumber(HC_EV_NM / eV, 0) : "—");
    // A faixa nunca fica "—" sem dizer por quê: com 3 tamanhos há reta, mas a faixa (reta sem o menor N) pede 4.
    const rangeText = (r) => {
      if (r.range) {
        const [lo, hi] = r.range;
        return lambda ? `${fmtNumber(lo, 2)}–${fmtNumber(hi, 2)} eV (${nm(hi)}–${nm(lo)} nm)` : `${fmtNumber(lo, 2)}–${fmtNumber(hi, 2)}`;
      }
      return `a faixa precisa de ${ov.min_points + 1} tamanhos (há ${r.points.length})`;
    };
    const quantityPick = picker("Grandeza", allowed.map((k) => [k, ov.quantities[k].label]), quantity, (v) => { st.convQuantity = v; draw(); });
    return [
      h("div", { class: "analysis-controls" }, quantityPick,
        picker("Protocolo", labels.map((l) => [l, l]), st.convLabel, (v) => { st.convLabel = v; draw(); }),
        picker("Eixo x", [["inv", "1/N (com reta ajustada)"], ["n", "N"]], st.xAxis, (v) => { st.xAxis = v; draw(); }),
        picker("Polímero", [["", "todos"], ...data.polymers.map((p) => [p.polymer, p.polymer])], st.convPolymer, (v) => { st.convPolymer = v; draw(); }), variantPicker()),
      wavefunctionNote(data),
      shown.length <= 8 ? legend(series) : null,
      xyChart({ series, lines, xLabel: inv ? "1/N" : "Número de unidades (N)", yLabel: `${q.label} (eV)`,
        xDomain: inv ? [0, Math.max(1.02, ...series.flatMap((sr) => sr.points.map((p) => p.x)))] : undefined,
        ariaLabel: `${q.label} em função de ${inv ? "1/N" : "N"} — ${st.convLabel}, ${shown.length} polímeros` }),
      h("p", { class: "origin-note" }, `Reta ajustada em 1/N só com ${ov.min_points} ou mais tamanhos; o intercepto (1/N = 0) é a extrapolação para a cadeia longa (N → ∞). A faixa compara a reta com todos os tamanhos e a reta sem o menor N, e por isso pede ${ov.min_points + 1} tamanhos: o valor extrapolado depende da forma escolhida, então vale a faixa, não um número só.${shown.some((r) => r.fit) && shown.every((r) => !r.range) ? " Sem a faixa (menos tamanhos que isso), leia N → ∞ como estimativa grosseira." : ""}${lambda ? " λmax entra como energia (eV) porque é a energia que segue 1/N; a coluna em nm é a mesma conta convertida." : ""}`),
      table([{ label: "Polímero", key: "polymer" }, { label: "Pontos", class: "num", render: (r) => r.points.length },
        { label: "N", render: (r) => r.points.map((p) => p.n).join(", ") },
        { label: "N → ∞ (eV)", class: "num", render: (r) => (r.fit ? fmtNumber(r.fit.intercept, 3) : "—") },
        lambda ? { label: "N → ∞ (nm)", class: "num", render: (r) => (r.fit ? nm(r.fit.intercept) : "—") } : null,
        { label: lambda ? "Faixa N → ∞" : "Faixa N → ∞ (eV)", render: rangeText },
        { label: "Inclinação (eV)", class: "num", render: (r) => (r.fit ? fmtNumber(r.fit.slope, 3) : "—") },
        { label: "R²", class: "num", render: (r) => (r.fit ? fmtNumber(r.fit.r2, 4) : "—") },
        { label: "Observação", render: (r) => r.reason || "" }].filter(Boolean), shown, { empty: "Sem pontos para este protocolo." }),
    ];
  }

  async function drawCost() {
    if (!ov.experimental_keys.length) return [h("div", { class: "empty" }, "Para o gráfico de custo × precisão, importe dados experimentais em “Cálculo × experimento”.")];
    const allowed = Object.keys(ov.quantities).filter((q) => withQ(q).length);
    if (!allowed.includes(st.quantity)) st.quantity = allowed[0];
    if (!ov.experimental_keys.includes(st.expKey)) st.expKey = ov.experimental_keys.includes(EXP_DEFAULT[st.quantity]) ? EXP_DEFAULT[st.quantity] : ov.experimental_keys[0];
    const data = await api.get(`${base}/analysis/cost?${query({ quantity: st.quantity, exp_key: st.expKey, n_units: st.n, variant: st.variant , polymers: polyParam()})}`);
    const points = data.rows.filter((r) => r.mae !== null && r.median_walltime_s !== null);
    return [
      h("div", { class: "analysis-controls" },
        picker("Grandeza calculada", allowed.map((v) => [v, ov.quantities[v].label]), st.quantity, (v) => { st.quantity = v; st.expKey = null; draw(); }),
        picker("Medida experimental", ov.experimental_keys.map((k) => [k, EXP_LABEL[k] || k]), st.expKey, (v) => { st.expKey = v; draw(); }), nPicker(), variantPicker()),
      wavefunctionNote(data),
      scaleNote(data),
      xyChart({ logX: true, xLabel: "Tempo de parede mediano (escala log)", yLabel: "MAE contra o experimental (eV)", xTickFormat: (v) => fmtDuration(v), xTicks: TIME_TICKS,
        ariaLabel: `Custo contra precisão de ${points.length} protocolos`,
        series: points.map((r, i) => ({ label: r.label, cls: seriesClass(i), points: [{ x: r.median_walltime_s, y: r.mae, text: r.label, title: `${r.label}: ${fmtDuration(r.median_walltime_s)} · MAE ${fmtNumber(r.mae, 3)} eV` }] })) }),
      h("p", { class: "origin-note" }, "Tempo mediano das execuções deste projeto que têm tempo de parede registrado (lido da saída na importação). MAE só com 3 ou mais polímeros com medida experimental."),
      table([{ label: "Protocolo", key: "label" }, { label: "MAE (eV)", class: "num", render: (r) => (r.mae === null ? "—" : fmtNumber(r.mae, 3)) },
        { label: "Polímeros comparados", class: "num", key: "n" }, { label: "Tempo mediano", class: "num", render: (r) => fmtDuration(r.median_walltime_s) },
        { label: "Execuções com tempo", class: "num", key: "n_timed" }], data.rows, { empty: "Sem protocolos com dado experimental para comparar." }),
    ];
  }

  // E22: quais polímeros entram nos gráficos (vale para todas as análises; a estatística usa os mesmos)
  function polymerFilter() {
    const chosen = new Set(st.polymers || ov.polymers);
    const set = (list) => { st.polymers = list.length === ov.polymers.length ? null : list; draw(); };
    return h("details", { class: "advanced poly-filter", open: !!st.polymers },
      h("summary", {}, `Polímeros no gráfico: ${st.polymers ? `${st.polymers.length} de ${ov.polymers.length}` : `todos (${ov.polymers.length})`}`),
      h("div", { class: "row small", style: { margin: "6px 0" } },
        h("button", { type: "button", class: "ghost small", onclick: () => set([...ov.polymers]) }, "todos"),
        h("button", { type: "button", class: "ghost small", onclick: () => set([]) }, "nenhum")),
      h("div", { class: "col-grid" }, ov.polymers.map((p) => h("label", { class: "row small" },
        h("input", { type: "checkbox", checked: chosen.has(p), onchange: (e) => {
          const next = new Set(chosen); e.target.checked ? next.add(p) : next.delete(p);
          set(ov.polymers.filter((x) => next.has(x)));
        } }), p))));
  }

  async function drawTransitions() {
    if (!ov.polymers.includes(st.polymer)) {  // UX v2: abre no primeiro polímero que tem espectro neste N
      const first = (await spectraOf(withSpectrum(ov.polymers), 1, 25)).parts.find((d) => d.series.length);
      st.polymer = first ? first.polymer : ov.polymers[0];
    }
    const sp = await get(spectraUrl(st.polymer, 25));
    const runs = sp.series.filter((sr) => sr.run_uid);
    const controls = h("div", { class: "analysis-controls" },
      picker("Polímero", ov.polymers.map((p) => [p, p]), st.polymer, (v) => { st.polymer = v; st.trRun = null; draw(); }), nPicker(), variantPicker(),
      runs.length ? picker("Cálculo", runs.map((sr) => [sr.run_uid, sr.label]), st.trRun, (v) => { st.trRun = v; draw(); }) : null,
      picker("Mostrar estados com f ≥", [[0, "todos"], [0.01, "0,01"], [0.1, "0,1"]], st.trMinF ?? 0.01, (v) => { st.trMinF = Number(v); draw(); }));
    if (!runs.length) return [controls, h("div", { class: "empty" }, `Nenhum sTDA ou TD-DFT para ${st.polymer} com N = ${st.n}.`)];
    if (!runs.some((sr) => sr.run_uid === st.trRun)) st.trRun = runs[0].run_uid;
    let data;
    try { data = await api.get(`/api/runs/${st.trRun}/transitions`); }
    catch (err) { return [controls, h("div", { class: "callout warn" }, err.message)]; }
    const minF = st.trMinF ?? 0.01;
    const states = data.states.filter((s) => (s.f ?? 0) >= minF).slice(0, 15);
    const maxF = Math.max(1e-9, ...states.map((s) => s.f ?? 0));
    const row = (s) => {
      const { total, rest, shares } = transitionShares(s.contributions);
      return h("div", { class: "tr-row" },
        h("div", { class: "tr-name" }, h("strong", {}, `S${s.state}`), h("span", { class: "small muted" }, ` ${fmtNumber(s.energy_eV, 2)} eV · ${s.wavelength_nm ? fmtNumber(s.wavelength_nm, 0) : "—"} nm`)),
        h("div", { class: "tr-f", title: `força do oscilador f = ${fmtNumber(s.f ?? 0, 4)}` },
          h("span", { style: { width: `${(100 * (s.f ?? 0)) / maxF}%` } }), h("em", {}, fmtNumber(s.f ?? 0, 3))),
        h("div", { class: "tr-stack", role: "img", title: rest ? `não listado na saída: ${rest}%` : null,
          "aria-label": [...s.contributions.slice(0, 4).map((c, i) => `${c.from} para ${c.to}: ${shares[i]}%`), ...(rest ? [`não listado na saída: ${rest}%`] : [])].join("; ") },
          s.contributions.map((c, i) => h("span", { class: `pc-${pairCategory(c)}`, style: { width: `${(100 * c.weight) / total}%` }, title: `${c.from} → ${c.to}: ${shares[i]}% (orbitais ${c.from_idx} → ${c.to_idx})` }))),
        h("div", { class: "small" }, [...s.contributions.slice(0, 3).map((c, i) => `${c.from}→${c.to} ${shares[i]}%`),
          ...(rest ? [`não listado ${rest}%`] : [])].join(" · ")));
    };
    return [
      controls,
      h("div", { class: "row" }, h("div", { class: "legend" }, [...PAIRS, "outros pares"].map((label, i) => h("span", {}, h("i", { class: `pc-${i}` }), label)),
        h("span", {}, h("i", { class: "pc-rest" }), "não listado na saída")),
        helpTip("Força do oscilador (f): o quanto o estado absorve luz; f perto de zero é um estado escuro, que quase não aparece no espectro. Cada barra colorida mostra de quais pares de orbitais a excitação vem: um estado 90% HOMO→LUMO é uma transição limpa; vários pares indicam um estado misto.", "força do oscilador e contribuições")),
      h("div", { class: "tr-head small muted" }, h("span", {}, "Estado"), h("span", {}, "Força do oscilador"), h("span", {}, "De onde vem a excitação (peso de cada par de orbitais)"), h("span", {})),
      states.length ? states.map(row) : h("div", { class: "empty" }, "Nenhum estado com essa força de oscilador."),
      h("p", { class: "origin-note" }, `${data.note} ${homoText(data)} A barra da força do oscilador é relativa ao estado mais forte mostrado.`),
      dataTable([{ label: "Estado", render: (r) => `S${r.state}` }, { label: "E (eV)", class: "num", render: (r) => fmtNumber(r.energy_eV, 3) },
        { label: "f", class: "num", render: (r) => fmtNumber(r.f ?? 0, 4) }, { label: "Par", render: (r) => `${r.from} → ${r.to}` },
        { label: "Orbitais", render: (r) => `${r.from_idx} → ${r.to_idx}` }, { label: "Peso", class: "num", render: (r) => fmtNumber(r.weight, 3) }],
      data.states.flatMap((s) => s.contributions.map((c) => ({ state: s.state, energy_eV: s.energy_eV, f: s.f, ...c }))), "Maiores contribuições (as que a saída lista)"),
    ];
  }

  function drawExternal() {
    const rows = ext.rows.filter((r) => !st.polymers || st.polymers.includes(r.polymer));
    return [
      chartHead("Outras grandezas", null),
      h("p", { class: "origin-note" }, "Valores calculados fora do PolyCalc e importados como estão, com o arquivo de origem e o SHA-256 de cada um. O PolyCalc não recalcula nem converte estes números."),
      table([{ label: "Grandeza", key: "quantity" }, { label: "Método", key: "method" }, { label: "Polímero", key: "polymer" },
        { label: "Variante", render: (r) => r.variant || "—" }, { label: "N", class: "num", key: "n_units" },
        { label: "Valor", class: "num", render: (r) => fmtNumber(r.value, r.value !== 0 && Math.abs(r.value) < 0.1 ? 4 : 3) },
        { label: "Unidade", key: "unit" }, { label: "Nota", render: (r) => r.note || "" },
        { label: "Origem", render: (r) => h("span", { class: "small mono", title: r.sha256 || "" }, r.source, r.sha256 ? ` · ${r.sha256.slice(0, 8)}…` : "") }],
      rows, { empty: "Sem valores para os polímeros escolhidos." }),
      ext.errors.length ? h("div", { class: "callout warn" }, `Linhas recusadas no arquivo: ${ext.errors.join("; ")}`) : null,
    ];
  }

  const drawers = { external: drawExternal, levels: drawLevels, spectra: drawSpectra, parity: drawParity, experimental: drawExperimental, convergence: drawConvergence, cost: drawCost, transitions: drawTransitions };
  async function draw() {
    // No modo apresentação somem as análises que pedem vários valores experimentais ou tempos (ficam quase vazias).
    const subviews = SUBVIEWS.filter(([id]) => (id !== "external" || ext.rows.length || ext.errors.length)
      && !(presentationMode() && ["parity", "experimental", "cost"].includes(id)));
    mount(nav, subviews.map(([id, label]) => h("button", { type: "button", class: id === st.sub ? "on" : "", "aria-pressed": String(id === st.sub),
      onclick: () => { st.sub = id; draw(); } }, label)));
    try {
      mount(host, h("div", { class: "card stack" }, polymerFilter(), await drawers[st.sub]()));
    } catch (err) {
      mount(host, h("div", { class: "callout fail" }, err.message));
    }
  }
  const mismatch = ov.n_structure_mismatch
    ? h("div", { class: "callout warn", role: "note" },
      h("strong", {}, `${ov.n_structure_mismatch} de ${ov.n_runs} execuções deste projeto têm ressalva de estrutura: `),
      "a geometria calculada não tem a mesma fórmula do oligômero cadastrado (por exemplo, faltam hidrogênios nas pontas da cadeia). ",
      "Os gráficos mostram esses resultados como estão. Antes de tirar conclusões, veja as ressalvas na aba Cálculos.")
    : null;
  // series_ocultas.json só tira séries da tela: o aviso diz quantas e quais (no modo apresentação fica escondido, classe ops).
  const hiddenNote = ov.hidden?.length
    ? h("p", { class: "small muted ops", role: "note" },
      `${ov.hidden.length} série(s) oculta(s) neste estudo pelo arquivo series_ocultas.json: ${ov.hidden.join("; ")}. `,
      "As execuções continuam no banco e na exportação.")
    : null;
  const refusedNote = ov.renames_refused?.length
    ? h("div", { class: "callout warn ops", role: "note" }, `Renomeação recusada em series_ocultas.json (a série fica com o nome original): ${ov.renames_refused.join("; ")}.`)
    : null;
  mount(body, h("div", { class: "stack" }, ANSWER.show ? answerCard({ base, ov, variant: st.variant, onConvergence: () => { st.sub = "convergence"; draw(); nav.scrollIntoView?.({ block: "start" }); } }) : null, coverageStrip(ov), mismatch, hiddenNote, refusedNote, nav, host));
  await draw();
}

// UX v2 (1B): faixa de cobertura no topo: quantos polímeros do projeto terminaram e quem ainda roda (e em quê).
// Um polímero rodando não tem resultado novo no banco até o pacote inteiro terminar; a faixa diz isso.
// Revisão IRIS: pacote pronto (modo pacote) não é "rodando"; polímero sem pipeline e sem resultado é citado (faixa de aviso);
// cada polímero rodando leva as próprias etapas (polímeros com as mesmas etapas ficam juntos).
export function coverageStrip(ov) {
  const status = ov.status || [];
  if (!status.length) return null;
  const has = (x) => ov.polymers.includes(x.polymer);
  const done = status.filter((x) => x.state === "done" || (x.state === "none" && has(x)));
  const running = status.filter((x) => x.state === "running");
  const ready = status.filter((x) => x.state === "ready");
  const failed = status.filter((x) => x.state === "failed");
  const noCalc = status.filter((x) => x.state === "none" && !has(x));
  const names = (xs) => andList(xs.map((x) => x.polymer));
  const byStages = new Map();
  for (const x of running) {
    const stages = x.running.map((r) => `${STAGE_NAME[r.stage] || r.stage}${r.n_units ? `, N = ${r.n_units}${r.pattern ? ` · ${r.pattern}` : ""}` : ""}`).join("; ");
    byStages.set(stages, [...(byStages.get(stages) || []), x]);
  }
  const parts = [`${done.length} de ${status.length} polímeros concluídos`];
  for (const [stages, xs] of byStages) parts.push(`${names(xs)} rodando${stages ? ` (${stages})` : ""}`);
  if (ready.length) parts.push(`${names(ready)}: ${READY_TEXT}`);
  if (failed.length) parts.push(`${names(failed)}: o último pipeline falhou`);
  if (noCalc.length) parts.push(`${names(noCalc)} sem cálculo`);
  const warn = running.length || ready.length || failed.length || noCalc.length;
  return h("div", { class: `coverage-strip${warn ? " partial" : ""}`, role: "status" },
    h("strong", {}, parts[0]), parts.slice(1).map((x) => h("span", {}, ` · ${x}`)),
    running.length ? h("span", { class: "small muted" }, " · resultados novos entram quando o pipeline do polímero termina") : null);
}

// ---------------------------------------------------------------------------
// Benchmark de tempos (página própria)
// ---------------------------------------------------------------------------

const TASK = { sp: "ponto único", opt: "otimização", tddft: "TD-DFT" };
const groupId = (g) => [g.program, g.method, g.basis || "", g.task, g.nprocs ?? ""].join("|");
const groupName = (g) => `${g.program} · ${g.method}${g.basis ? `/${g.basis}` : ""} · ${TASK[g.task] || g.task}${g.nprocs ? ` · ${g.nprocs} núcleos` : ""}`;

export async function viewBenchmark(app) {
  const data = await api.get("/api/timing/summary");
  const st = { selected: null, program: "", task: "" };
  const host = h("div");

  function scanForm() {
    const path = h("input", { id: "bench-root", type: "text", placeholder: "/caminho/para/pasta/de/saídas" });
    const go = h("button", { type: "button", onclick: async () => {
      if (!path.value.trim()) { toast("Informe a pasta com as saídas (.out do ORCA ou do xtb).", "error"); return; }
      go.disabled = true;
      try {
        const { job_uid: uid } = await api.post("/api/timing/scan", { root: path.value.trim() });
        toast("Varredura iniciada. Isto pode levar alguns minutos.");
        const poll = setInterval(async () => {
          const job = await api.get(`/api/jobs/${uid}`);
          if (["completed", "completed_with_warnings", "failed"].includes(job.status)) {
            clearInterval(poll);
            toast(job.status === "failed" ? `Varredura falhou: ${hidePaths(job.message)}` : (job.log[job.log.length - 1] || "Varredura concluída."), job.status === "failed" ? "error" : "info");
            go.disabled = false;
            if (job.status !== "failed") viewBenchmark(app);
          }
        }, 2000);
      } catch (err) { toast(err.message, "error"); go.disabled = false; }
    } }, "Varrer pasta");
    return h("details", { class: "advanced", open: !data.groups.length },
      h("summary", {}, "Acrescentar tempos de uma pasta de saídas"),
      h("p", { class: "small muted" }, "O PolyCalc lê as saídas do ORCA (*.out) e do xtb que terminaram normalmente e guarda programa, método, base, núcleos, número de átomos e tempo de parede. Nada é copiado nem alterado na pasta."),
      h("div", { class: "row nowrap" }, path, go));
  }

  function draw() {
    const groups = data.groups.filter((g) => (!st.program || g.program === st.program) && (!st.task || g.task === st.task));
    if (!st.selected) st.selected = new Set(groups.filter((g) => g.fit && g.fit.usable).sort((a, b) => b.n_samples - a.n_samples).slice(0, 6).map(groupId));
    const chosen = groups.filter((g) => st.selected.has(groupId(g))).slice(0, 6);
    const series = chosen.map((g, i) => ({ label: groupName(g), cls: seriesClass(i),
      points: g.points.map((p) => ({ x: p.n_atoms, y: p.walltime_s, title: `${groupName(g)}${p.label ? ` · ${p.label}` : ""}: ${p.n_atoms} átomos, ${fmtDuration(p.walltime_s)}` })) }));
    const lines = chosen.filter((g) => g.fit && g.fit.usable).map((g) => {
      const f = (n) => Math.exp(g.fit.log_prefactor) * n ** g.fit.exponent;
      return { cls: seriesClass(chosen.indexOf(g)), dashed: true, x1: g.fit.n_atoms_min, y1: f(g.fit.n_atoms_min), x2: g.fit.n_atoms_max, y2: f(g.fit.n_atoms_max),
        title: `${groupName(g)}: t ∝ n^${fmtNumber(g.fit.exponent, 2)} (R² = ${fmtNumber(g.fit.r2, 3)}, ${g.fit.n_samples} amostras)` };
    });
    const programs = [...new Set(data.groups.map((g) => g.program))], tasks = [...new Set(data.groups.map((g) => g.task))];

    const estGroup = h("select", { id: "bench-est-group" }, data.groups.map((g) => h("option", { value: groupId(g) }, groupName(g))));
    const estAtoms = h("input", { id: "bench-est-atoms", type: "number", min: 1, step: 1, value: 150 });
    const estOut = h("div", { role: "status" });
    const estimate = h("button", { type: "button", onclick: async () => {
      const g = data.groups.find((item) => groupId(item) === estGroup.value);
      const out = await api.get(`/api/timing/estimate?${query({ program: g.program, method: g.method, basis: g.basis, task: g.task, nprocs: g.nprocs, n_atoms: estAtoms.value })}`);
      mount(estOut, out.seconds === null
        ? h("div", { class: "callout warn" }, out.reason.charAt(0).toUpperCase() + out.reason.slice(1), ".")
        : h("div", { class: "callout" }, h("strong", {}, `≈ ${fmtDuration(out.seconds)}`), ` (faixa ${fmtDuration(out.low)} – ${fmtDuration(out.high)}) · ${out.n_samples} execuções reais sustentam esta estimativa.`,
          out.extrapolated ? h("div", {}, `Atenção: ${estAtoms.value} átomos está fora da faixa medida (${out.fit.n_atoms_min}–${out.fit.n_atoms_max}); é uma extrapolação.`) : null));
    } }, "Estimar");

    mount(host,
      h("div", { class: "card stack" },
        h("div", { class: "analysis-controls" },
          picker("Programa", [["", "todos"], ...programs.map((p) => [p, p])], st.program, (v) => { st.program = v; st.selected = null; draw(); }),
          picker("Tarefa", [["", "todas"], ...tasks.map((t) => [t, TASK[t] || t])], st.task, (v) => { st.task = v; st.selected = null; draw(); })),
        legend(series),
        xyChart({ series, lines, logX: true, logY: true, xLabel: "Número de átomos (escala log)", yLabel: "Tempo de parede (escala log)",
          xTickFormat: (v) => fmtNumber(v, 0), yTickFormat: (v) => fmtDuration(v), yTicks: TIME_TICKS, padLeft: 78, height: 400,
          ariaLabel: `Tempo de parede contra número de átomos para ${chosen.length} níveis de teoria` }),
        h("p", { class: "origin-note" }, `Cada ponto é um cálculo real que terminou normalmente. A reta tracejada é o ajuste log t = a + b·log n, feito só com ${data.min_samples} ou mais amostras de ${data.min_sizes} tamanhos diferentes. Marque até 6 linhas da tabela para comparar.`)),
      h("div", { class: "card stack" }, h("h2", {}, "Estimar o tempo de um cálculo"),
        h("div", { class: "analysis-controls" },
          h("div", { style: { flex: 2 } }, h("label", { for: "bench-est-group" }, "Nível de teoria e máquina"), estGroup),
          h("div", {}, h("label", { for: "bench-est-atoms" }, "Número de átomos"), estAtoms), estimate),
        estOut),
      h("div", { class: "card stack" }, h("h2", {}, `Níveis de teoria medidos (${data.n_samples} execuções)`),
        table([
          { label: "No gráfico", render: (g) => h("input", { type: "checkbox", checked: st.selected.has(groupId(g)), "aria-label": `Mostrar ${groupName(g)} no gráfico`,
            onchange: (e) => { if (e.target.checked) st.selected.add(groupId(g)); else st.selected.delete(groupId(g)); draw(); } }) },
          { label: "Programa", key: "program" }, { label: "Método", key: "method" }, { label: "Base", render: (g) => g.basis || "—" },
          { label: "Tarefa", render: (g) => TASK[g.task] || g.task }, { label: "Núcleos", class: "num", render: (g) => g.nprocs ?? "—" },
          { label: "Execuções", class: "num", key: "n_samples" },
          { label: "Expoente b", class: "num", render: (g) => (g.fit ? fmtNumber(g.fit.exponent, 2) : "—") },
          { label: "R²", class: "num", render: (g) => (g.fit ? fmtNumber(g.fit.r2, 3) : "—") },
          { label: "Átomos", class: "num", render: (g) => (g.fit ? `${g.fit.n_atoms_min}–${g.fit.n_atoms_max}` : "—") },
          { label: "Tempo mediano", class: "num", render: (g) => fmtDuration(g.median_walltime_s) },
          { label: "Estimativa", render: (g) => (!g.fit ? "sem dados suficientes" : g.fit.usable ? "disponível" : "sem tendência (R² baixo)") },
        ], groups, { empty: "Nenhum tempo registrado ainda." })),
      scanForm());
  }

  mount(app, h("div", { class: "page-head" }, h("div", {}, h("p", { class: "eyebrow" }, "Desempenho computacional"), h("h1", {}, "Benchmark de tempos"),
    h("p", { class: "muted" }, "Tempo de parede real por nível de teoria e tamanho do sistema, e a estimativa que sai desses dados."))), host);
  if (!data.groups.length) mount(host, h("div", { class: "empty" }, "Nenhum tempo registrado ainda. Importe resultados num projeto ou varra uma pasta de saídas."), scanForm());
  else draw();
}
