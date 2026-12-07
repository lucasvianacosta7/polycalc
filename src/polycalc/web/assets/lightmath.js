// Fontes de luz: leitura de espectros e métricas, sem DOM (testável em Node). Tudo é calculado no navegador a partir do
// arquivo do usuário; nada é enviado ao servidor.
//
// Definições (as mesmas que a tela mostra em "como cada número é calculado"):
//  - grade comum de 1 nm na janela; o espectro é interpolado linearmente e vale 0 fora do que o arquivo cobre;
//  - pico: λ do maior valor; largura: largura a meia altura do pico (cruzamentos interpolados);
//  - centroide: ∫λ·E dλ / ∫E dλ; energia por faixa: ∫ da faixa / ∫ da janela (100 % no total);
//  - sobreposição: ∫E·A dλ / ∫E dλ, com A = absorção normalizada ao pico (0–1) na mesma janela.

export const DEFAULT_WINDOW = [380, 780];
export const DEFAULT_CUTS = [500, 580];
export const BAND_NAMES = ["Azul", "Verde", "Vermelho"];

const num = (t) => {
  const v = Number(String(t).trim().replace(",", "."));
  return String(t).trim() !== "" && Number.isFinite(v) ? v : NaN;
};

// Lê CSV/TXT/TSV: 1ª coluna = comprimento de onda (nm); cada outra coluna numérica vira uma fonte.
// Aceita vírgula decimal, separador ; tab, vírgula ou espaço, cabeçalho com nomes e linhas de comentário (#).
export function parseSpectra(text, fileName = "fonte") {
  const lines = String(text).replace(/^﻿/, "").split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith("#"));
  if (!lines.length) return { sources: [], error: "O arquivo está vazio." };
  const sample = lines.slice(0, 20).join("\n");
  // Separador: ";" > tab > espaços entre números ("450,0 0,5") > vírgula. Vírgula decimal só vale com os três primeiros.
  const delim = sample.includes(";") ? ";" : sample.includes("\t") ? "\t" : /\d[ \t]+[-+\d.]/.test(sample) ? " " : ",";
  const split = (l) => (delim === " " ? l.split(/\s+/) : l.split(delim)).map((t) => t.trim());
  const rows = lines.map(split);
  let header = null;
  const body = [];
  for (const r of rows) {
    const vals = r.map(num);
    const numeric = vals.filter((v) => Number.isFinite(v)).length;
    // Célula vazia fica como NaN NA POSIÇÃO (não some): as colunas seguintes não se deslocam.
    if (numeric >= 2 && numeric >= r.filter((t) => t !== "").length) body.push(vals);
    else if (!body.length && !header) header = r;
  }
  if (body.length < 10) return { sources: [], error: "Preciso de ao menos 10 linhas numéricas com duas colunas: comprimento de onda (nm) e intensidade." };
  const ncol = Math.max(header ? header.length : 0, ...body.map((r) => r.length));
  if (ncol < 2) return { sources: [], error: "Cada linha precisa de comprimento de onda e intensidade." };
  const base = String(fileName).replace(/\.[^.]+$/, "") || "fonte";
  const sources = [];
  const warnings = [];
  for (let c = 1; c < ncol; c += 1) {
    let pts = body.map((r) => [r[0], r[c]]).filter(([x, y]) => Number.isFinite(x) && Number.isFinite(y)).sort((a, b) => a[0] - b[0]);
    const dedup = [];
    for (const p of pts) { if (dedup.length && dedup.at(-1)[0] === p[0]) dedup[dedup.length - 1] = p; else dedup.push(p); }
    pts = dedup;
    if (pts.length < 10) continue;
    const lo = pts[0][0], hi = pts.at(-1)[0];
    if (hi < 100 || lo < 50 || hi > 20000) {
      return { sources: [], error: `Comprimentos de onda de ${+lo.toPrecision(4)} a ${+hi.toPrecision(4)}: esperava nanômetros (por exemplo, 380 a 780).` };
    }
    const neg = pts.filter((p) => p[1] < 0).length;
    if (neg) { pts = pts.map(([x, y]) => [x, Math.max(0, y)]); warnings.push(`${neg} valor(es) negativo(s) tratados como 0`); }
    const colName = header && header[c] ? header[c] : "";
    const name = ncol > 2 ? (colName || `${base} ${c}`) : base;
    sources.push({ name, pts });
  }
  if (!sources.length) return { sources: [], error: "Não encontrei uma coluna de intensidade válida." };
  return { sources, warnings };
}

export function gridOf([w0, w1]) {
  const n = Math.max(2, Math.round(w1 - w0) + 1);
  return Array.from({ length: n }, (_, i) => w0 + (i * (w1 - w0)) / (n - 1));
}

