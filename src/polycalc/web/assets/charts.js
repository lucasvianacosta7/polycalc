// Gráficos em SVG para as análises (E14, AC-14-7). Sem biblioteca: só os tokens do design system (classes
// series-1..6 em styles.css), eixos com rótulo e unidade, <title> em cada marca e aria-label com o resumo.

import { h, s } from "./ui.js";

const N_SERIES = 6;
export const seriesClass = (i) => `series-${(i % N_SERIES) + 1}`;

export function fmtNumber(value, digits = 3) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const abs = Math.abs(value);
  if (abs !== 0 && (abs < 1e-3 || abs >= 1e5)) return value.toExponential(2).replace(".", ",");
  let text = value.toFixed(digits);
  if (text.includes(".")) text = text.replace(/\.?0+$/, "");
  return text.replace(".", ",");
}

export function fmtDuration(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "—";
  if (seconds < 60) return `${fmtNumber(seconds, seconds < 10 ? 1 : 0)} s`;
  const minutes = seconds / 60;
  if (minutes < 60) { const rest = Math.round(seconds % 60); return rest ? `${Math.floor(minutes)} min ${rest} s` : `${Math.floor(minutes)} min`; }
  const hours = minutes / 60;
  if (hours < 48) { const rest = Math.round(minutes % 60); return rest ? `${Math.floor(hours)} h ${rest} min` : `${Math.floor(hours)} h`; }
  return `${fmtNumber(hours / 24, 1)} dias`;
}

function niceTicks(min, max, count = 5) {
  if (min === max) { min -= 1; max += 1; }
  const raw = (max - min) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((v) => v >= raw) || 10 * mag;
  const ticks = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-9; v += step) ticks.push(Number(v.toPrecision(12)));
  return ticks;
}

function logTicks(min, max) {
  const ticks = [];
  for (let e = Math.floor(Math.log10(min)); e <= Math.ceil(Math.log10(max)); e += 1) ticks.push(10 ** e);
  return ticks.filter((t) => t >= min * 0.999 && t <= max * 1.001);
}

function padDomain([lo, hi], log, fraction = 0.06) {
  if (log) return [lo / 1.3, hi * 1.3];
  const span = hi - lo || Math.abs(hi) || 1;
  return [lo - span * fraction, hi + span * fraction];
}

function scale([lo, hi], [a, b], log) {
  if (log) { const l0 = Math.log10(lo), l1 = Math.log10(hi); return (v) => a + ((Math.log10(v) - l0) / (l1 - l0)) * (b - a); }
  return (v) => a + ((v - lo) / (hi - lo)) * (b - a);
}

// Marcas "redondas" para eixos de tempo em escala log (1 s … 10 dias).
export const TIME_TICKS = [0.1, 1, 10, 60, 600, 3600, 36000, 86400, 864000];

export function legend(items) {
  return h("div", { class: "chart-legend" }, items.map((item) => h("span", { class: "chart-legend-item" },
    h("i", { class: `swatch ${item.cls}${item.dashed ? " dashed" : ""}${item.hollow ? " hollow" : ""}`, "aria-hidden": "true" }), item.label)));
}

