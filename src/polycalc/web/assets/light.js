// Fontes de luz: compara espectros de LEDs (carregados pelo usuário) com o AM1.5G de referência e, se quiser, com a
// absorção calculada de um polímero de um estudo. Leitura e métricas no navegador (lightmath.js); os arquivos não saem
// daqui. Estado guardado só enquanto a página está aberta (trocar de tela e voltar mantém as fontes).

import { api } from "./api.js";
import { fmtNumber, legend, xyChart } from "./charts.js";
import { AM15G_CITATION, am15gPoints } from "./am15g.js";
import { BAND_NAMES, DEFAULT_CUTS, DEFAULT_WINDOW, bandsOf, checkSettings, fmt1, gridOf, metricsOf, parseSpectra, resample,
  scaleForPlot, syntheticExamples, trapz } from "./lightmath.js";
import { h, helpTip, mount, spreadsheetSafe, toast } from "./ui.js";

const COLORS = 6;
const cls = (i) => `series-${(i % COLORS) + 1}`;
const NORMS = [["peak", "Pico = 1"], ["area", "Área = 1"], ["raw", "Como no arquivo"]];
const AM_POINTS = am15gPoints();
const AM_TOTAL = trapz(AM_POINTS.map((p) => p[0]), AM_POINTS.map((p) => p[1]));   // conferência: ≈ 1000 W m⁻²

// Estado do módulo (vive enquanto a página não é recarregada).
export const lightState = { srcs: [], am: true, norm: "peak", win: [...DEFAULT_WINDOW], cuts: [...DEFAULT_CUTS], abs: null, notice: null, example: false };

export const AM_NAME = "AM1.5G (referência)";
const fmtComma = (v, d) => String(v.toFixed(d)).replace(".", ",");

// Fontes desenháveis, na ordem: AM1.5G (se ligado) e as do usuário marcadas. Cada uma com cor estável.
function activeSources(grid) {
  const out = [];
  if (lightState.am) out.push({ key: "am", name: AM_NAME, isAm: true, ...resample(AM_POINTS, grid), colorIdx: -1 });
  lightState.srcs.forEach((s, i) => { if (s.on) out.push({ key: `s${i}`, name: s.name, isAm: false, ...resample(s.pts, grid), colorIdx: i }); });
  return out;
}

export function lightModel() {   // exportado para teste: tudo o que a tela mostra, sem DOM
  const problem = checkSettings(lightState.win, lightState.cuts);
  if (problem) return { problem };
  const grid = gridOf(lightState.win);
  const srcs = activeSources(grid);
  const absY = lightState.abs ? resample(lightState.abs.pts, grid).y : null;
  const rows = srcs.map((s) => ({ ...s, m: metricsOf(grid, s.y, { cuts: lightState.cuts, absY }) }));
  return { grid, rows, absY, bands: bandsOf(lightState.win, lightState.cuts) };
}

// Tabela de métricas → CSV (";"). Os nomes das fontes vêm dos arquivos do usuário: nada vira fórmula na planilha.
export function metricsCsv(t) {   // exportado para teste
  return [...t.rows].map((r) => [...r.cells].map((c) => `"${spreadsheetSafe(c.textContent.replace(" ▲ maior", "").trim())
    .replace(/"/g, '""')}"`).join(";")).join("\n");
}

