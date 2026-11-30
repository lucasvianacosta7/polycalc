// Visualizador 3D de moléculas (E19): bolas e varetas num <canvas>, sem biblioteca externa, para o PolyCalc
// funcionar offline e no instalador. Arrastar gira, roda do mouse aproxima, teclado (setas, + e −) também.
// As cores dos elementos vêm do tema (--el-C, --el-O…); o arquivo .xyz baixado abre no Avogadro.
import { h, instrumentRuler } from "./ui.js";

const RADIUS = { H: 0.25, C: 0.38, N: 0.37, O: 0.36, F: 0.34, S: 0.48, Cl: 0.46, Br: 0.5, Si: 0.5, Se: 0.5, P: 0.48 };
const KNOWN = ["C", "H", "N", "O", "S", "F", "Cl", "Br", "Si", "Se", "P"];

function rotX(a) { const c = Math.cos(a), s = Math.sin(a); return [[1, 0, 0], [0, c, -s], [0, s, c]]; }
function rotY(a) { const c = Math.cos(a), s = Math.sin(a); return [[c, 0, s], [0, 1, 0], [-s, 0, c]]; }
function mul(a, b) { return a.map((r) => [0, 1, 2].map((j) => r[0] * b[0][j] + r[1] * b[1][j] + r[2] * b[2][j])); }
function apply(m, p) { return [0, 1, 2].map((i) => m[i][0] * p[0] + m[i][1] * p[1] + m[i][2] * p[2]); }

export function molecule3d(geom, { title = "molécula", height = 340, filename = "molecula.xyz" } = {}) {
  const canvas = h("canvas", { class: "mol3d", tabindex: "0", role: "img",
    "aria-label": `Modelo 3D de ${title}: ${geom.formula}. Arraste ou use as setas para girar; + e − aproximam.` });
  const css = getComputedStyle(document.documentElement);
  const color = (el) => css.getPropertyValue(`--el-${KNOWN.includes(el) ? el : "X"}`).trim();
  const bondColor = css.getPropertyValue("--mol-bond").trim();
  const edge = css.getPropertyValue("--mol-edge").trim();
  const n = geom.atoms.length;
  const center = [1, 2, 3].map((k) => geom.atoms.reduce((s, a) => s + a[k], 0) / n);
  const pts = geom.atoms.map((a) => [a[1] - center[0], a[2] - center[1], a[3] - center[2]]);
  const extent = Math.max(1, ...pts.map((p) => Math.hypot(...p)));
  let rot = mul(rotX(-0.35), rotY(0.5));
  let zoom = 1;
  let showH = true;
  let spin = false;

  function draw() {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 600;
    canvas.width = w * dpr; canvas.height = height * dpr; canvas.style.height = `${height}px`;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, height);
    const scale = (Math.min(w, height) / 2 - 16) / (extent + 0.6) * zoom;
    const view = pts.map((p) => apply(rot, p));
    const xy = (p) => [w / 2 + p[0] * scale, height / 2 - p[1] * scale];
    const hidden = (i) => !showH && geom.atoms[i][0] === "H";
    const items = [];
    for (const [i, j] of geom.bonds) if (!hidden(i) && !hidden(j)) items.push({ z: (view[i][2] + view[j][2]) / 2 - 0.01, i, j });
    for (let i = 0; i < n; i++) if (!hidden(i)) items.push({ z: view[i][2], i });
    items.sort((a, b) => a.z - b.z);
    for (const it of items) {
      if (it.j !== undefined) {
        const [x1, y1] = xy(view[it.i]); const [x2, y2] = xy(view[it.j]);
        ctx.strokeStyle = bondColor; ctx.lineWidth = Math.max(2, 0.14 * scale); ctx.lineCap = "round";
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      } else {
        const el = geom.atoms[it.i][0];
        const [x, y] = xy(view[it.i]);
        const r = Math.max(3, (RADIUS[el] || 0.45) * scale);
        ctx.fillStyle = color(el); ctx.strokeStyle = edge; ctx.lineWidth = 1;
        ctx.globalAlpha = 0.75 + 0.25 * Math.max(-1, Math.min(1, view[it.i][2] / extent));  // o que está atrás fica mais apagado
        ctx.beginPath(); ctx.arc(x, y, r, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
        ctx.globalAlpha = 1;
      }
    }
  }

  let drag = null;
  canvas.addEventListener("pointerdown", (e) => { drag = [e.clientX, e.clientY]; canvas.setPointerCapture(e.pointerId); spin = false; });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag) return;
    rot = mul(mul(rotY((e.clientX - drag[0]) * 0.01), rotX((e.clientY - drag[1]) * 0.01)), rot);
    drag = [e.clientX, e.clientY]; draw();
  });
  canvas.addEventListener("pointerup", () => { drag = null; });
  canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoom = Math.min(6, Math.max(0.3, zoom * (e.deltaY < 0 ? 1.1 : 0.9))); draw(); }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: rotY(-0.15), ArrowRight: rotY(0.15), ArrowUp: rotX(-0.15), ArrowDown: rotX(0.15) }[e.key];
    if (step) { rot = mul(step, rot); e.preventDefault(); }
    else if (e.key === "+" || e.key === "=") zoom = Math.min(6, zoom * 1.15);
    else if (e.key === "-") zoom = Math.max(0.3, zoom / 1.15);
    else return;
    draw();
  });
  function tick() { if (!spin || !canvas.isConnected) return; rot = mul(rotY(0.012), rot); draw(); requestAnimationFrame(tick); }

  const download = () => {
    const url = URL.createObjectURL(new Blob([geom.xyz], { type: "chemical/x-xyz" }));
    const a = h("a", { href: url, download: filename }); document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const bar = h("div", { class: "row mol3d-bar small" },
    h("button", { type: "button", class: "ghost small", onclick: () => { spin = !spin; if (spin) tick(); } }, "⟳ girar"),
    h("button", { type: "button", class: "ghost small", onclick: () => { showH = !showH; draw(); } }, "H mostrar/ocultar"),
    h("button", { type: "button", class: "ghost small", onclick: () => { rot = mul(rotX(-0.35), rotY(0.5)); zoom = 1; draw(); } }, "↺ vista inicial"),
    h("span", { class: "spacer" }),
    h("span", { class: "muted" }, `${geom.formula} · ${n} átomos`),
    h("button", { type: "button", class: "secondary small", onclick: download, title: "Abre no Avogadro, no VMD ou em qualquer visualizador" }, "⬇ .xyz"));
  const wrap = h("div", { class: "mol3d-wrap" }, instrumentRuler("3D · XYZ", `${n} átomos`), canvas, bar);
  new ResizeObserver(() => draw()).observe(canvas);
  requestAnimationFrame(draw);
  return wrap;
}