let clipSeq = 0;
// Gráfico x–y genérico. series: [{label, cls, points:[{x, y, title}], line, markers, dashed}];
// lines: [{cls, x1, y1, x2, y2, dashed, title}] em coordenadas de dado; diagonal: reta y = x.
export function xyChart({ series, lines = [], xLabel, yLabel, logX = false, logY = false, diagonal = false,
  width = 760, height = 360, ariaLabel, xDomain, yDomain, xTickFormat, yTickFormat, xTicks, yTicks, padLeft = 64 }) {
  const pad = { l: padLeft, r: 16, t: 14, b: 46 };
  const all = series.flatMap((sr) => sr.points).filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y)
    && (!logX || p.x > 0) && (!logY || p.y > 0));
  // UX v2: nunca ampliado acima de 1× (no cartão largo o texto de 11 px virava ~17 px); encolhe em tela estreita.
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${width} ${height}`, role: "img", style: `max-width:${width}px`, "aria-label": ariaLabel || "Gráfico" });
  if (!all.length) {
    svg.append(s("text", { x: width / 2, y: height / 2, "text-anchor": "middle" }, "Sem dados para este gráfico."));
    return svg;
  }
  // Sprint leigo R4, item 3: as retas (ex.: ajuste em 1/N até o intercepto) entram no domínio, para não saírem do
  // gráfico; o que ainda passar da área é cortado pelo clipPath.
  const lineYs = lines.flatMap((ln) => [ln.y1, ln.y2]).filter((v) => Number.isFinite(v) && (!logY || v > 0));
  const lineXs = lines.flatMap((ln) => [ln.x1, ln.x2]).filter((v) => Number.isFinite(v) && (!logX || v > 0));
  const xs = [...all.map((p) => p.x), ...lineXs], ys = [...all.map((p) => p.y), ...lineYs];
  let xd = xDomain || [Math.min(...xs), Math.max(...xs)];
  let yd = yDomain || [Math.min(...ys), Math.max(...ys)];
  if (diagonal) { const lo = Math.min(xd[0], yd[0]), hi = Math.max(xd[1], yd[1]); xd = [lo, hi]; yd = [lo, hi]; }
  if (!xDomain) xd = padDomain(xd, logX);
  if (!yDomain) yd = padDomain(yd, logY);
  const X = scale(xd, [pad.l, width - pad.r], logX);
  const Y = scale(yd, [height - pad.b, pad.t], logY);
  const fx = xTickFormat || ((v) => fmtNumber(v, 2));
  const fy = yTickFormat || ((v) => fmtNumber(v, 2));

  const inside = (ticks, [lo, hi]) => ticks.filter((t) => t >= lo && t <= hi);
  // v1.2: micro-ticks secundários (3 px) entre as marcas principais; ponto médio (geométrico em escala log).
  const minorOf = (ticks, log) => ticks.slice(1).map((t, i) => (log ? Math.sqrt(ticks[i] * t) : (ticks[i] + t) / 2));
  const xMajor = xTicks ? inside(xTicks, xd) : logX ? logTicks(...xd) : niceTicks(...xd);
  const yMajor = yTicks ? inside(yTicks, yd) : logY ? logTicks(...yd) : niceTicks(...yd);
  for (const t of xMajor) {
    svg.append(s("line", { class: "grid", x1: X(t), y1: pad.t, x2: X(t), y2: height - pad.b }));
    svg.append(s("text", { x: X(t), y: height - pad.b + 16, "text-anchor": "middle" }, fx(t)));
  }
  for (const t of yMajor) {
    svg.append(s("line", { class: "grid", x1: pad.l, y1: Y(t), x2: width - pad.r, y2: Y(t) }));
    svg.append(s("text", { x: pad.l - 8, y: Y(t) + 4, "text-anchor": "end" }, fy(t)));
  }
  for (const t of minorOf(xMajor, logX)) svg.append(s("line", { class: "tick-minor", x1: X(t), y1: height - pad.b, x2: X(t), y2: height - pad.b + 3 }));
  for (const t of minorOf(yMajor, logY)) svg.append(s("line", { class: "tick-minor", x1: pad.l - 3, y1: Y(t), x2: pad.l, y2: Y(t) }));
  svg.append(s("line", { class: "axis", x1: pad.l, y1: height - pad.b, x2: width - pad.r, y2: height - pad.b }));
  svg.append(s("line", { class: "axis", x1: pad.l, y1: pad.t, x2: pad.l, y2: height - pad.b }));
  svg.append(s("text", { class: "axis-label", x: (pad.l + width - pad.r) / 2, y: height - 8, "text-anchor": "middle" }, xLabel));
  svg.append(s("text", { class: "axis-label", x: 14, y: (pad.t + height - pad.b) / 2, "text-anchor": "middle",
    transform: `rotate(-90 14 ${(pad.t + height - pad.b) / 2})` }, yLabel));

  if (diagonal) {
    svg.append(s("line", { class: "identity", x1: X(xd[0]), y1: Y(xd[0]), x2: X(xd[1]), y2: Y(xd[1]) }, s("title", {}, "y = x")));
  }
  const clipId = `plot-${++clipSeq}`;
  svg.append(s("clipPath", { id: clipId }, s("rect", { x: pad.l, y: pad.t, width: width - pad.l - pad.r, height: height - pad.t - pad.b })));
  for (const ln of lines) {
    svg.append(s("line", { "clip-path": `url(#${clipId})`, class: `line ${ln.cls}${ln.dashed ? " dashed" : ""}`, x1: X(ln.x1), y1: Y(ln.y1), x2: X(ln.x2), y2: Y(ln.y2) },
      ln.title ? s("title", {}, ln.title) : null));
  }
  for (const sr of series) {
    const pts = sr.points.filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y) && (!logX || p.x > 0) && (!logY || p.y > 0));
    if (sr.line && pts.length > 1) {
      const d = pts.map((p, i) => `${i ? "L" : "M"}${X(p.x).toFixed(1)},${Y(p.y).toFixed(1)}`).join("");
      svg.append(s("path", { class: `line ${sr.cls}${sr.dashed ? " dashed" : ""}`, d }, s("title", {}, sr.label)));
    }
    if (sr.markers !== false) {
      for (const p of pts) {
        svg.append(s("circle", { class: `mark ${sr.cls}${sr.hollow ? " hollow" : ""}`, cx: X(p.x), cy: Y(p.y), r: 4 }, s("title", {}, p.title || `${sr.label}: ${fx(p.x)}, ${fy(p.y)}`)));
        if (p.yErr) {
          svg.append(s("line", { class: `errbar ${sr.cls}`, x1: X(p.x), y1: Y(p.y - p.yErr), x2: X(p.x), y2: Y(p.y + p.yErr) }));
        }
        if (p.xErr) {
          svg.append(s("line", { class: `errbar ${sr.cls}`, x1: X(p.x - p.xErr), y1: Y(p.y), x2: X(p.x + p.xErr), y2: Y(p.y) }));
        }
        if (p.text) svg.append(s("text", { class: "point-label", x: X(p.x) + 6, y: Y(p.y) - 6 }, p.text));
      }
    }
  }
  return svg;
}

