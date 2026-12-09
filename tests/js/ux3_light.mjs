// UX v3: Fontes de luz. Só dados SINTÉTICOS (curvas gaussianas geradas aqui) e a tabela pública ASTM G173-03 embutida.
// Uso: node ux3_light.mjs <pasta web>  → imprime JSON com as medições que o pytest confere.
import path from "node:path";
import { pathToFileURL } from "node:url";

globalThis.document = { addEventListener() {}, getElementById: () => null };
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false }) };
const web = process.argv[2];
const url = (f) => pathToFileURL(path.join(web, "assets", f)).href;
const M = await import(url("lightmath.js"));
const A = await import(url("am15g.js"));
const { lightModel, lightState, metricsCsv } = await import(url("light.js"));
const { spreadsheetSafe } = await import(url("ui.js"));

const g = (x, mu, sg, a = 1) => a * Math.exp(-0.5 * ((x - mu) / sg) ** 2);
const rows = (f, from = 380, to = 780, step = 2) => { const out = []; for (let x = from; x <= to; x += step) out.push([x, f(x)]); return out; };
const csv = (pts, sep = ",", dec = ".") => pts.map(([x, y]) => `${x}${sep}${String(y).replace(".", dec)}`).join("\n");
const parse = (text, name = "a.csv") => { const r = M.parseSpectra(text, name); return r.error ? { error: r.error } : { n: r.sources.length, names: r.sources.map((s) => s.name), len: r.sources[0].pts.length, first: r.sources[0].pts[0], warnings: r.warnings || [] }; };

const pts = A.am15gPoints();
const am = { n: pts.length, first: pts[0][0], last: pts.at(-1)[0], integral: M.trapz(pts.map((p) => p[0]), pts.map((p) => p[1])),
  peak: Math.max(...pts.map((p) => p[1])), peakAt: pts.find((p) => p[1] === Math.max(...pts.map((q) => q[1])))[0], cite: A.AM15G_CITATION };
const window = M.gridOf([380, 780]);
const amWin = M.trapz(window, M.resample(pts, window).y);

const grid = M.gridOf([380, 780]);
const gauss450 = M.resample(rows((x) => g(x, 450, 10), 380, 780, 1), grid).y;
const m450 = M.metricsOf(grid, gauss450, { cuts: [500, 580] });
const abs450 = M.resample(rows((x) => g(x, 450, 29), 380, 780, 1), grid).y;
const led625 = M.resample(rows((x) => g(x, 625, 9), 380, 780, 1), grid).y;
const metrics = {
  peak: m450.peak, fwhm: m450.fwhm, centroid: m450.centroid, bandSum: m450.bands.reduce((a, b) => a + b, 0), bands: m450.bands,
  overlapSame: M.metricsOf(grid, gauss450, { absY: abs450 }).overlap, overlapFar: M.metricsOf(grid, led625, { absY: abs450 }).overlap,
  empty: M.metricsOf(grid, grid.map(() => 0)).empty === true,
  flatFwhm: M.fwhmOf([1, 2, 3, 4], [1, 1, 1, 1]),
};

const parsing = {
  virgula: parse("nm,I\n" + csv(rows((x) => x / 1000))),
  pontoVirgulaDecimalVirgula: parse("nm;I\n" + csv(rows((x) => x / 1000), ";", ",")),
  tabVariasColunas: parse("lambda\tA\tB\n" + rows((x) => x).map(([x]) => `${x}\t${x / 1000}\t${x / 2000}`).join("\n")),
  espacos: parse(csv(rows((x) => x / 1000), " ", ",")),
  bom: parse("﻿nm,I\n" + csv(rows((x) => x / 1000))),
  comentarios: parse("# fonte sintética\n" + csv(rows((x) => x / 1000))),
  negativos: parse(csv(rows((x) => (x < 420 ? -0.1 : 0.5)))),
  celulaVazia: (() => {
    const lines = ["nm,A,B,C"]; for (let x = 400; x < 600; x += 10) lines.push(x === 500 ? `${x},0.1,,0.3` : `${x},0.1,0.2,0.3`);
    const r = M.parseSpectra(lines.join("\n"), "m.csv");
    return { n: r.sources.length, names: r.sources.map((s) => s.name), lens: r.sources.map((s) => s.pts.length), c500: r.sources[2].pts.find((p) => p[0] === 500)[1], b500: r.sources[1].pts.find((p) => p[0] === 500) || null };
  })(),
  vazio: parse(""),
  curto: parse("1,2\n3,4"),
  micrometros: parse(csv(rows((x) => 1, 0.38, 0.78, 0.01).map(([x, y]) => [x, y]))),
  texto: parse("isto não é um espectro"),
};

// Modelo da tela com 3 fontes sintéticas + AM1.5G
lightState.srcs = M.syntheticExamples().map((s) => ({ ...s, on: true }));
lightState.am = true;
const model = lightModel();
const model2 = (() => { lightState.am = false; lightState.srcs[1].on = false; const m = lightModel(); lightState.am = true; lightState.srcs[1].on = true; return m; })();
lightState.win = [380, 780]; lightState.cuts = [500, 580];
const modelOut = {
  names: model.rows.map((r) => r.name), amFirst: model.rows[0].isAm,
  peaks: model.rows.map((r) => r.m.peak), bandSums: model.rows.map((r) => r.m.bands.reduce((a, b) => a + b, 0)),
  amWindowIrradiance: M.trapz(model.grid, model.rows[0].y), amWindowRef: amWin,
  rowsWithoutAmOrOff: model2.rows.length,
  bands: model.bands,
};
lightState.cuts = [600, 550];
const bad = lightModel();
lightState.cuts = [500, 580]; lightState.win = [200, 780];
const bad2 = lightModel();
lightState.win = [380, 780];
lightState.win = [280, 4000]; lightState.cuts = [500, 580];
const t0 = Date.now(); const wide = lightModel(); const modelMs = Date.now() - t0;
lightState.win = [380, 780];
const settings = { badOrder: bad.problem, outOfAm: bad2.problem, ok: M.checkSettings([380, 780], [500, 580]) };

// Exportação: nomes de fonte inventados que a planilha abriria como fórmula; números, mesmo negativos, ficam iguais.
const fakeTable = { rows: [["Fonte", '=HYPERLINK("x")', "@soma", "-2+3", "  =x", "LED azul"], ["Pico (nm)", "450", "-1,5", "2e-3", "—", "1 ▲ maior"]]
  .map((cells) => ({ cells: cells.map((textContent) => ({ textContent })) })) };
const exportCsv = { csv: metricsCsv(fakeTable), safe: ["-1.5", "+2", "1e-3", "-", "-x", "\rx", "\tx", "=1", "abc", -4, 7].map(spreadsheetSafe) };
console.log(JSON.stringify({ exportCsv, wideRows: wide.rows.length, modelMs, am, amWin, metrics, parsing, modelOut, settings, bands: M.bandsOf([380, 780], [500, 580]) }));