// Interpolação linear na grade; 0 fora do intervalo do arquivo. covered = fração da grade que o arquivo cobre.
export function resample(pts, grid) {
  const lo = pts[0][0], hi = pts.at(-1)[0];
  const y = new Array(grid.length);
  let j = 0, inside = 0;
  for (let i = 0; i < grid.length; i += 1) {
    const x = grid[i];
    if (x < lo || x > hi) { y[i] = 0; continue; }
    inside += 1;
    while (j < pts.length - 2 && pts[j + 1][0] < x) j += 1;
    const [x0, y0] = pts[j], [x1, y1] = pts[j + 1];
    y[i] = x1 === x0 ? y0 : y0 + ((y1 - y0) * (x - x0)) / (x1 - x0);
  }
  return { y, covered: inside / grid.length };
}

export function trapz(x, y, from = 0, to = x.length - 1) {
  let s = 0;
  for (let i = from + 1; i <= to; i += 1) s += ((x[i] - x[i - 1]) * (y[i] + y[i - 1])) / 2;
  return s;
}

// Largura a meia altura em torno do maior pico; null se a curva não desce à metade em algum dos lados.
export function fwhmOf(x, y) {
  let k = 0;
  for (let i = 1; i < y.length; i += 1) if (y[i] > y[k]) k = i;
  const half = y[k] / 2;
  if (!(half > 0)) return null;
  let l = k;
  while (l > 0 && y[l] > half) l -= 1;
  let r = k;
  while (r < y.length - 1 && y[r] > half) r += 1;
  if (y[l] > half || y[r] > half) return null;
  const xl = x[l] + ((half - y[l]) * (x[l + 1] - x[l])) / (y[l + 1] - y[l] || 1);
  const xr = x[r - 1] + ((half - y[r - 1]) * (x[r] - x[r - 1])) / (y[r] - y[r - 1] || 1);
  return xr - xl;
}

// Faixas contíguas a partir da janela e dos dois cortes: [[w0,c1],[c1,c2],[c2,w1]].
export function bandsOf(win, cuts) { return [[win[0], cuts[0]], [cuts[0], cuts[1]], [cuts[1], win[1]]]; }

// Valida janela e cortes; devolve texto de erro ou null.
export function checkSettings(win, cuts) {
  const all = [win[0], ...cuts, win[1]];
  if (!all.every(Number.isFinite)) return "Use só números nas faixas.";
  if (win[0] < 280 || win[1] > 4000) return "A janela vai de 280 a 4000 nm (o intervalo do AM1.5G).";
  if (!(win[0] < cuts[0] && cuts[0] < cuts[1] && cuts[1] < win[1])) return "As faixas precisam estar em ordem: início < corte do azul < corte do verde < fim.";
  return null;
}

// y já na grade. absY: absorção na mesma grade (ou null). Devolve as métricas de uma fonte.
export function metricsOf(grid, y, { cuts = DEFAULT_CUTS, absY = null } = {}) {
  const total = trapz(grid, y);
  if (!(total > 0)) return { empty: true };
  let k = 0;
  for (let i = 1; i < y.length; i += 1) if (y[i] > y[k]) k = i;
  const centroid = trapz(grid, y.map((v, i) => v * grid[i])) / total;
  const edges = [grid[0], cuts[0], cuts[1], grid.at(-1)];
  const bands = [0, 1, 2].map((b) => {
    const from = grid.findIndex((g) => g >= edges[b]);
    let to = grid.length - 1;
    for (let i = grid.length - 1; i >= 0; i -= 1) if (grid[i] <= edges[b + 1]) { to = i; break; }
    return (100 * trapz(grid, y, from, to)) / total;
  });
  let overlap = null;
  if (absY) {
    const top = Math.max(...absY);
    if (top > 0) overlap = (100 * trapz(grid, y.map((v, i) => v * (absY[i] / top)))) / total;
  }
  return { peak: grid[k], fwhm: fwhmOf(grid, y), centroid, bands, overlap, area: total };
}

// Valor normalizado só para desenhar: "peak" (pico = 1), "area" (área = 1 na janela) ou "raw" (como no arquivo).
export function scaleForPlot(grid, y, mode) {
  if (mode === "raw") return y;
  const k = mode === "area" ? trapz(grid, y) : Math.max(...y);
  return k > 0 ? y.map((v) => v / k) : y;
}

// Fontes de exemplo SINTÉTICAS (curvas gaussianas inventadas; não são medidas de nada), só para ver a tela funcionar.
export function syntheticExamples() {
  const g = (x, mu, sg, a = 1) => a * Math.exp(-0.5 * ((x - mu) / sg) ** 2);
  const xs = Array.from({ length: 401 }, (_, i) => 380 + i);
  const mk = (name, f) => ({ name, pts: xs.map((x) => [x, f(x)]) });
  return [
    mk("Exemplo 1 (pico em 450 nm)", (x) => g(x, 450, 10) + g(x, 560, 55, 0.6)),
    mk("Exemplo 2 (pico em 625 nm)", (x) => g(x, 625, 9)),
    mk("Exemplo 3 (pico em 520 nm)", (x) => g(x, 520, 16)),
  ];
}

// "1.234,5" não existe aqui: formato pt-BR com uma casa (ou duas) e vírgula decimal.
export const fmt1 = (v, d = 1) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(d).replace(".", ","));