export function viewLight(app) {
  const root = h("div", { class: "light" });
  mount(app, root);

  const msgHost = h("div", { role: "status", "aria-live": "polite" });
  const listHost = h("ul", { class: "src-list", "aria-label": "Fontes de luz" });
  const chartHost = h("div");
  const legendHost = h("div");
  const noteHost = h("div");
  const metricsHost = h("div");
  const exportBtn = h("button", { type: "button", class: "secondary", title: "Baixar a tabela de métricas em CSV", onclick: exportCsv }, "Exportar métricas (CSV)");
  let absHost = null;

  async function addFiles(files) {
    const bad = [];
    const warn = [];
    for (const f of files) {
      if (!/\.(csv|txt|tsv|dat)$/i.test(f.name)) { bad.push(`${f.name}: use .csv, .txt ou .tsv`); continue; }
      let res;
      try { res = parseSpectra(await f.text(), f.name); } catch { res = { sources: [], error: "Não consegui abrir o arquivo." }; }
      if (res.error) { bad.push(`${f.name}: ${res.error}`); continue; }
      for (const s of res.sources) lightState.srcs.push({ name: s.name, pts: s.pts, on: true });
      (res.warnings || []).forEach((w) => warn.push(`${f.name}: ${w}`));
    }
    lightState.example = false;
    lightState.notice = bad.length ? { kind: "fail", lines: bad } : warn.length ? { kind: "warn", lines: warn } : null;
    draw();
  }

  function drawList() {
    const items = [h("li", { class: lightState.am ? "" : "off" },
      h("input", { type: "checkbox", checked: lightState.am, "aria-label": `Mostrar ${AM_NAME}`, onchange: (e) => { lightState.am = e.target.checked; draw(); } }),
      h("span", { class: "dot am", "aria-hidden": "true" }),
      h("span", { class: "nm" }, AM_NAME),
      helpTip(`${AM15G_CITATION} Espectro solar padrão de referência; a integral de 280 a 4000 nm confere: ${fmtComma(AM_TOTAL, 1)} W m⁻².`, "AM1.5G"))];
    lightState.srcs.forEach((s, i) => {
      const name = h("input", { type: "text", value: s.name, "aria-label": `Nome da fonte ${i + 1}`,
        onchange: (e) => { s.name = e.target.value.trim() || s.name; draw(); } });
      items.push(h("li", { class: s.on ? "" : "off" },
        h("input", { type: "checkbox", checked: s.on, "aria-label": `Mostrar ${s.name}`, onchange: (e) => { s.on = e.target.checked; draw(); } }),
        h("span", { class: `dot ${cls(i)}`, "aria-hidden": "true" }), name,
        h("button", { type: "button", class: "ghost icon", "aria-label": `Remover ${s.name}`, title: "Remover",
          onclick: () => { lightState.srcs.splice(i, 1); draw(); } }, "✕")));
    });
    mount(listHost, items);
  }

  function drawMsg() {
    const n = lightState.notice;
    mount(msgHost, n ? h("div", { class: `callout ${n.kind} small`, role: n.kind === "fail" ? "alert" : "note", style: { marginTop: "10px" } },
      h("strong", {}, n.kind === "fail" ? "Não consegui ler:" : "Aviso:"), h("ul", {}, n.lines.map((t) => h("li", {}, t)))) : null);
  }

  function drawChart(model) {
    const { grid, rows } = model;
    if (!rows.length) {
      mount(chartHost, h("div", { class: "empty" }, h("p", {}, h("strong", {}, "Nenhuma fonte ligada")),
        h("p", { class: "small" }, "Carregue espectros de LEDs ou ligue o AM1.5G para ver as curvas.")));
      mount(legendHost); mount(noteHost);
      return;
    }
    // Cada série é escalada uma vez só (antes, a cada ponto: redesenho quadrático, ~1 s na janela 280–4000 nm).
    const series = rows.map((r) => {
      const ys = scaleForPlot(grid, r.y, lightState.norm);
      return { label: r.name, cls: r.isAm ? "experimental" : cls(r.colorIdx), line: true, markers: false, dashed: r.isAm,
        points: grid.map((x, k) => ({ x, y: ys[k] })) };
    });
    if (lightState.abs && model.absY) {
      const absTop = Math.max(...model.absY) || 1;
      let top = 1;
      if (lightState.norm === "raw") { top = 0; for (const sr of series) for (const p of sr.points) if (p.y > top) top = p.y; }
      series.push({ label: `Absorção: ${lightState.abs.name}`, cls: "absorb", line: true, markers: false, dashed: false,
        points: grid.map((x, k) => ({ x, y: (model.absY[k] / absTop) * top })) });
    }
    const yLabel = lightState.norm === "peak" ? "Intensidade (pico = 1)" : lightState.norm === "area" ? "Intensidade (área = 1)" : "Intensidade (unidade do arquivo)";
    mount(chartHost, xyChart({ series, width: 960, xLabel: "Comprimento de onda (nm)", yLabel, xDomain: [grid[0], grid.at(-1)],
      ariaLabel: `Espectros de ${rows.length} fonte(s) de luz entre ${grid[0]} e ${grid.at(-1)} nm: ${rows.map((r) => r.name).join("; ")}`,
      xTickFormat: (v) => String(Math.round(v)), yTickFormat: (v) => fmtNumber(v, 3), yTicks: lightState.norm === "peak" ? [0, 0.25, 0.5, 0.75, 1] : undefined }));
    mount(legendHost, legend(series.map((sr) => ({ label: sr.label, cls: sr.cls, dashed: sr.dashed }))));
    const cut = rows.filter((r) => r.covered < 0.98 && !r.isAm).map((r) => `${r.name} cobre ${Math.round(100 * r.covered)} % da janela`);
    mount(noteHost,
      lightState.srcs.length ? null : h("p", { class: "small muted" }, "Só o AM1.5G por enquanto. Carregue espectros de LEDs (ou use os exemplos) para compará-los com ele."),
      lightState.norm === "raw" && lightState.am && lightState.srcs.some((s) => s.on)
        ? h("div", { class: "callout small", role: "note" }, "“Como no arquivo”: cada curva fica na unidade do próprio arquivo e o AM1.5G em W m⁻² nm⁻¹; as escalas não são comparáveis. Use “Pico = 1” para comparar a forma.") : null,
      cut.length ? h("div", { class: "callout warn small", role: "note" }, `Fora da cobertura do arquivo vale 0: ${cut.join("; ")}.`) : null);
  }

  function metricsTable(model) {
    const { rows, bands } = model;
    if (!rows.length) { mount(metricsHost); return; }
    const head = h("tr", {}, h("th", { scope: "col" }, "Métrica"), rows.map((r) => h("th", { scope: "col" },
      h("span", { class: `dot ${r.isAm ? "am" : cls(r.colorIdx)}`, "aria-hidden": "true" }), r.name)));
    const row = (label, fn, { best = false, unit = "" } = {}) => {
      const vals = rows.map((r) => (r.m.empty ? null : fn(r.m, r)));
      const top = best ? Math.max(...vals.filter((v) => v !== null && v !== undefined)) : null;
      return h("tr", {}, h("th", { scope: "row" }, label), vals.map((v) => h("td", { class: best && rows.length > 1 && v === top ? "best" : "" },
        v === null || v === undefined ? "—" : `${fmt1(v)}${unit}`, best && rows.length > 1 && v === top ? h("span", { class: "best-tag" }, " ▲ maior") : null)));
    };
    const group = (t) => h("tr", { class: "grp" }, h("th", { scope: "colgroup", colspan: rows.length + 1 }, t));
    const body = [row("Pico (nm)", (m) => m.peak), row("Largura a meia altura (nm)", (m) => m.fwhm), row("Centroide (nm)", (m) => m.centroid),
      group("Energia por faixa (% da área na janela)"),
      ...bands.map(([a, b], i) => row(`${BAND_NAMES[i]} (${a}–${b} nm)`, (m) => m.bands[i])),
      ...(lightState.abs ? [group(`Sobreposição com a absorção de ${lightState.abs.name}`), row("Emissão sob a absorção (%)", (m) => m.overlap, { best: true })] : []),
      ...(lightState.am ? [h("tr", {}, h("th", { scope: "row" }, "Irradiância na janela (W m⁻²)"), rows.map((r) => {
        if (!r.isAm) return h("td", {}, "—");
        return h("td", {}, fmt1(trapz(model.grid, r.y), 1));
      }))] : [])];
    mount(metricsHost, h("div", { class: "metrics-wrap" }, h("table", { class: "metrics", id: "light-metrics" }, h("caption", { class: "sr-only" }, "Métricas por fonte de luz"),
      h("thead", {}, head), h("tbody", {}, body))));
  }

  function exportCsv() {
    const t = document.getElementById("light-metrics");
    if (!t) { toast("Nada para exportar ainda."); return; }
    const csv = metricsCsv(t);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" }));
    a.download = "metricas-fontes-de-luz.csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  function draw() {
    drawList();
    drawMsg();
    const model = lightModel();
    exportBtn.disabled = !!model.problem || !model.rows?.length;
    if (model.problem) {
      mount(chartHost, h("div", { class: "callout fail", role: "alert" }, model.problem));
      mount(legendHost); mount(noteHost); mount(metricsHost);
      return;
    }
    drawChart(model);
    metricsTable(model);
  }

  // ---- janela e faixas (recolhidas) ----
  function settings() {
    const field = (id, label, value, set) => h("div", { class: "fld" }, h("label", { for: id }, label),
      h("input", { id, type: "number", step: 1, value, onchange: (e) => { set(Math.round(Number(e.target.value))); draw(); } }));
    return h("details", { class: "more" }, h("summary", {}, "Janela e faixas"),
      h("div", { class: "field-row" },
        field("lz-w0", "Início da janela (nm)", lightState.win[0], (v) => { lightState.win[0] = v; }),
        field("lz-c1", "Fim do azul / início do verde (nm)", lightState.cuts[0], (v) => { lightState.cuts[0] = v; }),
        field("lz-c2", "Fim do verde / início do vermelho (nm)", lightState.cuts[1], (v) => { lightState.cuts[1] = v; }),
        field("lz-w1", "Fim da janela (nm)", lightState.win[1], (v) => { lightState.win[1] = v; })),
      h("button", { type: "button", class: "tertiary small", onclick: () => { lightState.win = [...DEFAULT_WINDOW]; lightState.cuts = [...DEFAULT_CUTS]; viewLight(app); } }, "Restaurar padrão (380–780 nm)"));
  }

  // ---- sobreposição com a absorção de um polímero (opcional) ----
  const A = { projects: null, uid: "", ov: null, polymer: "", n: "", labels: [], label: "", busy: false, err: "" };
  async function loadProjects() {
    try { A.projects = await api.get("/api/projects"); } catch (e) { A.err = e.message; }
    drawAbs();
  }
  async function pickProject(uid) {
    Object.assign(A, { uid, ov: null, polymer: "", n: "", labels: [], label: "", err: "" });
    if (uid) {
      try {
        A.ov = await api.get(`/api/projects/${uid}/analysis/overview`);
        const withSpec = (A.ov.polymers || []).filter((p) => !A.ov.coverage || Object.values(A.ov.coverage).some((c) => (c.spectra_polymers || []).includes(p)));
        A.polys = withSpec;
        A.polymer = withSpec[0] || "";
        A.n = String((A.ov.default_n ?? (A.ov.n_units || [])[0]) ?? "");
      } catch (e) { A.err = e.message; }
    }
    await fetchSpectra();
  }
  async function fetchSpectra() {
    A.labels = []; A.label = "";
    if (A.uid && A.polymer && A.n) {
      A.busy = true; drawAbs();
      try {
        const q = new URLSearchParams({ polymer: A.polymer, n_units: A.n, fwhm_nm: "25", window_min_nm: "250", window_max_nm: "1200" });
        const data = await api.get(`/api/projects/${A.uid}/analysis/spectra?${q}`);
        A.labels = (data.series || []).filter((s) => (s.intensity || []).some((v) => v > 0));
        A.label = A.labels[0]?.label || "";
        A.err = A.labels.length ? "" : "Este polímero não tem espectro calculado (sTDA ou TD-DFT) com esse N.";
      } catch (e) { A.err = e.message; }
      A.busy = false;
    }
    drawAbs();
  }
  function applyAbs() {
    const sr = A.labels.find((s) => s.label === A.label);
    lightState.abs = sr ? { name: `${A.polymer} · ${sr.label}`, pts: sr.wavelength_nm.map((x, i) => [x, sr.intensity[i]]) } : null;
    draw(); drawAbs();
  }
  function drawAbs() {
    const sel = (id, label, opts, value, onchange) => h("div", { class: "fld" }, h("label", { for: id }, label),
      h("select", { id, onchange: (e) => onchange(e.target.value) }, opts.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value) }, t))));
    mount(absHost,
      h("p", { class: "small muted" }, "Opcional: mostra quanto da emissão de cada fonte cai sob a absorção calculada de um polímero (curva alargada, só para visualização)."),
      A.projects === null ? h("p", { class: "small muted" }, "Carregando estudos…") : h("div", { class: "field-row" },
        sel("lz-proj", "Estudo", [["", "— nenhum —"], ...A.projects.map((p) => [p.uid, p.name])], A.uid, pickProject),
        A.ov ? sel("lz-poly", "Polímero", (A.polys || []).map((p) => [p, p]), A.polymer, (v) => { A.polymer = v; fetchSpectra(); }) : null,
        A.ov ? sel("lz-n", "N (unidades)", (A.ov.n_units || []).map((n) => [n, `N = ${n}`]), A.n, (v) => { A.n = v; fetchSpectra(); }) : null,
        A.labels.length ? sel("lz-lab", "Nível de cálculo", A.labels.map((s) => [s.label, s.label]), A.label, (v) => { A.label = v; }) : null),
      A.busy ? h("p", { class: "small muted", role: "status" }, "Lendo o espectro…") : null,
      A.err ? h("div", { class: "callout warn small", role: "note" }, A.err) : null,
      h("div", { class: "row" },
        h("button", { type: "button", disabled: !A.labels.length, onclick: applyAbs }, "Usar esta absorção"),
        lightState.abs ? h("button", { type: "button", class: "tertiary", onclick: () => { lightState.abs = null; draw(); drawAbs(); } }, `Remover (${lightState.abs.name})`) : null));
  }

  absHost = h("div", { class: "stack" });
  const absDetails = h("details", { class: "more" }, h("summary", {}, "Sobrepor à absorção de um polímero"), absHost);
  absDetails.addEventListener("toggle", () => { if (absDetails.open && A.projects === null) loadProjects(); });
  drawAbs();

  const fileInput = h("input", { type: "file", id: "lz-file", accept: ".csv,.txt,.tsv,.dat", multiple: true, class: "sr-only",
    onchange: (e) => { addFiles([...e.target.files]); e.target.value = ""; } });
  const drop = h("label", { class: "drop", for: "lz-file" },
    h("strong", {}, "Carregar espectros"), h("span", { class: "small muted" }, "CSV ou TXT: nm e intensidade"),
    h("span", { class: "button secondary", "aria-hidden": "true" }, "Escolher arquivos"), fileInput);
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); });
  drop.addEventListener("drop", (e) => addFiles([...(e.dataTransfer?.files || [])]));
  fileInput.addEventListener("focus", () => drop.classList.add("focus"));
  fileInput.addEventListener("blur", () => drop.classList.remove("focus"));

  const normSeg = h("div", { class: "seg small", role: "group", "aria-label": "Escala das curvas" });
  const drawNorm = () => mount(normSeg, NORMS.map(([id, label]) => h("button", { type: "button", class: id === lightState.norm ? "on" : "", "aria-pressed": String(id === lightState.norm),
    onclick: () => { lightState.norm = id; drawNorm(); draw(); } }, label)));
  drawNorm();

  mount(root,
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Fontes de luz")), exportBtn),
    h("div", { class: "led-grid" },
      h("section", { class: "card", "aria-labelledby": "lz-h-src" },
        h("h2", { id: "lz-h-src" }, "Espectros"), drop, msgHost, listHost,
        h("div", { class: "row", style: { marginTop: "10px" } },
          h("button", { type: "button", class: "tertiary small", onclick: () => { lightState.srcs = lightState.srcs.filter((s) => !s.example).concat(syntheticExamples().map((s) => ({ ...s, on: true, example: true }))); lightState.notice = null; draw(); } }, "Usar 3 exemplos sintéticos")),
        h("p", { class: "small muted", style: { margin: "10px 0 0" } }, "Os arquivos ficam só neste navegador.")),
      h("div", { class: "stack" },
        h("section", { class: "card", "aria-labelledby": "lz-h-chart" },
          h("div", { class: "chart-head" }, h("h2", { id: "lz-h-chart" }, "Comparação"),
            h("div", { class: "tg" }, h("span", {}, "Escala"), normSeg)),
          chartHost, legendHost, noteHost),
        h("section", { class: "card", "aria-labelledby": "lz-h-met" },
          h("div", { class: "chart-head" }, h("h2", { id: "lz-h-met" }, "Métricas por fonte"),
            helpTip("Pico: λ do maior valor. Largura: largura a meia altura do pico. Centroide: média dos λ ponderada pela intensidade. "
              + "Energia por faixa: parte da área da janela em cada faixa (soma 100 %). Sobreposição: fração da emissão sob a absorção escolhida, "
              + "com a absorção normalizada ao pico (0–1). Tudo na janela escolhida, com grade de 1 nm.", "como cada número é calculado")),
          metricsHost, settings(), absDetails))));
  draw();
}