// Diagrama de níveis (HOMO/LUMO por polímero e por protocolo), como o Energy-Bar dos notebooks.
// data: saída de /analysis/levels; labels: protocolos escolhidos, na ordem das cores.
export function levelDiagram(data, labels, { showExperimental = true } = {}) {
  const polymers = data.polymers;
  const slots = labels.length + (showExperimental ? 1 : 0);
  const slotW = 30, minGap = 22, minWidth = 760, pad = { l: 56, r: 12, t: 16, b: 96 };
  const groupW = slots * slotW;
  const height = 400;
  // UX v2: largura mínima de 760 (o espaço que sobra vai para o intervalo entre polímeros); acima disso, a do
  // conteúdo. Sempre em 1×: nem ampliado no cartão largo nem espremido; em tela estreita, rola em .chart-scroll.
  const n = Math.max(1, polymers.length);
  const groupGap = Math.max(minGap, (minWidth - pad.l - pad.r - n * groupW) / n);
  // Nome na horizontal quando cabe na coluna (12 px ≈ 7,2 px por caractere); senão, inclinado como antes.
  const flat = polymers.every((p) => String(p.polymer).length * 7.2 <= groupW + groupGap - 6);
  if (flat) pad.b = 40;
  const values = [];
  for (const p of polymers) {
    for (const sr of p.series) if (labels.includes(sr.label)) values.push(sr.homo, sr.lumo);
    if (showExperimental) values.push(p.experimental.homo?.mean, p.experimental.lumo?.mean);
  }
  const finite = values.filter((v) => Number.isFinite(v));
  const width = finite.length ? Math.round(pad.l + pad.r + polymers.length * (groupW + groupGap)) : minWidth;
  const svg = s("svg", { class: "chart levels", viewBox: `0 0 ${width} ${height}`, role: "img", style: `min-width:${width}px;max-width:${width}px`,
    "aria-label": `Níveis de energia HOMO e LUMO de ${polymers.length} polímeros, N = ${data.n_units}` });
  if (!finite.length) {
    svg.append(s("text", { x: width / 2, y: height / 2, "text-anchor": "middle" }, "Sem níveis para mostrar com esta seleção."));
    return svg;
  }
  const yd = padDomain([Math.min(...finite), Math.max(...finite)], false, 0.1);
  const Y = scale(yd, [height - pad.b, pad.t], false);
  for (const t of niceTicks(...yd, 6)) {
    svg.append(s("line", { class: "grid", x1: pad.l, y1: Y(t), x2: width - pad.r, y2: Y(t) }));
    svg.append(s("text", { x: pad.l - 8, y: Y(t) + 4, "text-anchor": "end" }, fmtNumber(t, 1)));
  }
  svg.append(s("line", { class: "axis", x1: pad.l, y1: pad.t, x2: pad.l, y2: height - pad.b }));
  svg.append(s("text", { class: "axis-label", x: 14, y: (pad.t + height - pad.b) / 2, "text-anchor": "middle",
    transform: `rotate(-90 14 ${(pad.t + height - pad.b) / 2})` }, "Energia (eV)"));

  const bar = (x, y, cls, title, dashed) => s("line", { class: `level ${cls}${dashed ? " dashed" : ""}`, x1: x + 3, y1: y, x2: x + slotW - 3, y2: y },
    s("title", {}, title));
  polymers.forEach((p, i) => {
    const x0 = pad.l + groupGap / 2 + i * (groupW + groupGap);
    labels.forEach((label, j) => {
      const sr = p.series.find((item) => item.label === label);
      if (!sr) return;
      const x = x0 + j * slotW;
      if (Number.isFinite(sr.homo) && Number.isFinite(sr.lumo)) {
        svg.append(s("line", { class: `gap ${seriesClass(j)}`, x1: x + slotW / 2, y1: Y(sr.homo), x2: x + slotW / 2, y2: Y(sr.lumo) }));
      }
      if (Number.isFinite(sr.homo)) svg.append(bar(x, Y(sr.homo), seriesClass(j), `${p.polymer} · ${label} · HOMO ${fmtNumber(sr.homo, 2)} eV (${sr.origin.homo || ""})`));
      if (Number.isFinite(sr.lumo)) svg.append(bar(x, Y(sr.lumo), seriesClass(j), `${p.polymer} · ${label} · LUMO ${fmtNumber(sr.lumo, 2)} eV (${sr.origin.lumo || ""})`));
    });
    if (showExperimental) {
      const x = x0 + labels.length * slotW, e = p.experimental;
      if (e.homo && e.lumo) svg.append(s("line", { class: "gap experimental", x1: x + slotW / 2, y1: Y(e.homo.mean), x2: x + slotW / 2, y2: Y(e.lumo.mean) }));
      for (const [key, name] of [["homo", "HOMO"], ["lumo", "LUMO"]]) {
        if (e[key]) svg.append(bar(x, Y(e[key].mean), "experimental", `${p.polymer} · Experimental · ${name} ${fmtNumber(e[key].mean, 2)} eV (${e[key].n} medida${e[key].n > 1 ? "s" : ""}${e[key].std !== null ? `, ± ${fmtNumber(e[key].std, 2)}` : ""})`, true));
      }
    }
    const tx = x0 + groupW / 2, ty = height - pad.b + (flat ? 20 : 12);
    svg.append(flat ? s("text", { class: "category", x: tx, y: ty, "text-anchor": "middle" }, p.polymer)
      : s("text", { class: "category", x: tx, y: ty, "text-anchor": "end", transform: `rotate(-50 ${tx} ${ty})` }, p.polymer));
  });
  return svg;
}
