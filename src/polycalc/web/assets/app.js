// PolyCalc — interface web (sem etapa de build).
import { api } from "./api.js";
import { renderSessionMenu, renderSignIn, session } from "./session.js";
import { strongestState, tabAnalysis, viewBenchmark } from "./analysis.js";
import { diagnosisSection } from "./diagnosis.js";
import { lastSendState, liveSends, sendOutcome, sendStatusLabel, sendUnconfirmed } from "./states.js";
import { tabTracking } from "./tracking.js";
import { updatesCard } from "./updates.js";
import { viewLight } from "./light.js";
import { keepFocus, liveSendsBlock, manualsCard, showPipeline, viewEnvironment, viewInstall, viewPipeline } from "./pipeline.js";
import {
  logViewer, presentationMode,
  badge, closeModal, debounce, fmt, fmtDate, h, helpTip, hideJson, hidePaths, legend, moleculeViewer, mount, openModal, parseNList,
  spectrumChart, table, toast,
} from "./ui.js";

const app = document.getElementById("app");
const OS_LABEL = { windows: "Windows", macos: "macOS", linux: "Linux" };
const state = { health: null, modules: [], pollers: new Set() };
const PRESENTATION = presentationMode();
if (PRESENTATION) {
  document.documentElement.classList.add("apresentacao");
  // Indicador fixo: o modo fica guardado no navegador, então a saída precisa estar sempre à vista.
  const exit = h("a", { href: `${location.pathname}?apresentacao=0${location.hash}` }, "Sair");
  document.querySelector(".topbar-right")?.prepend(h("span", { class: "presentation-flag", role: "status" }, "Modo apresentação · ", exit));
}

// ---------------------------------------------------------------------------
// Tema, cabeçalho e roteamento
// ---------------------------------------------------------------------------

// Tema: o padrão é sempre o claro (pedido do mantenedor); o escuro só com o botão "Tema escuro", lembrado neste navegador.
function applyTheme(theme) {
  const dark = theme === "dark";
  if (dark) document.documentElement.dataset.theme = "dark";
  else delete document.documentElement.dataset.theme;
  document.getElementById("theme")?.setAttribute("aria-pressed", String(dark));
}
(() => {
  let saved = null;
  try { saved = localStorage.getItem("polycalc-theme"); } catch { /* sem storage */ }
  applyTheme(saved === "dark" ? "dark" : "light");
  document.getElementById("theme").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem("polycalc-theme", next); } catch { /* ignore */ }
  });
})();

// Sidebar recolhível abaixo de 1280 px (design system, p. 4): o botão Menu abre um drawer; Esc ou clique fora fecha.
function setNavOpen(open) {
  const shell = document.getElementById("shell");
  const toggle = document.getElementById("menu-toggle");
  if (!shell || !toggle) return;
  const wasOpen = shell.classList.contains("nav-open");
  shell.classList.toggle("nav-open", open);
  toggle.setAttribute("aria-expanded", String(open));
  if (open) document.querySelector(".sidenav a")?.focus();
  else if (wasOpen) toggle.focus();
}
document.getElementById("menu-toggle")?.addEventListener("click", () =>
  setNavOpen(!document.getElementById("shell").classList.contains("nav-open")));
document.getElementById("sidebar-backdrop")?.addEventListener("click", () => setNavOpen(false));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.getElementById("shell")?.classList.contains("nav-open")) setNavOpen(false);
});

function crumbs(...items) {
  const nav = document.getElementById("crumbs");
  nav.replaceChildren();
  items.forEach((item, i) => {
    if (i) nav.append(h("span", { class: "sep" }, "/"));
    nav.append(item.href ? h("a", { href: item.href }, item.label) : h("span", {}, item.label));
  });
}

function stopPollers() {
  for (const id of state.pollers) clearInterval(id);
  state.pollers.clear();
}

const ADVANCED_SECTIONS = new Set(["bench", "env", "install", "manuals", "diagnosis", "ai", "updates"]);
const DIAG_STATUSES = ["failed", "completed_with_warnings"];

export function navSectionFor(hash) {
  if (hash.startsWith("#/light")) return "light";
  if (hash.startsWith("#/benchmark")) return "bench";
  if (hash.startsWith("#/env")) return "env";
  if (hash.startsWith("#/install")) return "install";
  if (hash.startsWith("#/manuals")) return "manuals";
  if (hash.startsWith("#/diagnosis")) return "diagnosis";
  if (hash.startsWith("#/ai")) return "ai";
  if (hash.startsWith("#/updates")) return "updates";
  return "studies";
}

const routes = [
  [/^#?\/?$/, () => { if (PRESENTATION) { location.hash = "#/projects"; return; } crumbs({ label: "Estudos", href: "#/projects" }, { label: "Novo cálculo" }); return viewPipeline(app, state); }],
  [/^#\/(?:projects|studies)$/, viewProjects],
  [/^#\/env$/, async () => { crumbs({ label: "Avançado" }, { label: "Ambiente" }); await viewEnvironment(app); app.append(updatesCard()); }],
  [/^#\/install$/, () => { crumbs({ label: "Avançado" }, { label: "Instalação" }); return viewInstall(app); }],
  [/^#\/benchmark$/, () => { crumbs({ label: "Avançado" }, { label: "Benchmark" }); return viewBenchmark(app); }],
  [/^#\/light$/, () => { crumbs({ label: "Fontes de luz" }); return viewLight(app); }],
  [/^#\/manuals$/, viewManuals],
  [/^#\/diagnosis$/, viewDiagnosis],
  [/^#\/ai$/, viewAiConsult],
  [/^#\/updates$/, viewUpdates],
  [/^#\/p\/([^/]+)\/new-unit$/, viewNewUnit],
  [/^#\/p\/([^/]+)(?:\/(\w+))?$/, viewProject],
  [/^#\/m\/([^/]+)$/, viewMonomer],
];

export async function route() {
  stopPollers();
  closeModal();
  const hash = location.hash || "#/";
  const section = navSectionFor(hash);
  document.querySelectorAll(".sidenav a").forEach((a) => {
    if (a.dataset.nav === section) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  const adv = document.getElementById("nav-advanced");
  if (adv) adv.open = ADVANCED_SECTIONS.has(section);
  setNavOpen(false);
  for (const [re, view] of routes) {
    const m = hash.match(re);
    if (m) {
      try {
        await view(...m.slice(1));
      } catch (err) {
        mount(app, h("div", { class: "callout fail" }, err.message));
      }
      window.scrollTo(0, 0);
      return;
    }
  }
  mount(app, h("div", { class: "empty" }, "Página não encontrada. ", h("a", { href: "#/projects" }, "Voltar para Estudos")));
}
window.addEventListener("hashchange", () => { if (session.user) route(); });

// E11-S01: sem sessão, a única tela é a Entrada; com sessão, o menu do pesquisador fica na topbar.
async function showSignIn(expired = false) {
  stopPollers();
  closeModal();
  mount(document.getElementById("session-menu"));
  await renderSignIn(app, { expired, onSignedIn: startSession });
}
let alertTimer = null;
const announced = new Set();
async function pollAlerts(first = false) {  // E16-S02: o vigia grava o aviso; aqui ele aparece mesmo fora da tela de cálculo
  if (!session.user) return;
  try {
    const list = await api.get("/api/notifications");
    for (const n of list.filter((x) => !x.read && !announced.has(x.id))) {
      announced.add(n.id);
      if (!first) toast(n.title, n.kind === "finished" ? "info" : "error");
    }
  } catch { /* sem rede ou sessão acabou: a próxima rodada tenta de novo */ }
}
async function startSession(user) {
  session.user = user;
  clearInterval(alertTimer);
  pollAlerts(true);
  alertTimer = setInterval(pollAlerts, 30000);
  renderSessionMenu(document.getElementById("session-menu"), { onSignedOut: () => showSignIn(false) });
  try { state.modules = await api.get("/api/modules"); } catch { /* a tela mostra o erro */ }
  route();
}
window.addEventListener("polycalc:unauthorized", (ev) => {
  if (!session.user) return;
  session.user = null;
  clearInterval(alertTimer);
  showSignIn(ev.detail === "SESSION_EXPIRED");
});

async function boot() {
  try {
    state.health = await api.get("/api/health");
    const env = document.getElementById("env");
    // Topo sem jargão (revisão de UX 2026-11-18): versões técnicas ficam na dica do selo.
    env.textContent = `PolyCalc ${state.health.version}`;
    env.classList.add("env-chip");
    env.title = `RDKit ${state.health.rdkit.version || "—"} · Mordred ${state.health.mordred.version || "—"} · `
      + `${OS_LABEL[state.health.os] || state.health.os} · scripts locais em ${state.health.local_script}`;
    if (!state.health.rdkit.available) {
      mount(document.getElementById("banner"), h("p", { class: "banner warn" },
        "O RDKit não está instalado neste ambiente: entrada de SMILES, oligômeros e descritores ficam indisponíveis. ",
        "A importação de resultados e os datasets continuam funcionando. Use o ambiente conda do environment.yml."));
    }
  } catch (err) {
    mount(document.getElementById("banner"), h("p", { class: "banner fail" }, `API indisponível: ${err.message}`));
    return;
  }
  let me = null;
  try { me = await api.get("/api/auth/me"); } catch { /* sem sessão */ }
  if (me) await startSession(me);
  else await showSignIn(false);
}

function moduleName(id) {
  return state.modules.find((m) => m.id === id)?.name || id;
}

async function guard(fn, button) {
  if (button) button.disabled = true;
  try {
    return await fn();
  } catch (err) {
    toast(err.message, "error");
    return undefined;
  } finally {
    if (button) button.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// Avançado (Manuais, Diagnóstico, Consulta à IA e Atualizações)
// ---------------------------------------------------------------------------

async function viewManuals() {
  crumbs({ label: "Avançado" }, { label: "Manuais" });
  const card = await manualsCard(app, { onReload: viewManuals, pollers: state.pollers });
  mount(app,
    h("div", { class: "page-head" },
      h("div", {}, h("p", { class: "eyebrow" }, "Avançado"), h("h1", {}, "Manuais"),
        h("p", { class: "muted" }, "Biblioteca local dos manuais dos programas de cálculo e busca por trecho."))),
    card);
}

async function viewUpdates() {
  crumbs({ label: "Avançado" }, { label: "Atualizações" });
  mount(app,
    h("div", { class: "page-head" },
      h("div", {}, h("p", { class: "eyebrow" }, "Avançado"), h("h1", {}, "Atualizações"),
        h("p", { class: "muted" }, "Versão do PolyCalc e situação dos pacotes instalados neste computador."))),
    updatesCard({ showTitle: false }));
}

async function viewDiagnosis() {
  crumbs({ label: "Avançado" }, { label: "Diagnóstico" });
  const runs = await api.get("/api/pipeline?limit=50");
  const failing = runs.filter((p) => DIAG_STATUSES.includes(p.status));
  const head = h("div", { class: "page-head" },
    h("div", {}, h("p", { class: "eyebrow" }, "Avançado"), h("h1", {}, "Diagnóstico"),
      h("p", { class: "muted" }, "Análise automática de execuções com falha ou aviso e sugestões de correção.")));
  if (!failing.length) {
    mount(app, head, h("div", { class: "empty" },
      h("p", {}, "Nenhuma execução recente com falha ou aviso."),
      h("p", { class: "small muted" }, "Quando um cálculo falhar, o diagnóstico automático aparece aqui e na janela da execução."),
      h("a", { class: "button secondary", href: "#/projects" }, "Ir para Estudos")));
    return;
  }
  const detailHost = h("div");
  const select = h("select", { id: "diag-run-select" }, failing.map((p) =>
    h("option", { value: p.uid }, `${p.name} · ${p.uid} (${fmtDate(p.created_at)})`)));
  function drawSelected() {
    const p = failing.find((x) => x.uid === select.value) || failing[0];
    const emptyDiag = h("div", { class: "empty" },
      p.errors?.length ? h("p", { class: "small" }, p.errors.join(" · ")) : null,
      h("p", {}, "Nenhuma assinatura conhecida identificada automaticamente nas saídas."),
      h("p", { class: "small muted" }, "Abra a execução para ver os registros completos ou peça uma segunda opinião em Consulta à IA."),
      h("a", { class: "button secondary", href: "#/ai" }, "Ir para Consulta à IA"));
    mount(detailHost, h("section", { class: "card" },
      h("div", { class: "row" },
        h("strong", {}, p.name), badge(p.status), h("span", { class: "small muted mono" }, p.uid),
        h("span", { class: "spacer" }),
        h("button", { type: "button", class: "secondary small", onclick: () => showPipeline(p.uid) }, "Abrir execução")),
      diagnosisSection(p, viewDiagnosis, { empty: emptyDiag })));
  }
  select.addEventListener("change", drawSelected);
  mount(app, head,
    h("div", { class: "card" },
      h("label", { for: "diag-run-select" }, `Execuções com falha ou aviso (${failing.length})`),
      select),
    detailHost);
  drawSelected();
}

async function viewAiConsult() {
  crumbs({ label: "Avançado" }, { label: "Consulta à IA" });
  const runs = await api.get("/api/pipeline?limit=50");
  const failing = runs.filter((p) => DIAG_STATUSES.includes(p.status));
  const head = h("div", { class: "page-head" },
    h("div", {}, h("p", { class: "eyebrow" }, "Avançado"), h("h1", {}, "Consulta à IA"),
      h("p", { class: "muted" }, "Segunda opinião sob demanda para execuções com falha ou aviso.")));
  const privacy = h("p", { class: "small muted" },
    "A IA só é consultada quando você clica no botão. Ela recebe apenas as últimas linhas das saídas e os parâmetros das etapas com falha — nunca o perfil de acesso ao computador de cálculo. A credencial vem do ambiente (ANTHROPIC_API_KEY) e não é gravada.");
  if (!failing.length) {
    mount(app, head, h("div", { class: "card stack" },
      privacy,
      h("div", { class: "empty" },
        h("p", {}, "Nenhuma execução recente com falha ou aviso para consultar."),
        h("a", { class: "button secondary", href: "#/projects" }, "Ir para Estudos"))));
    return;
  }
  const select = h("select", { id: "ai-run-select" }, failing.map((p) =>
    h("option", { value: p.uid }, `${p.name} · ${p.uid} (${fmtDate(p.created_at)})`)));
  const outHost = h("div", { "aria-live": "polite" });
  select.addEventListener("change", () => mount(outHost));
  const askBtn = h("button", { type: "button", onclick: async () => {
    const uid = select.value;
    askBtn.disabled = true;
    mount(outHost, h("p", { class: "small muted", role: "status" }, "Consultando a IA…"));
    try {
      const r = await api.post(`/api/pipeline/${uid}/ask-ai`);
      mount(outHost, h("div", { class: "callout" },
        h("div", { class: "small muted" }, `Sugestão da IA (${r.model}) — nada foi aplicado`),
        h("p", { style: { whiteSpace: "pre-wrap" } }, r.text)));
    } catch (err) {
      mount(outHost, h("div", { class: "callout fail", role: "alert" }, err.message));
    }
    askBtn.disabled = false;
  } }, "Pedir uma segunda opinião à IA");
  const openBtn = h("button", { type: "button", class: "secondary", onclick: () => showPipeline(select.value) }, "Abrir execução");
  mount(app, head,
    h("div", { class: "card stack" },
      h("div", {}, h("label", { for: "ai-run-select" }, `Execução com falha ou aviso (${failing.length})`), select),
      h("div", { class: "row" }, askBtn, openBtn),
      privacy,
      outHost));
}

// ---------------------------------------------------------------------------
// Estudos (API: /api/projects)
// ---------------------------------------------------------------------------

// E11-S02 (spec project-visibility): quem vê o projeto e quem criou.
function visibilityBadge(p) {
  return p.visibility === "private"
    ? h("span", { class: "badge private" }, h("span", { "aria-hidden": "true" }, "🔒 "), "Privado")
    : h("span", { class: "badge lab" }, "Laboratório");
}
function ownerLabel(p) {
  if (!p.owner) return "—";
  return session.user && p.owner.uid === session.user.uid ? "você" : p.owner.name;
}
function visibilityFieldset(current = "lab") {
  const me = session.user ? session.user.name : "você";
  return h("fieldset", { class: "visibility" }, h("legend", {}, "Quem vê"),
    h("label", { class: "check" }, h("input", { type: "radio", name: "visibility", value: "lab", checked: current === "lab" }),
      h("span", {}, h("strong", {}, "Laboratório"), " — todos os pesquisadores deste computador veem e podem trabalhar neste estudo.")),
    h("label", { class: "check" }, h("input", { type: "radio", name: "visibility", value: "private", checked: current === "private" }),
      h("span", {}, h("strong", {}, "Privado"), ` — só você (${me}) vê. Outros pesquisadores não sabem que ele existe.`)));
}

async function viewProjects() {
  crumbs({ label: "Estudos" });
  const projects = await api.get("/api/projects");
  let filter = "all";
  const listHost = h("div");
  const filters = [["all", "Todos"], ["lab", "Do laboratório"], ["mine", "Meus privados"]];
  const seg = h("div", { class: "seg small", role: "group", "aria-label": "Mostrar" });
  function drawList() {
    const shown = projects.filter((p) => filter === "all" || (filter === "lab" ? p.visibility !== "private"
      : p.visibility === "private" && session.user && p.owner?.uid === session.user.uid));
    mount(seg, filters.map(([id, label]) => h("button", { type: "button", class: id === filter ? "on" : "", "aria-pressed": String(id === filter),
      onclick: () => { filter = id; drawList(); } }, label)));
    mount(listHost, shown.length
      ? h("div", { class: "stack" }, shown.map((p) => h("a", { class: "card flat", href: `#/p/${p.uid}`, style: { display: "block", color: "inherit" } },
        h("div", { class: "row" }, h("strong", {}, p.name), p.code ? h("span", { class: "badge" }, p.code) : null, visibilityBadge(p),
          h("span", { class: "spacer" }), h("span", { class: "muted small mono" }, p.uid)),
        p.purpose ? h("p", { class: "muted small", style: { margin: "4px 0 0" } }, p.purpose) : null,
        h("div", { class: "row small muted", style: { marginTop: "6px" } },
          `${p.n_monomers} ${p.n_monomers === 1 ? "unidade" : "unidades"} · ${p.n_oligomers} ${p.n_oligomers === 1 ? "oligômero" : "oligômeros"} · ${p.n_datasets} ${p.n_datasets === 1 ? "dataset" : "datasets"}${p.owner ? ` · criado por ${ownerLabel(p)}` : ""} · ${fmtDate(p.created_at)}`))))
      : h("div", { class: "empty" }, filter === "mine" ? "Você não tem estudos privados."
        : filter === "lab" ? "Nenhum estudo do laboratório." : "Nenhum estudo ainda. Crie o primeiro ao lado."));
  }
  const form = h("form", { class: "card stack" },
    h("h2", {}, "Novo estudo"),
    h("div", { class: "field-row" },
      h("div", {}, h("label", {}, "Nome do estudo"), h("input", { name: "name", required: true, placeholder: "ex.: Doadores — série A" })),
      h("div", {}, h("label", {}, "Código ", h("span", { class: "hint" }, "(opcional)")), h("input", { name: "code", placeholder: "ex.: PC-001" }))),
    h("div", {}, h("label", {}, "Finalidade do estudo ", h("span", { class: "hint" }, "(opcional)")),
      h("input", { name: "purpose", placeholder: "ex.: triagem de propriedades optoeletrônicas para OPV" })),
    h("div", {}, h("label", {}, "Descrição / referência ", h("span", { class: "hint" }, "(opcional)")),
      h("textarea", { name: "description", rows: 2, style: { fontFamily: "inherit" } })),
    visibilityFieldset("lab"),
    h("div", { class: "row end" }, h("button", { type: "submit" }, "Criar estudo")));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const created = await guard(() => api.post("/api/projects", data), form.querySelector("button"));
    if (created) location.hash = `#/p/${created.uid}`;
  });

  mount(app,
    h("div", { class: "page-head" },
      h("div", {}, h("p", { class: "eyebrow" }, "Estudos e resultados"), h("h1", {}, "Estudos"),
        h("p", { class: "muted" }, "Cada estudo reúne unidades monoméricas, oligômeros, cálculos e datasets com rastreabilidade completa.")),
      h("a", { class: "button secondary ops", href: "#/" }, "Novo cálculo")),
    h("div", { class: "grid two" },
      h("div", { class: "stack" }, h("div", { class: "row" }, h("span", { class: "small muted" }, "Mostrar:"), seg), listHost),
      form));
  drawList();
}

function changeVisibility(project) {
  const fs = visibilityFieldset(project.visibility);
  const legacy = !project.owner;
  const save = h("button", { type: "button", onclick: async () => {
    const value = fs.querySelector("input:checked").value;
    if (value === project.visibility) { closeModal(); return; }
    const question = value === "private"
      ? `Tornar '${project.name}' privado? Os outros pesquisadores deixam de ver o estudo, inclusive os cálculos e datasets que eles fizeram nele.`
      : `Tornar '${project.name}' visível para todo o laboratório?`;
    if (!confirm(legacy ? `${question}\n\nEste estudo é de antes do login e não tem dono: você passa a ser o dono.` : question)) return;
    const updated = await guard(() => api.post(`/api/projects/${project.uid}/visibility`, { visibility: value }), save);
    if (updated) { closeModal(); toast(value === "private" ? "Estudo agora é privado." : "Estudo agora é do laboratório."); route(); }
  } }, "Salvar");
  openModal(h("h2", {}, "Alterar visibilidade"), fs, h("div", { class: "row end" },
    h("button", { type: "button", class: "tertiary", onclick: closeModal }, "Cancelar"), save));
}

function projectNotFound() {
  crumbs({ label: "Estudos", href: "#/projects" }, { label: "Não encontrado" });
  mount(app, h("div", { class: "empty", "data-testid": "e11-s02-not-found" },
    h("p", {}, "Estudo não encontrado. Ele pode ter sido removido ou ser privado de outro pesquisador."),
    h("a", { class: "button", href: "#/projects" }, "Ir para Estudos")));
}

// ---------------------------------------------------------------------------
// Projeto (abas)
// ---------------------------------------------------------------------------

// UX v3: o estudo tem 5 abas, na ordem do trabalho. Os endereços das 7 abas antigas continuam abrindo a aba nova certa
// (units/oligomers → Estrutura; tracking → Cálculos; analysis → Resultados; datasets → Dados).
const TABS = [
  ["overview", "Visão geral"], ["structure", "Estrutura"], ["calculations", "Cálculos"], ["results", "Resultados"], ["data", "Dados"],
];
const TAB_OF = { units: "structure", oligomers: "structure", tracking: "calculations", analysis: "results", datasets: "data" };
// Aba com duas partes: [id do endereço, rótulo]; a 1ª é a que abre por padrão.
const SUBS = {
  structure: [["units", "Unidades"], ["oligomers", "Oligômeros"]],
  calculations: [["calculations", "Cálculos"], ["tracking", "Acompanhamento"]],
};
export function resolveTab(id) {
  const tab = TABS.some(([t]) => t === id) ? id : TAB_OF[id] || "overview";
  const sub = SUBS[tab] ? (SUBS[tab].some(([t]) => t === id) ? id : SUBS[tab][0][0]) : null;
  return { tab, sub };
}

async function viewProject(uid, id = "overview") {
  let project;
  try {
    project = await api.get(`/api/projects/${uid}`);
  } catch (err) {
    if (err.status === 404) { projectNotFound(); return; }
    throw err;
  }
  const { tab, sub } = resolveTab(id);
  const canChange = !project.owner || (session.user && project.owner.uid === session.user.uid);
  crumbs({ label: "Estudos", href: "#/projects" }, { label: project.name });
  const counts = { structure: project.n_monomers, data: project.n_datasets };
  const subCounts = { units: project.n_monomers, oligomers: project.n_oligomers };
  const body = h("div");
  const description = project.purpose || project.description;
  mount(app,
    h("div", { class: "page-head" },
      h("div", {}, h("h1", {}, project.name),
        description ? h("p", { class: "muted" }, description) : null,
        h("div", { class: "row small muted" }, visibilityBadge(project), project.owner ? `criado por ${ownerLabel(project)}` : null,
          canChange ? h("button", { type: "button", class: "link", onclick: () => changeVisibility(project) }, "Alterar visibilidade") : null)),
      h("div", { class: "row" },
        h("a", { class: "button secondary ops", href: "#/" }, "+ Novo cálculo"))),
    h("nav", { class: "tabs", "aria-label": "Seções do estudo" }, TABS.map(([tid, label]) => h("a", { href: `#/p/${uid}/${tid}`, class: tid === tab ? "active" : "",
      "aria-current": tid === tab ? "page" : null }, label, counts[tid] !== undefined ? h("span", { class: "count" }, counts[tid]) : null))),
    SUBS[tab] ? h("div", { class: "subnav row" },
      h("nav", { class: "seg small", "aria-label": `Partes de ${TABS.find(([t]) => t === tab)[1]}` }, SUBS[tab].map(([sid, label]) => h("a", { href: `#/p/${uid}/${sid}`,
        class: sid === sub ? "on" : "", "aria-current": sid === sub ? "page" : null }, label,
      subCounts[sid] !== undefined ? h("span", { class: "count" }, subCounts[sid]) : null))),
      tab === "structure" && sub === "units" ? [h("span", { class: "spacer" }), h("a", { class: "button secondary", href: `#/p/${uid}/new-unit` }, "+ Nova unidade")] : null) : null,
    body);
  const views = { overview: tabOverview, units: tabUnits, oligomers: tabOligomers, calculations: tabCalculations,
    tracking: (p, b) => tabTracking(p, b, { showRun, poll: (fn, ms) => state.pollers.add(setInterval(fn, ms)), pollers: state.pollers }),
    results: tabAnalysis, data: tabDatasets };
  await (views[sub || tab] || tabOverview)(project, body);
  // Venustas (#59 r1): a Visão geral se redesenha também quando o rótulo do envio muda (fila → calculando); Resultados
  // só no estado vazio, para não desfazer os gráficos escolhidos.
  if (["overview", "results"].includes(sub || tab)) {
    watchSend(project.uid, () => viewProject(uid, id),
      { onLabel: (sub || tab) === "overview" ? () => true : () => !!body.querySelector?.(":scope > .empty") });  // Venustas (#59 r2): não os vazios dos gráficos
  }
}

// R7 (G1): Visão geral e Resultados diziam "os resultados aparecem aqui" e ficavam parados. Com um envio no computador
// de cálculo, a tela relê a lista local a cada 30 s (o banco deste computador, não a máquina; quem consulta a máquina
// é o vigia do servidor ou a janela do envio) e se redesenha quando o envio sai de "Acompanhar o cálculo" ou quando a
// frase muda (o vigia parou, o perfil sumiu: Venustas, #57 r2). Com uma janela aberta, espera ela fechar. A troca de
// rota limpa o laço (stopPollers); o hash é lido antes da 1ª leitura (Censor, #57 r1: trocar de tela durante ela
// deixava um laço que redesenhava o estudo antigo por cima da tela nova).
export const SEND_WATCH_MS = 30000;
export async function watchSend(projectUid, redraw, { get = (u) => api.get(u), every = SEND_WATCH_MS, onLabel = () => true } = {}) {
  // Venustas (#59 r2): olha também os outros envios do estudo no computador de cálculo (a tarefa de um envio antigo
  // ficava "no computador de cálculo" depois de ele terminar, quando o mais novo não mudava).
  const read = () => get("/api/pipeline?limit=50").then((pipes) => ({ last: lastSendState(pipes, projectUid),
    all: liveSends(pipes, projectUid).map((p) => `${p.uid}:${sendStatusLabel(p)}`).join("|") })).catch(() => undefined);
  const hash = location.hash;
  const first = await read();
  if (!first || (first.last?.kind !== "remote" && !first.all) || location.hash !== hash) return null;
  const id = setInterval(async () => {
    const now = await read();
    if (now === undefined) return;  // sem resposta
    // O envio mais novo saiu do computador de cálculo: redesenha sempre. Outra mudança (rótulo, quem confere, outro
    // envio): só se a tela quer (Resultados com gráficos não volta ao começo por causa de uma frase).
    const finished = first.last?.kind === "remote" && !(now.last?.kind === "remote" && now.last.uid === first.last.uid);
    const changed = finished || now.all !== first.all || now.last?.note !== first.last?.note;
    if (!changed || (!finished && !onLabel())) return;
    const modal = document.getElementById("modal");
    if (modal && !modal.hidden) return;  // janela do envio aberta: redesenha depois
    clearInterval(id);
    state.pollers.delete(id);
    if (location.hash === hash) redraw();
  }, every);
  state.pollers.add(id);
  return id;
}

// UX v3: visão geral enxuta: um próximo passo (com botão grande), a trilha do estudo e as tarefas recentes.
const ACTIVE_JOB = ["queued", "preparing", "running", "collecting"];
const DONE_RUN = ["completed", "completed_with_warnings", "ok", "ok_with_warnings"];

// O próximo passo vem do que o estudo já tem: sem unidade → criar; sem oligômero → gerar; sem cálculo → calcular;
// tarefa rodando → acompanhar; com resultado → ver os resultados.
// Geometria inicial e descritores rodam ao gerar o pacote: não são resultado (espectro, orbitais...). Sem este filtro,
// um estudo só com o pacote dizia "Ver os resultados · 2 de 2 cálculos concluídos" e Resultados estava vazio.
const SETUP_MODULES = ["ff", "rdkit", "mordred"];

export function nextStepFor(project, allRuns, jobs, send = null) {
  const uid = project.uid;
  const runs = allRuns.filter((r) => !SETUP_MODULES.includes(r.module));
  const done = runs.filter((r) => DONE_RUN.includes(r.status)).length;
  const failed = runs.filter((r) => r.status === "failed").length;
  const running = jobs.filter((j) => ACTIVE_JOB.includes(j.status)).length;
  const base = { done, failed, running, total: runs.length };
  if (!project.n_monomers) return { ...base, title: "Adicionar a primeira unidade", button: "Nova unidade →", href: `#/p/${uid}/new-unit`, note: "Comece pela unidade repetitiva do polímero." };
  if (!project.n_oligomers) return { ...base, title: "Gerar os oligômeros", button: "Abrir Estrutura →", href: `#/p/${uid}/oligomers`, note: `${project.n_monomers} unidade(s) cadastrada(s).` };
  // R6 (L-4): depois de um envio, sem resultado ainda, o próximo passo é o estado do envio (não "falta calcular").
  if (!runs.length && !running && send) return { ...base, title: send.title, button: "Abrir o envio →", open: send.uid, href: `#/p/${uid}/calculations`, note: send.note };
  if (!runs.length && !running) {
    if (presentationMode()) return { ...base, title: "Trazer os resultados", button: "Importar resultados →", href: `#/p/${uid}/calculations`, note: `${project.n_oligomers} oligômero(s) prontos.` };
    return { ...base, title: "Fazer o primeiro cálculo", button: "Novo cálculo →", href: "#/",
      note: allRuns.length ? "Ainda não há resultados: falta calcular (ou importar o pacote executado)." : `${project.n_oligomers} oligômero(s) prontos.` };
  }
  if (running) return { ...base, title: "Acompanhar os cálculos", button: "Ver andamento →", href: `#/p/${uid}/tracking`, note: `${running} tarefa(s) em andamento.` };
  if (done) return { ...base, title: "Ver os resultados", button: "Abrir gráficos →", href: `#/p/${uid}/results`,
    note: `${done} de ${runs.length} cálculos concluídos${failed ? ` · ${failed} com falha` : ""}.` };
  return { ...base, title: "Conferir os cálculos", button: "Abrir Cálculos →", href: `#/p/${uid}/calculations`, note: failed ? `${failed} com falha.` : "Nenhum cálculo concluído ainda." };
}

async function tabOverview(project, body) {
  const [runs, jobs, pipes] = await Promise.all([api.get(`/api/projects/${project.uid}/runs`), api.get(`/api/projects/${project.uid}/jobs`),
    api.get("/api/pipeline?limit=50").catch(() => [])]);
  const next = nextStepFor(project, runs, jobs, lastSendState(pipes, project.uid));
  const pill = (value, label, state) => h("li", { class: state || "" }, h("span", { class: "v" }, value), label);
  const arrow = () => h("li", { class: "arr", "aria-hidden": "true" }, "→");
  mount(body,
    h("section", { class: "next-card", "aria-label": "Próximo passo" },
      h("div", { class: "t" }, h("p", { class: "eyebrow" }, "Próximo passo"), h("strong", {}, next.title), h("div", { class: "small muted" }, next.note)),
      next.open ? h("button", { type: "button", class: "primary big", onclick: () => showPipeline(next.open) }, next.button)
        : h("a", { class: "button primary big", href: next.href }, next.button)),
    h("ol", { class: "trail", "aria-label": "Andamento do estudo" },
      pill(project.n_monomers, project.n_monomers === 1 ? "unidade" : "unidades", project.n_monomers ? "done" : "now"), arrow(),
      pill(project.n_oligomers, project.n_oligomers === 1 ? "oligômero" : "oligômeros", project.n_oligomers ? "done" : project.n_monomers ? "now" : ""), arrow(),
      pill(next.total ? `${next.done}/${next.total}` : "—", "cálculos", next.done && next.done === next.total ? "done" : project.n_oligomers ? "now" : ""), arrow(),
      pill(next.done ? "✓" : "—", "resultados", next.done ? "done" : "")),
    h("div", { class: "card ops" },
      h("div", { class: "row" }, h("h2", { style: { margin: 0 } }, "Tarefas recentes"), h("span", { class: "spacer" }),
        h("a", { class: "small", href: `#/p/${project.uid}/data` }, "Montar tabela de dados"),
        h("a", { class: "small", href: `#/p/${project.uid}/calculations` }, "Importar resultados")),
      h("div", { style: { marginTop: "10px" } }, jobsTable(jobs.slice(0, 6), pipes))));
}

// R7 (M1): a tarefa que prepara e envia o pacote terminava "Concluído" com o cálculo ainda rodando no computador de
// cálculo. Ela se chama "Preparação do envio" e diz em que pé está o cálculo (o mesmo rótulo da janela do envio).
function jobsTable(jobs, pipes = []) {
  const sendOf = (j) => pipes.find((p) => p.job_uid === j.uid && p.mode === "remote");
  return table([
    { label: "Tarefa", render: (j) => {
      const send = sendOf(j), outcome = sendOutcome(send);  // Venustas (#59 r1): também não confirmado, falhou, concluído
      return h("span", {}, send ? `Preparação do envio · ${send.name}` : j.kind, h("div", { class: "muted small mono" }, j.uid),
        outcome ? h("div", { class: "small" }, `O cálculo: ${outcome}`) : null);
    } },
    { label: "Status", render: (j) => badge(j.status) },
    { label: "Progresso", render: (j) => h("div", {}, h("div", { class: "progress" }, h("span", { style: { width: `${j.total ? (100 * j.progress) / j.total : (j.status === "completed" ? 100 : 0)}%` } })),
      h("div", { class: "small muted" }, `${j.progress}/${j.total || "?"} ${hidePaths(j.message || "")}`)) },
    { label: "Início", render: (j) => fmtDate(j.created_at) },
    { label: "", render: (j) => h("button", { class: "ghost small", "data-focus": `log:${j.uid}`, onclick: () => showJob(j) }, "log") },
  ], jobs, { empty: "Nenhuma tarefa ainda." });
}

function showJob(job) {
  openModal(h("h2", {}, `Tarefa ${job.uid}`), h("p", {}, badge(job.status), " ", job.kind, " · ", hidePaths(job.message || "")),
    logViewer(job.log || []));
}

function watchJob(jobUid, onDone) {
  const id = setInterval(async () => {
    try {
      const job = await api.get(`/api/jobs/${jobUid}`);
      const el = document.getElementById(`job-${jobUid}`);
      if (el) mount(el, h("div", { class: "row small" }, badge(job.status), `${job.progress}/${job.total || "?"}`, h("span", { class: "muted" }, hidePaths(job.message || ""))),
        h("div", { class: "progress", style: { marginTop: "4px" } }, h("span", { style: { width: `${job.total ? (100 * job.progress) / job.total : 0}%` } })));
      if (!["queued", "running"].includes(job.status)) {
        clearInterval(id);
        state.pollers.delete(id);
        toast(`Tarefa ${job.kind}: ${job.status.replaceAll("_", " ")}`);
        onDone?.(job);
      }
    } catch { /* tenta de novo */ }
  }, 1200);
  state.pollers.add(id);
}

// ---------------------------------------------------------------------------
// Unidades
// ---------------------------------------------------------------------------

async function tabUnits(project, body) {
  const monomers = await api.get(`/api/projects/${project.uid}/monomers`);
  const csvForm = h("form", { class: "card stack" },
    h("h2", {}, "Importar unidades de CSV"),
    h("p", { class: "small muted" }, "Formato dos notebooks: 1ª coluna = nome; colunas ", h("code", {}, "smiles_*"), " (cadeia completa), ",
      h("code", {}, "smiles_F*"), " / ", h("code", {}, "smiles_T*"), " (completa / truncada) com ", h("code", {}, "[*:1]"), " e ", h("code", {}, "[*:2]"), "."),
    h("input", { type: "file", name: "file", accept: ".csv,text/csv", required: true }),
    h("div", { class: "field-row" }, h("div", {}, h("label", {}, "Gerar oligômeros N = ", h("span", { class: "hint" }, "(ex.: 1-4)")), h("input", { name: "n_units", value: "1-4" }))),
    h("div", { class: "row end" }, h("button", { type: "submit", class: "secondary" }, "Importar CSV")));
  csvForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const fd = new FormData(csvForm);
    fd.set("n_units", parseNList(fd.get("n_units")).join(","));
    const res = await guard(() => api.form(`/api/projects/${project.uid}/monomers/import-csv-file`, fd), csvForm.querySelector("button"));
    if (!res) return;
    openModal(h("h2", {}, "Resultado da importação"),
      h("p", {}, `${res.created.length} criadas · ${res.skipped.length} já existiam · ${res.errors.length} com erro`),
      res.errors.length ? table([{ label: "Linha", key: "line" }, { label: "Nome", key: "name" }, { label: "Variante", key: "variant" }, { label: "Erro", key: "error" }], res.errors) : null,
      h("div", { class: "row end", style: { marginTop: "12px" } }, h("button", { onclick: () => { closeModal(); route(); } }, "OK")));
  });

  mount(body, h("div", { class: "grid split-2-1" },
    h("div", {}, table([
      { label: "Unidade", render: (m) => h("div", {}, h("a", { href: `#/m/${m.uid}` }, h("strong", {}, m.name)), " ", m.variant !== "full" ? h("span", { class: "badge" }, m.variant) : null,
        h("div", { class: "muted small mono" }, m.uid)) },
      { label: "Unidade repetitiva", class: "smiles", render: (m) => m.templates[0]?.template_smiles || "—" },
      { label: "Fórmula (monômero)", render: (m) => m.formula || "—" },
      { label: "Origem", render: (m) => m.input_kind === "wildcard_smiles" ? "SMILES com wildcards" : "seleção de átomos" },
      { label: "Oligômeros", render: (m) => m.oligomers.map((o) => h("span", { class: `badge ${o.status}`, title: o.inchikey || o.message || "" }, `N=${o.n_units}`)) },
    ], monomers, { empty: "Nenhuma unidade cadastrada. Use “Nova unidade monomérica” ou importe um CSV." })),
    csvForm));
}

// ---------------------------------------------------------------------------
// Nova unidade (fluxo guiado com seleção visual de átomos)
// ---------------------------------------------------------------------------

async function viewNewUnit(uid) {
  const project = await api.get(`/api/projects/${uid}`);
  crumbs({ label: "Estudos", href: "#/projects" }, { label: project.name, href: `#/p/${uid}` }, { label: "Nova unidade" });
  const sel = { tail: null, head: null };
  let preview = null;

  const name = h("input", { placeholder: "ex.: Polimero1" });
  const variant = h("select", {}, h("option", { value: "full" }, "cadeia lateral completa (full)"),
    h("option", { value: "truncated" }, "cadeia lateral truncada (truncated)"), h("option", { value: "other" }, "outra"));
  const smiles = h("textarea", { placeholder: "SMILES da unidade monomérica (sem wildcards) — ou um SMILES com [*:1] e [*:2]", rows: 3 });
  const nUnits = h("input", { value: "1-4" });
  const description = h("input", { placeholder: "opcional" });
  const viewer = h("div");
  const result = h("div");
  const save = h("button", { disabled: true }, "Salvar unidade e gerar oligômeros");

  async function refresh() {
    const text = smiles.value.trim();
    if (!text) { mount(viewer); mount(result); save.disabled = true; return; }
    preview = await guard(() => api.post("/api/structures/preview", { smiles: text, tail_idx: sel.tail, head_idx: sel.head }));
    if (!preview) return;
    render();
  }
  const refreshSoon = debounce(() => { sel.tail = sel.head = null; refresh(); }, 500);

  function pick(idx) {
    if (sel.tail === idx) sel.tail = null;
    else if (sel.head === idx) sel.head = null;
    else if (sel.tail === null) sel.tail = idx;
    else if (sel.head === null) sel.head = idx;
    else sel.head = idx;
    refresh();
  }

  function render() {
    if (!preview.valid) {
      mount(viewer, h("div", { class: "callout fail" }, h("strong", {}, "SMILES inválido. "), preview.error.message,
        preview.error.detail ? h("div", { class: "small muted mono" }, preview.error.detail) : null));
      mount(result); save.disabled = true; return;
    }
    const sum = preview.summary;
    const info = h("div", { class: "row small muted" }, `Fórmula ${sum.formula}`, " · ", `${sum.heavy_atoms} átomos pesados`,
      sum.n_wildcards ? ` · ${sum.n_wildcards} wildcards` : "");
    const warnings = sum.warnings.length ? h("div", { class: "callout warn" }, h("ul", {}, sum.warnings.map((w) => h("li", {}, w)))) : null;

    if (preview.kind === "wildcard_smiles") {
      mount(viewer,
        h("div", { class: "callout" }, "O SMILES já contém os pontos de conexão. Os átomos destacados são os vizinhos de [*:1] e [*:2]; nada a selecionar."),
        h("div", { class: "mol-scroll", style: { marginTop: "10px" } }, preview.depiction
          ? moleculeViewer(preview.depiction, { selection: { tail: preview.repeat_unit?.tail_atom_idx, head: preview.repeat_unit?.head_atom_idx } }) : null),
        legend(), info, warnings);
    } else {
      const status = sel.tail === null ? "Clique no átomo da CAUDA ([*:1])." : sel.head === null ? "Agora clique no átomo da CABEÇA ([*:2])." : "Seleção completa. Clique num átomo marcado para desmarcá-lo.";
      mount(viewer,
        h("div", { class: "row" }, h("strong", {}, status), h("span", { class: "spacer" }),
          h("span", {}, sel.tail !== null ? badge("tail", `cauda: átomo ${sel.tail}`) : null, " ", sel.head !== null ? badge("head", `cabeça: átomo ${sel.head}`) : null),
          h("button", { class: "ghost", disabled: sel.tail === null || sel.head === null, onclick: () => { [sel.tail, sel.head] = [sel.head, sel.tail]; refresh(); } }, "⇄ inverter"),
          h("button", { class: "ghost", onclick: () => { sel.tail = sel.head = null; refresh(); } }, "limpar")),
        h("div", { class: "mol-scroll", style: { marginTop: "10px" } },
          moleculeViewer(preview.depiction, { selectable: preview.selectable_atoms, selection: sel, onPick: pick, interactive: true })),
        legend(),
        h("p", { class: "small muted", style: { marginTop: "6px" } }, "Só átomos com pelo menos um hidrogênio podem receber um ponto de conexão: o PolyCalc substitui um H de cada átomo escolhido pelo wildcard (ligação simples)."),
        info, warnings);
    }

    const unit = preview.repeat_unit;
    if (preview.unit_error) {
      mount(result, h("div", { class: "callout fail" }, preview.unit_error.message));
      save.disabled = true;
    } else if (unit) {
      mount(result, h("div", { class: "card flat stack" },
        h("h3", {}, "Unidade repetitiva"),
        h("dl", { class: "kv" },
          h("dt", {}, "SMILES informado"), h("dd", { class: "mono" }, unit.input_smiles),
          h("dt", {}, "Monômero (canônico)"), h("dd", { class: "mono" }, unit.monomer_smiles),
          h("dt", {}, "Com wildcards"), h("dd", { class: "mono" }, unit.template_smiles),
          h("dt", {}, "Átomos de conexão"), h("dd", {}, `cauda ${unit.tail_atom_idx} · cabeça ${unit.head_atom_idx} (índices no SMILES canônico)`),
          h("dt", {}, "Ligação"), h("dd", {}, unit.bond_type)),
        unit.warnings?.length ? h("div", { class: "callout warn" }, unit.warnings.join(" ")) : null,
        preview.dimer ? h("div", {}, h("h3", { style: { marginTop: "10px" } }, "Prévia do dímero (N = 2)"),
          preview.dimer.smiles ? h("div", { class: "mol-scroll" }, moleculeViewer(preview.dimer_depiction)) : h("div", { class: "callout fail" }, preview.dimer.message)) : null));
      save.disabled = !name.value.trim();
    } else {
      mount(result); save.disabled = true;
    }
  }

  smiles.addEventListener("input", refreshSoon);
  name.addEventListener("input", () => { save.disabled = !(name.value.trim() && preview?.repeat_unit); });
  save.addEventListener("click", async () => {
    const payload = {
      name: name.value.trim(), smiles: smiles.value.trim(), variant: variant.value, description: description.value || null,
      tail_idx: preview?.kind === "monomer_smiles" ? sel.tail : null, head_idx: preview?.kind === "monomer_smiles" ? sel.head : null,
      n_units: parseNList(nUnits.value),
    };
    const created = await guard(() => api.post(`/api/projects/${uid}/monomers`, payload), save);
    if (created) { toast(`Unidade ${created.name} criada.`); location.hash = `#/m/${created.uid}`; }
  });

  mount(app,
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Nova unidade monomérica"),
      h("p", { class: "muted" }, "1. informe o SMILES · 2. clique nos dois átomos de conexão · 3. escolha os N · 4. salve"))),
    h("div", { class: "grid split-1-2" },
      h("div", { class: "card stack" },
        h("div", {}, h("label", {}, "Nome / código do material"), name),
        h("div", {}, h("label", {}, "Variante da estrutura"), variant),
        h("div", {}, h("label", {}, "SMILES"), smiles,
          h("div", { class: "small muted" }, "O SMILES original é guardado exatamente como digitado; a forma canônica é registrada à parte.")),
        h("div", {}, h("label", {}, "Gerar oligômeros com N = ", h("span", { class: "hint" }, "(ex.: 1-4 ou 1,2,4)")), nUnits),
        h("details", { class: "advanced" }, h("summary", {}, "Mais informações (opcional)"),
          h("div", { style: { marginTop: "8px" } }, h("label", {}, "Descrição / referência"), description)),
        h("div", { class: "callout small" }, "Convenção: ", h("strong", {}, "[*:2]"), " de uma unidade liga-se a ", h("strong", {}, "[*:1]"),
          " da seguinte; as extremidades do oligômero recebem hidrogênio."),
        h("div", { class: "row end" }, save)),
      h("div", { class: "stack" }, h("div", { class: "card" }, viewer.childNodes.length ? viewer : viewer), result)));
  mount(viewer, h("div", { class: "empty" }, "Digite ou cole um SMILES para ver a estrutura."));
}

// ---------------------------------------------------------------------------
// Unidade monomérica (detalhe)
// ---------------------------------------------------------------------------

async function viewMonomer(uid) {
  const m = await api.get(`/api/monomers/${uid}`);
  const projectUid = m.project_uid;
  crumbs({ label: "Estudos", href: "#/projects" }, projectUid ? { label: "Estudo", href: `#/p/${projectUid}/units` } : { label: "Estudo" }, { label: m.name });
  const t = m.templates[0];
  const viewer = h("div", { class: "mol-scroll" });
  const nInput = h("input", { value: "", placeholder: "ex.: 5,6" });
  const genBtn = h("button", { class: "secondary" }, "Gerar");
  genBtn.addEventListener("click", async () => {
    const ns = parseNList(nInput.value);
    if (!ns.length) return toast("Informe valores de N.", "error");
    const res = await guard(() => api.post(`/api/templates/${t.uid}/oligomers`, { n_units: ns }), genBtn);
    if (res) { toast(`${res.length} oligômero(s) prontos.`); route(); }
  });

  mount(app,
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, m.name, " ", m.variant !== "full" ? h("span", { class: "badge" }, m.variant) : null),
      h("p", { class: "muted mono small" }, `${m.uid} · ${t.uid}`))),
    h("div", { class: "grid two" },
      h("div", { class: "card stack" },
        h("h3", {}, "Unidade monomérica e pontos de conexão"), viewer, legend()),
      h("div", { class: "card" },
        h("h3", {}, "Registro"),
        h("dl", { class: "kv" },
          h("dt", {}, "SMILES informado"), h("dd", { class: "mono" }, m.input_smiles),
          h("dt", {}, "Monômero canônico"), h("dd", { class: "mono" }, m.canonical_smiles),
          h("dt", {}, "Unidade repetitiva"), h("dd", { class: "mono" }, t.template_smiles),
          h("dt", {}, "Origem"), h("dd", {}, t.source === "atom_selection" ? `seleção de átomos (informados: ${t.input_tail_atom_idx}, ${t.input_head_atom_idx})` : "SMILES com wildcards"),
          h("dt", {}, "Conexão"), h("dd", {}, `cauda ${t.tail_atom_idx} · cabeça ${t.head_atom_idx} · ligação ${t.bond_type}`),
          h("dt", {}, "Convenção"), h("dd", {}, t.wildcard_convention),
          h("dt", {}, "Propagação"), h("dd", {}, t.propagation_rule),
          h("dt", {}, "Identidade"), h("dd", {}, `${t.identity_status} — ${t.identity_details}`),
          h("dt", {}, "Fórmula"), h("dd", {}, m.formula || "—"),
          h("dt", {}, "Versões"), h("dd", {}, `RDKit ${t.rdkit_version || "?"} · PolyCalc ${t.polycalc_version || "?"}`)),
        t.warnings?.length ? h("div", { class: "callout warn", style: { marginTop: "10px" } }, t.warnings.join(" ")) : null)),
    h("div", { class: "card" },
      h("div", { class: "row" }, h("h2", { style: { margin: 0 } }, "Oligômeros"), h("span", { class: "spacer" }),
        h("span", { class: "small muted" }, "Gerar mais N:"), h("div", { style: { width: "120px" } }, nInput), genBtn),
      h("div", { style: { marginTop: "12px" } }, oligomerTable(m.oligomers.map((o) => ({ ...o, polymer: m.name, variant: m.variant }))))));

  try {
    const pv = await api.post("/api/structures/preview", { smiles: m.canonical_smiles, tail_idx: t.tail_atom_idx, head_idx: t.head_atom_idx });
    if (pv.valid) mount(viewer, moleculeViewer(pv.depiction, { selection: { tail: t.tail_atom_idx, head: t.head_atom_idx } }));
  } catch (err) {
    mount(viewer, h("div", { class: "callout warn" }, err.message));
  }
}

function oligomerTable(oligomers, { selectable = false, selected = null } = {}) {
  const cols = [];
  if (selectable) {
    cols.push({ label: "", render: (o) => h("input", { type: "checkbox", checked: selected.has(o.uid), disabled: !o.smiles,
      onchange: (ev) => { ev.target.checked ? selected.add(o.uid) : selected.delete(o.uid); } }) });
  }
  cols.push(
    { label: "Polímero", render: (o) => h("span", {}, h("strong", {}, o.polymer), o.variant && o.variant !== "full" ? h("span", { class: "badge", style: { marginLeft: "4px" } }, o.variant) : null) },
    { label: "N", key: "n_units", class: "num" },
    { label: "Status", render: (o) => h("span", { title: [o.message, ...(o.warnings || [])].filter(Boolean).join(" ") }, badge(o.status)) },
    { label: "Fórmula", render: (o) => o.formula || "—" },
    { label: "MM (g/mol)", class: "num", render: (o) => fmt(o.molecular_weight, 2) },
    { label: "InChIKey", render: (o) => o.inchikey ? h("span", { class: "mono small" }, o.inchikey) : h("span", { class: "muted small" }, o.inchikey_status) },
    { label: "Execuções", render: (o) => (o.runs || []).filter((r) => !r.superseded).map((r) => h("span", { class: `badge mod ${r.status}`, title: `${r.uid} · ${r.status}`, style: { marginRight: "3px" } }, r.module)) },
    { label: "", render: (o) => o.smiles ? h("button", { class: "ghost", onclick: () => showOligomer(o) }, "ver") : null },
  );
  return table(cols, oligomers, { empty: "Nenhum oligômero gerado." });
}

async function showOligomer(o) {
  const viewer = h("div", { class: "mol-scroll" }, h("div", { class: "muted" }, "desenhando…"));
  openModal(h("h2", {}, `${o.polymer} · N = ${o.n_units}`),
    h("dl", { class: "kv" }, h("dt", {}, "uid"), h("dd", { class: "mono" }, o.uid), h("dt", {}, "SMILES"), h("dd", { class: "mono" }, o.smiles),
      h("dt", {}, "InChIKey"), h("dd", { class: "mono" }, o.inchikey || `${o.inchikey_status}: ${o.inchikey_details || ""}`),
      h("dt", {}, "Extremidades"), h("dd", {}, o.end_group_treatment === "hydrogen" ? "hidrogênio" : o.end_group_treatment),
      h("dt", {}, "Gerador"), h("dd", { class: "mono" }, o.generator)),
    (o.warnings || []).length ? h("div", { class: "callout warn", style: { margin: "10px 0" } }, o.warnings.join(" ")) : null,
    h("div", { style: { marginTop: "12px" } }, viewer));
  try {
    const dep = await api.get(`/api/oligomers/${o.uid}/depiction`);
    mount(viewer, moleculeViewer(dep));
  } catch (err) {
    mount(viewer, h("div", { class: "callout warn" }, err.message));
  }
}

// ---------------------------------------------------------------------------
// Aba Oligômeros (seleção + descritores)
// ---------------------------------------------------------------------------

async function tabOligomers(project, body) {
  const oligomers = await api.get(`/api/projects/${project.uid}/oligomers`);
  const selected = new Set();
  const nFilter = h("select", {}, h("option", { value: "" }, "todos os N"),
    [...new Set(oligomers.map((o) => o.n_units))].sort((a, b) => a - b).map((n) => h("option", { value: n }, `N = ${n}`)));
  const variantFilter = h("select", {}, h("option", { value: "" }, "todas as variantes"),
    [...new Set(oligomers.map((o) => o.variant))].map((v) => h("option", { value: v }, v)));
  const tableHost = h("div");
  const rdk = h("input", { type: "checkbox", checked: true });
  const mord = h("input", { type: "checkbox" });
  const runBtn = h("button", {}, "Calcular descritores");
  const jobHost = h("div");

  const visible = () => oligomers.filter((o) => (!nFilter.value || o.n_units === Number(nFilter.value)) && (!variantFilter.value || o.variant === variantFilter.value));
  const draw = () => mount(tableHost, oligomerTable(visible(), { selectable: true, selected }));
  nFilter.addEventListener("change", draw);
  variantFilter.addEventListener("change", draw);

  runBtn.addEventListener("click", async () => {
    const modules = [rdk.checked && "rdkit", mord.checked && "mordred"].filter(Boolean);
    if (!selected.size) return toast("Selecione oligômeros na tabela.", "error");
    const res = await guard(() => api.post(`/api/projects/${project.uid}/descriptors`, { oligomer_uids: [...selected], modules }), runBtn);
    if (!res) return;
    mount(jobHost, h("div", { id: `job-${res.job_uid}`, class: "card flat" }, "Tarefa enviada…"));
    watchJob(res.job_uid, () => route());
  });

  mount(body,
    h("div", { class: "card" },
      h("div", { class: "row" },
        h("div", { style: { width: "150px" } }, nFilter), h("div", { style: { width: "190px" } }, variantFilter),
        h("button", { class: "ghost", onclick: () => { visible().filter((o) => o.smiles).forEach((o) => selected.add(o.uid)); draw(); } }, "selecionar visíveis"),
        h("button", { class: "ghost", onclick: () => { selected.clear(); draw(); } }, "limpar seleção"),
        h("span", { class: "spacer" }),
        h("span", { class: "row ops" }, h("label", { class: "check" }, rdk, "RDKit (≈217)"), h("label", { class: "check" }, mord, "Mordred 2D (≈1613)"), runBtn)),
      h("p", { class: "small muted ops", style: { margin: "8px 0 0" } }, "Os descritores são calculados sobre o SMILES de cada oligômero selecionado e ficam ligados à execução (versão do RDKit/Mordred). O Mordred pode levar alguns minutos para N ≥ 3."),
      jobHost),
    h("div", { style: { marginTop: "14px" } }, tableHost));
  draw();
}

// ---------------------------------------------------------------------------
// Aba Cálculos (catálogo, importação, execuções)
// ---------------------------------------------------------------------------

async function tabCalculations(project, body) {
  const [runs, jobs, patterns, pipes] = await Promise.all([
    api.get(`/api/projects/${project.uid}/runs`), api.get(`/api/projects/${project.uid}/jobs`), api.get("/api/import-patterns"),
    api.get("/api/pipeline?limit=50").catch(() => []),
  ]);

  const catalog = h("div", { class: "grid three" }, state.modules.map((m) => h("div", { class: "card flat" },
    h("div", { class: "row" }, h("strong", {}, m.name), h("span", { class: "spacer" }), badge(m.mode)),
    h("p", { class: "small", style: { margin: "6px 0" } }, m.summary),
    h("p", { class: "small muted", style: { margin: 0 } }, m.explanation),
    m.requires_note ? h("p", { class: "small", style: { margin: "6px 0 0" } }, h("strong", {}, "Depende de: "), m.requires_note) : null,
    (m.caveats || []).length ? h("p", { class: "small", style: { margin: "6px 0 0", color: "var(--warn)" } }, m.caveats.join(" ")) : null)));

  // ---- formulário de importação ----
  const module = h("select", {}, ["xtb", "stda", "tddft", "dft"].map((id) => h("option", { value: id }, moduleName(id))));
  const root = h("input", { placeholder: "pasta com as saídas (caminho completo), ex.: ~/resultados/xtb" });  // R7 (L8): exemplo neutro, sem pasta de Mac
  const pattern = h("input", { value: patterns.xtb.pattern });
  const aliases = h("input", { placeholder: "ex.: PM-6=PM6" });
  const variant = h("select", {}, h("option", { value: "" }, "todas"), h("option", { value: "full" }, "full"), h("option", { value: "truncated" }, "truncated"));
  const copy = h("input", { type: "checkbox", checked: true });
  const orbital = h("select", {}, h("option", { value: "last" }, "última tabela (geometria final)"), h("option", { value: "first" }, "primeira tabela (como nos notebooks)"));
  const expected = h("div", { class: "small muted" });
  const previewHost = h("div");
  const jobHost = h("div");
  const previewBtn = h("button", { class: "secondary" }, "Pré-visualizar correspondências");
  const importBtn = h("button", { disabled: true }, "Importar");

  const syncPattern = () => {
    pattern.value = patterns[module.value].pattern;
    mount(expected, "Arquivos esperados: ", patterns[module.value].expected_files.map((f, i) => h("span", {}, i ? " · " : "", h("code", {}, f))));
    orbital.parentElement.hidden = module.value !== "dft";
    importBtn.disabled = true;
    mount(previewHost);
  };
  module.addEventListener("change", syncPattern);

  const payload = async () => {
    let monomerUids = null;
    if (variant.value) {
      const ms = await api.get(`/api/projects/${project.uid}/monomers`);
      monomerUids = ms.filter((m) => m.variant === variant.value).map((m) => m.uid);
    }
    const aliasMap = {};
    for (const pair of aliases.value.split(/[,;]/)) {
      const [a, b] = pair.split("=").map((x) => x && x.trim());
      if (a && b) aliasMap[a] = b;
    }
    return { module: module.value, root: root.value.trim(), folder_pattern: pattern.value.trim(), aliases: aliasMap,
      monomer_uids: monomerUids, copy_files: copy.checked, orbital_table: orbital.value };
  };

  previewBtn.addEventListener("click", async () => {
    const res = await guard(async () => api.post(`/api/projects/${project.uid}/imports/preview`, await payload()), previewBtn);
    if (!res) return;
    importBtn.disabled = !res.n_found;
    mount(previewHost, h("p", {}, h("strong", {}, `${res.n_found} de ${res.n_total}`), " oligômeros com pasta correspondente."),
      res.n_ambiguous ? h("div", { class: "callout warn" }, `${res.n_ambiguous} oligômeros têm a mesma pasta que outra variante de mesmo nome (ex.: full e truncated). `,
        "Eles não serão importados: escolha a variante correta no filtro “Variante das estruturas”.") : null,
      table([
        { label: "Polímero", render: (r) => `${r.polymer}${r.variant !== "full" ? ` (${r.variant})` : ""}` },
        { label: "N", key: "n_units", class: "num" },
        { label: "Pasta encontrada", render: (r) => r.folder
          ? h("span", {}, r.ambiguous ? h("span", { class: "badge warn", style: { marginRight: "6px" } }, "ambígua") : null, h("span", { class: "mono small" }, r.folder))
          : h("span", { class: "badge warn" }, "não encontrada") },
      ], res.rows));
  });
  importBtn.addEventListener("click", async () => {
    const res = await guard(async () => api.post(`/api/projects/${project.uid}/imports`, await payload()), importBtn);
    if (!res) return;
    mount(jobHost, h("div", { id: `job-${res.job_uid}`, class: "card flat" }, "Importação enviada…"));
    watchJob(res.job_uid, () => route());
  });

  const importCard = h("div", { class: "card stack" },
    h("h2", {}, "Importar resultados de uma pasta"),
    h("p", { class: "small muted" }, "O servidor do PolyCalc lê a pasta indicada (no computador onde ele roda), associa cada cálculo ao oligômero pelo nome e N, interpreta as saídas com os parsers dos notebooks e confere se a fórmula da geometria corresponde ao oligômero."),
    h("div", { class: "field-row" },
      h("div", {}, h("label", {}, "Módulo"), module),
      h("div", {}, h("label", {}, "Variante das estruturas"), variant)),
    h("div", {}, h("label", {}, "Pasta raiz dos resultados"), root),
    h("details", { class: "advanced" }, h("summary", {}, "Opções avançadas"),
      h("div", { class: "stack", style: { marginTop: "8px" } },
        h("div", {}, h("label", {}, "Padrão da pasta de cada cálculo ", h("span", { class: "hint" }, "({name} = nome da unidade, {N} = nº de unidades)")), pattern),
        h("div", {}, h("label", {}, "Apelidos de nomes ", h("span", { class: "hint" }, "(nome no PolyCalc=nome na pasta)")), aliases),
        h("div", {}, h("label", {}, "Tabela de orbitais (DFT)"), orbital),
        h("label", { class: "check" }, copy, "Copiar os arquivos de saída para o armazenamento do PolyCalc (recomendado, com hash SHA-256)"))),
    expected,
    h("div", { class: "row end" }, previewBtn, importBtn), previewHost, jobHost);
  syncPattern();

  // ---- execuções ----
  const moduleFilter = h("select", {}, h("option", { value: "" }, "todos os módulos"), state.modules.filter((m) => m.mode !== "planned").map((m) => h("option", { value: m.id }, m.name)));
  const runsHost = h("div");
  const drawRuns = () => mount(runsHost, table([
    { label: "Execução", render: (r) => h("a", { href: "#", onclick: (e) => { e.preventDefault(); showRun(r.uid); } }, h("span", { class: "mono small" }, r.uid)) },
    { label: "Módulo", render: (r) => h("span", { class: "badge mod" }, r.module) },
    { label: "Estrutura", render: (r) => `${r.polymer}${r.variant !== "full" ? ` (${r.variant})` : ""} · N=${r.n_units}` },
    { label: "Status", render: (r) => h("span", {}, h("span", { title: hidePaths([...r.warnings, ...r.errors].join(" ")) }, badge(r.status)), methodBadge(r), geometryBadge(r), sameLevelBadge(r)) },
    { label: "Modo", render: (r) => r.mode === "computed" ? "calculado" : "importado" },
    { label: "Protocolo", render: (r) => h("span", { class: "clip small mono", title: r.protocol_signature || "" }, r.protocol_signature || "—") },
    { label: "Resultados", class: "num", render: (r) => r.n_states ? `${r.n_results} + ${r.n_states} estados` : r.n_results },
    { label: "Data", render: (r) => fmtDate(r.created_at) },
  ], runs.filter((r) => !moduleFilter.value || r.module === moduleFilter.value), { empty: "Nenhuma execução ainda." }));
  moduleFilter.addEventListener("change", drawRuns);
  drawRuns();

  // R7 (M2): o cálculo em andamento, antes das execuções já importadas. Venustas (#59 r1): o cartão e as tarefas se
  // releem sozinhos; o resto da aba (filtro, importação) fica como está.
  const tasksHost = h("div", {}, jobsTable(jobs.slice(0, 8), pipes));
  // R7 (L8): primeiro o que está acontecendo (tarefas), depois importar e execuções; o catálogo de módulos vem por último.
  mount(body,
    liveSendsBlock(project.uid, pipes, { pollers: state.pollers, onChange: (_s, all) => keepFocus(tasksHost, () => mount(tasksHost, jobsTable(jobs.slice(0, 8), all))) }),
    h("div", { class: "card" }, h("h2", {}, "Tarefas"), tasksHost),
    importCard,  // antes das Execuções: os links "Importar resultados" caem nesta aba, e a lista não tem fim
    h("div", { class: "card" }, h("div", { class: "row" }, h("h2", { style: { margin: 0 } }, "Execuções"), h("span", { class: "spacer" }), h("div", { style: { width: "220px" } }, moduleFilter)),
      h("div", { style: { marginTop: "12px" } }, runsHost)),
    h("h3", {}, "Módulos disponíveis"), catalog);
}

// R5 (G1): no xTB com IP/EA, o resumo mostra HOMO = −IP, LUMO = −EA e gap fundamental = IP − EA; a ficha também traz
// os níveis dos orbitais (HOMO_eV, LUMO_eV, hl_gap_eV), com outros números. Cada linha diz o que é e qual vai ao resumo.
const XTB_ORBITAL_NOTE = {
  HOMO_eV: "nível do orbital HOMO no xTB; não é o HOMO do resumo (lá, HOMO = −IP)",
  LUMO_eV: "nível do orbital LUMO no xTB; não é o LUMO do resumo (lá, LUMO = −EA)",
  hl_gap_eV: "diferença entre os orbitais HOMO e LUMO; não é o gap do resumo (lá, gap fundamental = IP − EA)",
  IP_eV: "potencial de ionização vertical; o resumo usa HOMO = −IP",
  EA_eV: "afinidade eletrônica vertical; o resumo usa LUMO = −EA",
  fundamental_gap_eV: "gap fundamental IP − EA: é o gap do resumo",
};
// R6 (E-2): λmax com uma definição só. O resumo usa a transição mais forte entre todos os estados; as linhas "_in_window"
// da ficha são descritores da janela fixa de parsers/spectra.py (DEFAULT_SETTINGS) e ficavam "ausente" quando o pico
// caía fora dela (ex.: N = 1 abaixo de 250 nm), sem dizer por quê. A ficha escreve a faixa e o λmax desta execução pela
// regra do resumo (strongestState, a mesma função do cartão). Não diz "o λmax do resumo": o resumo pode mostrar outro
// espectro do mesmo N (pickSpectrum prefere o TD-DFT ao sTDA; Censor, #54 r1).
export const SPECTRUM_WINDOW_NM = [250, 1200];
const WINDOW_KEYS = ["n_states_in_window", "strongest_state_in_window", "strongest_energy_eV_in_window", "strongest_wavelength_nm_in_window", "strongest_f_in_window"];
function windowNote(key, states) {
  const [lo, hi] = SPECTRUM_WINDOW_NM;
  const only = `só estados entre ${lo} e ${hi} nm`;
  if (key !== "strongest_wavelength_nm_in_window") return only;
  const best = strongestState(states);
  if (!best || !Number.isFinite(best.wavelength_nm)) return `${only}; o λmax desta execução, pela regra do resumo, é a transição mais forte entre todos os estados`;
  const inside = best.wavelength_nm >= lo && best.wavelength_nm <= hi;
  return `${only}; o λmax desta execução, pela regra do resumo (transição mais forte entre todos os estados): ${Math.round(best.wavelength_nm)} nm (estado ${best.state})${inside ? ", a mesma desta linha" : ", fora da janela"}`;
}
// Só com IP e EA de fato calculados: sem --vipea o parser grava as duas linhas vazias (Venustas, #49 r1). No xTB o
// resumo usa só −IP, −EA e IP − EA (services/analysis.py); sem eles o xTB não entra no resumo, e a nota não aparece.
// Módulos com espectro (colunas _in_window e a faixa); Censor (#61 r3): um lugar só para todos os que usam.
const SPECTRUM_MODULES = ["stda", "tddft"];
export function resultNote(module, key, results, states = []) {
  if (SPECTRUM_MODULES.includes(module) && WINDOW_KEYS.includes(key)) return windowNote(key, states);
  const has = (k) => results.some((x) => x.key === k && x.status === "ok" && Number.isFinite(x.value));
  return module === "xtb" && has("IP_eV") && has("EA_eV") ? XTB_ORBITAL_NOTE[key] || null : null;
}

// Selo "método efetivo ≠ pedido" (pedido 0320, item 3): o programa avisou que trocou ou desligou algo da entrada.
// O texto de cada aviso fica na dica e, no detalhe do cálculo, no aviso amarelo.
export function methodBadge(r) {
  const list = r.method_warnings || [];
  if (!list.length) return null;
  return h("span", { class: "badge warn", style: { marginLeft: "4px" },
    title: `O programa avisou que mudou o que foi pedido: ${hidePaths(list.join(" · "))}` }, "método efetivo ≠ pedido");
}

// Rótulo da geometria (pedido 0320, itens 4 a 6): na lista, selo só quando a geometria não é mínimo; o rótulo inteiro
// fica na dica e, no detalhe do cálculo, na proveniência.
export function geometryBadge(r) {
  const g = r.geometry_characterization;
  if (!g || g.state !== "not_minimum") return null;
  return h("span", { class: "badge warn", style: { marginLeft: "4px" },
    title: `Esta geometria ${g.label.replace(": ", " — ")}` }, "não é mínimo");
}

const ORIGIN_NAME = { ff: "campo de força", xtb: "xTB", dft: "DFT", dftb: "DFTB+" };
// Detalhe: rótulo e de onde veio a geometria recebida. Se o arquivo de entrada não é a saída da etapa de origem
// (recomeço da última geometria ou pré-otimização GFN-FF), não diz que veio dela. O SHA inteiro fica na dica.
export function geometryText(r) {
  const g = r.geometry_characterization;
  if (!g) return "—";
  const label = `${g.label.charAt(0).toUpperCase()}${g.label.slice(1)}`;
  if (!g.origin_stage) return label;
  const name = ORIGIN_NAME[g.origin_stage] || g.origin_stage;
  const from = g.origin_matches === false
    ? `. Geometria recebida: não é a saída de ${name} (recomeço da última geometria ou pré-otimização)`
    : `. Geometria recebida de: ${name}`;
  if (!g.origin_sha256) return h("span", {}, `${label}${from}`);
  return h("span", {}, `${label}${from}`, ", ",
    h("span", { title: `SHA-256 do arquivo de entrada: ${g.origin_sha256}` }, `SHA-256 ${g.origin_sha256.slice(0, 12)}…`));
}

// Pedido 0320, itens 4b e 5b: com os dois padrões conformacionais no pacote, o mesmo oligômero tem duas estruturas no
// mesmo nível. Na lista, selo cinza (informação, não alerta) só na que não é a de energia mais baixa; no detalhe, as
// estruturas lado a lado com as diferenças contra a mais baixa.
const comma = (v, digits) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits).replace(".", ",") : "—");
// sinal explícito: "+" acima de zero, "−" (U+2212) abaixo; o que arredonda para zero sai sem sinal
const signed = (v, digits) => {
  const text = comma(v, digits);
  if (text === "—" || /^-?0(,0*)?$/.test(text)) return text.replace(/^-/, "");
  return v > 0 ? `+${text}` : text.replace(/^-/, "−");
};
export function sameLevelBadge(r) {
  const s = r.same_level;
  if (!s || s.lowest || !s.rows?.length) return null;
  const low = s.rows[0];
  const me = s.rows.find((x) => x.uid === r.uid);
  return h("span", { class: "badge", style: { marginLeft: "4px" },
    title: `Mesmo oligômero, mesmo nível: a estrutura ${low.pattern} tem energia ${comma(me?.energy_rel_kcal_mol, 2)} `
      + `kcal/mol mais baixa que esta (${s.pattern}). Veja as duas lado a lado no detalhe.` }, "há estrutura de menor energia");
}
export function sameLevelTable(r) {
  const s = r.same_level;
  if (!s || !s.rows?.length) return null;
  const low = s.rows[0];
  return h("div", { style: { marginTop: "14px" } },
    h("h3", {}, "Mesmo oligômero no mesmo nível"),
    h("p", { class: "small muted" }, "Mesmo método e mesmas opções; muda só o padrão conformacional da partida. "
      + "Energia total do cálculo, sem correção térmica. Diferenças contra a estrutura de energia mais baixa; "
      + "— : sem valor para aquele cálculo."),
    table([
      { label: "Padrão", render: (x) => `${x.pattern}${x.uid === r.uid ? " (este cálculo)" : ""}` },
      { label: "Energia relativa (kcal/mol)", class: "num",
        render: (x) => (x === low ? "0 (mais baixa)" : signed(x.energy_rel_kcal_mol, 2)) },
      { label: "Gap (eV)", class: "num", render: (x) => comma(x.gap_eV, 3) },
      { label: "Δgap (eV)", class: "num", title: "Gap desta estrutura menos o da de energia mais baixa",
        render: (x) => (x === low ? "—" : signed(x.delta_gap_eV, 3)) },
    ], s.rows));
}

// Pedido 1616, item 1: como a otimização do ORCA fechou, lido da saída (a classe só informa; o estado não muda).
const CLOSURE_WHICH = { gradient: "gradiente", step: "passo" };
export function closureLabel(c) {
  if (!c || !c.closure) return null;
  const which = CLOSURE_WHICH[c.overachieved];
  return c.closure === "overachieved" && which ? `overachieved (${which})` : c.closure;
}

// O que cada classe quer dizer, em frase simples (o termo "overachieved" é do ORCA e fica no rótulo).
const CLOSURE_MEANING = {
  "todos os critérios": "Todos os critérios da última tabela ficaram dentro da tolerância.",
  overachieved: "O ORCA deu a otimização por convergida porque um critério ficou bem abaixo da tolerância; "
    + "algum outro critério pode passar dela, e isso é esperado nessa classe.",
  "tudo menos a energia": "O ORCA deu a otimização por convergida com tudo dentro da tolerância, menos a variação de energia.",
  "convergiu, classe não identificada": "O ORCA avisou que convergiu, mas sem uma mensagem de classe conhecida; confira a tabela.",
  "não convergiu": "O ORCA não imprimiu o aviso de convergência; a tabela mostra o último ciclo lido.",
};

// Resíduos pequenos (1e-6) pedem expoente; vírgula decimal e "−" como o resto do painel.
const sci = (v) => (typeof v === "number" && Number.isFinite(v)
  ? v.toExponential(2).replace(".", ",").replace(/^-/, "−") : "—");

export function closureTable(r) {
  const c = r.metadata?.optimization_closure;
  if (!c || typeof c !== "object" || !c.closure) return null;
  const rows = Array.isArray(c.criteria) ? c.criteria : [];
  return h("div", { style: { marginTop: "14px" } },
    h("h3", {}, "Fechamento da otimização"),
    h("p", {}, "Classe: ", h("strong", {}, closureLabel(c)), ". ", CLOSURE_MEANING[c.closure] || ""),
    h("p", { class: "small muted" }, "Lida da saída do ORCA: última tabela \"Geometry convergence\" e a mensagem antes do "
      + "aviso de convergência. Só informa; o estado do cálculo não muda. Unidades do ORCA: energia em Eh, gradiente em "
      + "Eh/bohr, passo em bohr."),
    c.message ? h("p", { class: "small" }, "Texto do ORCA: ", h("span", { class: "mono small" }, c.message)) : null,
    rows.length ? table([
      { label: "Critério", render: (x) => h("span", { class: "mono small" }, x.item) },
      { label: "Valor", class: "num", render: (x) => sci(x.value) },
      { label: "Tolerância", class: "num", render: (x) => sci(x.tolerance) },
      { label: "Múltiplo da tolerância", class: "num", title: "|valor| ÷ tolerância; acima de 1 = fora da tolerância",
        render: (x) => comma(x.ratio, 2) },
      { label: "Atendido", render: (x) => (x.converged ? "sim" : h("span", { class: "badge warn" }, "não")) },
    ], rows) : h("p", { class: "small muted" }, "Tabela de critérios não encontrada na saída."));
}

// Venustas (#98 r1, sugestão 2): a leitura rápida fica na tela, sem abrir o PRODUCAO.md.
export const SENS_READING = "Diferença dos diedros perto de zero e energia perto de zero: as duas partidas caíram na mesma "
  + "forma. Diferença grande com energia negativa: a partida deslocada achou uma forma de menor energia, e a geometria "
  + "aceita não é a melhor disponível.";

// Teste de sensibilidade à partida (pedido 0320, item 7): sempre deslocada − controle, nunca contra a geometria aceita.
export function sensitivityText(r) {
  const s = r.start_sensitivity;
  if (!s) return null;
  if (s.state !== "ok") return `Não concluído: ${s.note || "sem relatório"}.`;
  // Venustas (#98 r1): vírgula decimal e sinal de menos "−", como as linhas vizinhas do painel.
  // Censor (#98 r1): sem notação exponencial (fmt usa toExponential abaixo de 1e-3); o valor já vem arredondado.
  const num = (v, d) => (typeof v === "number" && Number.isFinite(v)
    ? String(Number(v.toFixed(d))).replace(".", ",").replace(/^-/, "−") : "—");
  const signed = (v, d) => v == null ? "—" : `${v > 0 ? "+" : ""}${num(v, d)}`;
  const n = s.n_torsions == null ? "" : ` ${s.n_torsions === 1 ? "na torção" : `nas ${s.n_torsions} torções`} do esqueleto`;
  return `Partida deslocada ${num(s.shift_deg, 1)}°${n}, reotimizada ao lado de um controle (a geometria aceita `
    + `reotimizada na mesma máquina e versão). Diedros do esqueleto: diferença média ${num(s.dihedral_mean_abs_deg, 2)}° `
    + `(máxima ${num(s.dihedral_max_abs_deg, 2)}°). Deslocada − controle: energia ${signed(s.delta_energy_kcal_mol, 3)} `
    + `kcal/mol, gap ${signed(s.delta_gap_eV, 4)} eV.`;
}

// Concluído: a frase e a dica "como ler"; não concluído: só o motivo.
export const sensitivityCell = (r) => (r.start_sensitivity?.state === "ok"
  ? [sensitivityText(r), " ", helpTip(SENS_READING, "como ler")] : sensitivityText(r));

async function showRun(uid) {
  const r = await api.get(`/api/runs/${uid}`);
  const resultsTable = table([
    { label: "Propriedade", render: (x) => {
      const note = resultNote(r.module, x.key, r.results, r.states);
      return h("span", {}, h("span", { class: "mono small" }, x.key), note ? h("span", { class: "small muted", style: { display: "block" } }, note) : null);
    } },
    { label: "Valor", class: "num", render: (x) => fmt(x.value, 5) },
    { label: "Unidade", render: (x) => x.unit || "" },
    { label: "Status", render: (x) => x.status === "ok" ? "" : h("span", { class: "badge warn", title: `${x.reason_type || ""} ${x.reason || ""}` }, "ausente") },
    { label: "Origem", render: (x) => h("span", { class: "small muted" }, hidePaths(x.derived_from || x.source_file || (x.reason ? x.reason.slice(0, 80) : ""))) },
  ], r.results);
  const spectrumHost = h("div");
  openModal(
    h("h2", {}, `${moduleName(r.module)} · ${r.polymer} N=${r.n_units}`),
    h("p", {}, badge(r.status), methodBadge(r), geometryBadge(r), sameLevelBadge(r), " ", h("span", { class: "mono small" }, r.uid), " · ", r.mode === "computed" ? "calculado no PolyCalc" : "importado"),
    [...r.errors.map((e) => h("div", { class: "callout fail" }, hidePaths(e))), ...r.warnings.map((w) => h("div", { class: "callout warn" }, hidePaths(w)))],
    h("div", { class: "grid two", style: { marginTop: "12px" } },
      h("div", {}, h("h3", {}, "Proveniência"), h("dl", { class: "kv" },
        h("dt", {}, "Protocolo"), h("dd", { class: "mono small" }, r.protocol_signature || "—"),
        h("dt", {}, "Geometria"), h("dd", {}, geometryText(r)),
        ...(r.start_sensitivity ? [h("dt", {}, "Sensibilidade à partida"),
          h("dd", {}, sensitivityCell(r))] : []),
        h("dt", {}, "Software"), h("dd", {}, hideJson(r.software)),
        h("dt", {}, "Parâmetros"), h("dd", { class: "mono small" }, hideJson(r.parameters)),
        // R5 (privacidade): só o fim do caminho; o começo traz o nome do usuário da máquina (capturas para artigo).
        h("dt", {}, "Pasta"), h("dd", { class: "mono small" }, hidePaths(r.source_dir) || "—"))),
      h("div", {}, h("h3", {}, "Arquivos"), table([
        { label: "Papel", key: "role" },
        { label: "Arquivo", render: (f) => h("span", { class: "mono small", title: hidePaths(f.original_path) }, f.original_path.split(/[/\\]/).pop()) },
        { label: "SHA-256", render: (f) => h("span", { class: "mono small", title: f.sha256 || "" }, (f.sha256 || "").slice(0, 12)) },
      ], r.files, { empty: "Sem arquivos (cálculo interno)." }))),
    r.metadata && Object.keys(r.metadata).length ? h("details", { class: "advanced" }, h("summary", {}, "Metadados extraídos das saídas"),
      h("pre", { class: "log" }, hideJson(r.metadata, 2))) : null,
    sameLevelTable(r),
    closureTable(r),
    spectrumHost,
    h("h3", { style: { marginTop: "14px" } }, `Resultados (${r.results.length})`), resultsTable,
  );
  if (r.states.length) {
    try {
      const sp = await api.get(`/api/runs/${uid}/spectrum`);
      mount(spectrumHost, h("h3", { style: { marginTop: "14px" } }, `Espectro (${r.states.length} estados)`), spectrumChart(sp), h("p", { class: "small muted" }, sp.note));
    } catch { /* sem espectro */ }
  }
}

// ---------------------------------------------------------------------------
// Aba Datasets
// ---------------------------------------------------------------------------

// Módulo ainda sem resultado no estudo: em vez de dizer onde ir, leva até lá.
// Descritores saem da aba Oligômeros; o resto que o PolyCalc calcula roda pelo Novo cálculo; o importado vem da aba Cálculos.
// Etapas quânticas (xTB, sTDA, DFT, TD-DFT) têm os dois caminhos: rodar pelo pipeline ou importar saída já calculada.
// Revisão de UX: cada link leva o nome do módulo no aria-label (as linhas repetem o mesmo texto de link).
function missingResultLink(m, project, sends = [], pipes = [], ended = null) {
  const link = (href, text) => {
    const a = h("a", { class: "small", href }, `${text} →`);
    a.setAttribute("aria-label", `${text}: ${m.name}`);
    return a;
  };
  if (["rdkit", "mordred"].includes(m.id)) return link(`#/p/${project.uid}/oligomers`, "Calcular na aba Oligômeros");
  if (presentationMode()) {  // modo apresentação: sem Novo cálculo; só o caminho de importar, quando existe
    return m.mode === "compute" ? h("span", { class: "small muted" }, "—") : link(`#/p/${project.uid}/calculations`, "Importar na aba Cálculos");
  }
  // R7 (M2): com um envio do estudo no computador de cálculo, não manda rodar de novo o que já está rodando.
  const running = sends.find((p) => (p.enabled_stages || []).includes(m.id));
  if (running) {
    return h("span", { class: "row small" }, `${sendStatusLabel(running)}:`,
      h("button", { type: "button", class: "link small", "aria-label": `Abrir o envio: ${m.name}`, "data-focus": `send:${m.id}`,
        onclick: () => showPipeline(running.uid) }, "Abrir o envio"));
  }
  // Venustas (#59 r2): envio sem confirmação (pode estar rodando) ou que terminou com a aba aberta (o resultado pode já
  // ter chegado): não manda rodar de novo; leva ao envio.
  const unsure = pipes.find((p) => p.project_uid === project.uid && sendUnconfirmed(p) && (p.enabled_stages || []).includes(m.id));
  const other = unsure || ended;
  if (other) {
    const text = unsure ? "Envio não confirmado, pode estar rodando." : other.status === "failed" ? "O cálculo falhou."
      : sendOutcome(other) ? `Cálculo ${sendOutcome(other)}: recarregue a página para ver.` : "O envio mudou: recarregue a página para ver.";
    return h("span", { class: "row small" }, text,
      h("button", { type: "button", class: "link small", "aria-label": `Abrir o envio: ${m.name}`, "data-focus": `send:${m.id}`,
        onclick: () => showPipeline(other.uid) }, "Abrir o envio"));
  }
  if (m.mode === "compute") return link("#/", "Rodar em Novo cálculo");
  return h("span", { class: "row small" }, link("#/", "Rodar em Novo cálculo"), link(`#/p/${project.uid}/calculations`, "Importar na aba Cálculos"));
}

// R7 (M7): só o XLSX que levou a faixa (marca gravada na exportação) ganha o aviso. Módulo escolhido não basta: as
// colunas _in_window podem ter saído (escolha de colunas, matriz limpa, sem resultado) e arquivos antigos não a têm.
export function hasSpectrum(d) {
  return Boolean(d && d.report && d.report.window_note);
}

async function tabDatasets(project, body) {
  const [datasets, protocols, monomers, pipes] = await Promise.all([
    api.get(`/api/projects/${project.uid}/datasets`), api.get(`/api/projects/${project.uid}/protocols`), api.get(`/api/projects/${project.uid}/monomers`),
    api.get("/api/pipeline?limit=50").catch(() => []),
  ]);
  const sends = liveSends(pipes, project.uid);
  // Venustas (#59 r1): o cartão e as células "Calculando…: Abrir o envio" se releem sozinhos; o que a pessoa marcou
  // nesta aba (módulos, N, colunas) não é redesenhado.
  const linkHosts = [];
  // Envio que terminou com a aba aberta: o resultado pode ter chegado e a aba não sabe; não manda rodar de novo
  // (Censor e Venustas, #59 r2). ``seen``: módulo → o envio que a célula estava mostrando.
  const seen = new Map();
  const liveFor = (list, m) => list.find((p) => (p.enabled_stages || []).includes(m.id));
  const sendsBlock = liveSendsBlock(project.uid, pipes, { pollers: state.pollers, onChange: (now, all) =>
    linkHosts.forEach(([m, host]) => {
      const live = liveFor(now, m);
      if (live) seen.set(m.id, live.uid);
      const ended = live ? null : all.find((p) => p.uid === seen.get(m.id)) || null;
      keepFocus(host, () => mount(host, missingResultLink(m, project, now, all, ended)));
    }) });
  const usable = state.modules.filter((m) => m.mode !== "planned");
  const modeOligo = h("input", { type: "radio", name: "mode", value: "oligomer", checked: true });
  const modePoly = h("input", { type: "radio", name: "mode", value: "polymer" });
  const variants = [...new Set(monomers.map((m) => m.variant))];
  const variantChecks = variants.map((v) => h("label", { class: "check" }, h("input", { type: "checkbox", value: v, checked: true }), v));
  const nUnits = h("input", { value: "1-4" });
  const identN = h("input", { type: "number", min: 1, value: 1, style: { width: "80px" } });
  const clean = h("input", { type: "checkbox" });
  const structCols = h("input", { type: "checkbox", checked: true });
  const name = h("input", { value: "dataset" });
  const previewHost = h("div");
  // E21: agrupamento, colunas escolhidas uma a uma e alertas.
  const sortSel = h("select", {}, h("option", { value: "polymer" }, "por sistema (polímero)"), h("option", { value: "n_units" }, "por tamanho de cadeia (N)"));
  let selectedCols = null;  // null = todas
  const columnsHost = h("div");
  const alertsHost = h("div");

  const linkCell = (m) => {
    const live = liveFor(sends, m);
    if (live) seen.set(m.id, live.uid);
    const host = h("span", {}, missingResultLink(m, project, sends, pipes));
    linkHosts.push([m, host]);
    return host;
  };
  const defaultN = { rdkit: 2, mordred: 2, xtb: 4, stda: 1, tddft: 1, dft: 1 };
  const moduleRows = usable.map((m) => {
    const check = h("input", { type: "checkbox", checked: m.id === "rdkit" });
    const n = h("input", { type: "number", min: 1, value: defaultN[m.id] || 1, style: { width: "70px" } });
    const protos = protocols[m.id] || [];
    const proto = h("select", {}, h("option", { value: "" }, protos.length > 1 ? "⚠ todos (protocolos diferentes)" : "todos"),
      protos.map((p) => h("option", { value: p.protocol }, `${p.protocol.slice(0, 90)} (${p.n_runs} exec., N ${p.n_units.join(",")})`)));
    return { id: m.id, check, n, proto, row: h("tr", {},
      h("td", {}, h("label", { class: "check", style: { margin: 0 } }, check, m.name)),
      h("td", { class: "n-col" }, n),
      h("td", {}, protos.length ? proto : linkCell(m))) };
  });

  const syncMode = () => {
    const poly = modePoly.checked;
    body.querySelectorAll(".n-col").forEach((el) => (el.style.visibility = poly ? "visible" : "hidden"));
    nUnits.closest(".field").hidden = poly;
    identN.closest(".field").hidden = !poly;
  };
  const config = () => ({
    name: name.value || "dataset",
    mode: modePoly.checked ? "polymer" : "oligomer",
    variants: variantChecks.map((l) => l.querySelector("input")).filter((i) => i.checked).map((i) => i.value),
    n_units: modePoly.checked ? null : parseNList(nUnits.value),
    identifier_n: Number(identN.value) || 1,
    modules: moduleRows.filter((r) => r.check.checked).map((r) => ({ module: r.id, n_units: modePoly.checked ? Number(r.n.value) : null, protocol: r.proto.value || null })),
    clean: clean.checked ? "notebook" : null,
    include_structure_columns: structCols.checked,
    sort: sortSel.value,
    columns: selectedCols ? [...selectedCols] : null,
  });

  const previewBtn = h("button", { class: "secondary" }, "Pré-visualizar");
  const exportBtn = h("button", {}, "Exportar CSV + XLSX");
  previewBtn.addEventListener("click", async () => {
    const res = await guard(() => api.post(`/api/projects/${project.uid}/datasets/preview`, config()), previewBtn);
    if (!res) return;
    drawAlerts(res.report.alerts);
    if (res.catalog) drawColumns(res.catalog);
    // Mostra primeiro identificação + features; SMILES e uids longos ficam no fim (estão no arquivo exportado).
    const lead = ["polymer", "variant", "n_units", "inchikey"];
    const trailing = /(smiles|_uid$|^tail_atom_idx$|^head_atom_idx$|^project$|^end_groups$|inchikey_status|inchikey_n_units)/;
    const ordered = [...lead.filter((c) => res.columns.includes(c)),
      ...res.columns.filter((c) => !lead.includes(c) && !trailing.test(c)),
      ...res.columns.filter((c) => !lead.includes(c) && trailing.test(c))];
    const cols = ordered.slice(0, 40);
    mount(previewHost,
      h("p", {}, h("strong", {}, `${res.n_rows} linhas × ${res.n_columns} colunas`), ` · ${res.report.n_feature_columns} features · ${res.report.missing_cells} células ausentes`,
        res.n_columns > 40 ? h("span", { class: "muted" }, " (mostrando 40 colunas)") : null),
      res.report.warnings.length ? h("div", { class: "callout warn" }, h("ul", {}, res.report.warnings.map((w) => h("li", {}, w)))) : null,
      res.report.cleaning ? h("div", { class: "callout", style: { marginTop: "8px" } }, `Matriz limpa: ${res.report.cleaning.retained} features mantidas, ${res.report.cleaning.dropped} removidas `, JSON.stringify(res.report.cleaning.dropped_by_status)) : null,
      h("div", { style: { marginTop: "10px" } }, table(cols.map((c) => ({ label: c, render: (row) => {
        const v = row[c];
        return typeof v === "number" ? h("span", { class: "mono small" }, fmt(v)) : h("span", { class: "small clip", title: v ?? "" }, v ?? "—");
      } })), res.rows)));
  });
  exportBtn.addEventListener("click", async () => {
    const res = await guard(() => api.post(`/api/projects/${project.uid}/datasets`, config()), exportBtn);
    if (res) { toast(`Dataset ${res.uid} exportado.`); route(); }
  });

  const ALERT_LABEL = { ALL_MISSING: "sem nenhum valor", HAS_MISSING: "incompletas", CONSTANT: "invariantes", CONSTANT_WITH_MISSING: "incompletas e invariantes" };
  function drawAlerts(alerts) {
    if (!alerts || (!alerts.columns.length && !alerts.rows.length)) { mount(alertsHost, h("div", { class: "ok-line" }, "✓ Nenhuma coluna incompleta ou invariante.")); return; }
    const byStatus = {};
    for (const a of alerts.columns) (byStatus[a.status] ||= []).push(a);
    mount(alertsHost, h("div", { class: "callout warn stack" },
      h("strong", {}, "Alertas da tabela"),
      Object.entries(byStatus).map(([st, list]) => h("details", {}, h("summary", {}, `${list.length} coluna(s) ${ALERT_LABEL[st] || st}`),
        h("p", { class: "small" }, list[0].text), h("div", { class: "small mono wrap-list" }, list.map((a) => a.column).join(", ")))),
      alerts.rows.length ? h("details", {}, h("summary", {}, `${alerts.rows.length} linha(s) sem algum módulo`),
        h("ul", { class: "small" }, alerts.rows.slice(0, 60).map((r) => h("li", {}, `${r.polymer} (${r.variant})${r.n_units ? ` N=${r.n_units}` : ""}: sem ${r.missing.join(", ")}`)))) : null,
      h("p", { class: "small muted" }, "Marque \"Matriz limpa\" para tirar essas colunas da exportação, ou desmarque-as abaixo.")));
  }
  function drawColumns(catalog) {
    const fixed = new Set(["polymer", "variant", "n_units"]);
    const groups = {};
    for (const c of catalog) {
      if (fixed.has(c.column)) continue;
      const key = c.kind === "provenance" ? `${c.family} · proveniência` : c.family;
      (groups[key] ||= []).push(c.column);
    }
    const current = selectedCols || new Set(catalog.map((c) => c.column));
    const search = h("input", { placeholder: "filtrar colunas (ex.: HOMO, gap, f_osc)", oninput: () => {
      const q = search.value.toLowerCase();
      columnsHost.querySelectorAll("label[data-col]").forEach((l) => { l.hidden = q && !l.dataset.col.toLowerCase().includes(q); });
    } });
    const famBlocks = Object.entries(groups).map(([fam, cols]) => {
      const boxes = cols.map((c) => h("input", { type: "checkbox", value: c, checked: current.has(c) }));
      const all = h("input", { type: "checkbox", checked: boxes.every((b) => b.checked), onchange: () => { boxes.forEach((b) => (b.checked = all.checked)); } });
      return h("details", { class: "col-family" },
        h("summary", {}, h("label", { class: "row small", onclick: (e) => e.stopPropagation() }, all, h("strong", {}, fam)), h("span", { class: "muted small" }, ` ${cols.length} coluna(s)`)),
        h("div", { class: "col-grid" }, cols.map((c, i) => h("label", { class: "row small", "data-col": c }, boxes[i], h("span", { class: "mono" }, c)))));
    });
    const apply = h("button", { class: "secondary", onclick: () => {
      const chosen = [...columnsHost.querySelectorAll(".col-grid input:checked")].map((b) => b.value);
      selectedCols = chosen.length === catalog.length - fixed.size ? null : new Set(chosen);
      previewBtn.click();
    } }, "Aplicar colunas e pré-visualizar");
    mount(columnsHost, h("div", { class: "card stack", style: { marginTop: "12px" } },
      h("h3", { style: { margin: 0 } }, "Colunas da tabela", helpTip("Marque uma família inteira (RDKit, Mordred, xTB…) ou abra a família e escolha coluna a coluna. Polímero, variante e N sempre vão, para cada linha continuar identificada.", "colunas da tabela")),
      h("p", { class: "small muted" }, "Cada linha é um sistema (ou um sistema em cada N). Polímero, variante e N sempre vão. Escolha o resto por família ou uma a uma."),
      search, famBlocks,
      h("div", { class: "row" }, apply, h("button", { class: "ghost", onclick: () => { selectedCols = null; previewBtn.click(); } }, "Voltar a todas"))));
  }

  [modeOligo, modePoly].forEach((r) => r.addEventListener("change", syncMode));
  mount(body,
    sendsBlock,
    h("div", { class: "grid split-3-2" },
      h("div", { class: "card stack" },
        h("h2", {}, "Montar dataset"),
        h("div", {}, h("label", {}, "Uma linha por…"),
          h("label", { class: "check" }, modeOligo, "oligômero (estrutura molecular)"),
          h("label", { class: "check" }, modePoly, "polímero, escolhendo o N de cada módulo")),
        h("div", {}, h("label", {}, "Variantes"), variantChecks.length ? variantChecks : h("span", { class: "muted small" }, "sem unidades")),
        h("div", { class: "field-row" },
          h("div", { class: "field" }, h("label", {}, "N incluídos"), nUnits),
          h("div", { class: "field", hidden: true }, h("label", {}, "N do InChIKey exportado"), identN)),
        h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Módulo / família"), h("th", { class: "n-col" }, "N"), h("th", {}, "Protocolo"))),
          h("tbody", {}, moduleRows.map((r) => r.row)))),
        // R7 (M7): o λmax tem duas leituras; quem monta a tabela precisa saber qual vai em cada coluna. Venustas (#61 r1):
        // só quando o estudo tem espectro (protocols traz só módulos com execução válida no estudo).
        SPECTRUM_MODULES.some((id) => (protocols[id] || []).length) ? h("p", { class: "small muted" },
          "Espectro (sTDA, TD-DFT): as colunas terminadas em _in_window usam só os estados entre 250 e 1200 nm. O λmax do resumo (aba Resultados) usa todos os estados; nos tamanhos pequenos os dois podem diferir.") : null,
        h("label", { class: "check" }, clean, "Matriz limpa: remover colunas com ausências ou invariantes (regra do notebook; o relatório lista o que saiu)"),
        h("label", { class: "check" }, structCols, "Incluir SMILES e átomos de conexão"),
        h("div", { class: "field" }, h("label", {}, "Agrupar as linhas", helpTip("Por sistema: as linhas de um mesmo polímero ficam juntas (N = 1, 2, 3…). Por tamanho de cadeia: todos os polímeros com N = 1, depois N = 2… Muda só a ordem das linhas, não os valores.", "agrupar as linhas")), sortSel),
        h("div", { class: "row" }, h("div", { style: { flex: 1 } }, h("label", {}, "Nome do dataset"), name)),
        h("div", { class: "callout small" }, "Valores ausentes ficam vazios (nunca zero). Cada linha leva o uid da execução de origem; o XLSX inclui dicionário de colunas, proveniência e auditoria das features."),
        h("div", { class: "row end" }, previewBtn, exportBtn)),
      h("div", { class: "card" }, h("h2", {}, "Datasets exportados"),
        table([
          { label: "Dataset", render: (d) => h("div", {}, h("strong", {}, d.name), h("div", { class: "mono small muted" }, d.uid)) },
          { label: "Tamanho", class: "num", render: (d) => `${d.n_rows} × ${d.n_columns}` },
          { label: "Arquivos", render: (d) => h("span", {}, h("a", { href: `/api/datasets/${d.uid}/download/csv` }, "CSV"), " · ", h("a", { href: `/api/datasets/${d.uid}/download/xlsx` }, "XLSX"),
            // R7 (M7, opção a do Nexus): as linhas da aba "sobre" num arquivo à parte; datasets antigos não têm.
            d.files && d.files.sobre ? [" · ", h("a", { href: `/api/datasets/${d.uid}/download/sobre`,
              title: "Data, versão, configuração e avisos da exportação, com a faixa de comprimento de onda quando houver (as mesmas linhas da aba sobre do XLSX)" }, "Sobre (JSON)")] : null,
            // Pedido 0812: proveniência por cálculo (versões, convergência, fórmula esperada × obtida); datasets antigos não têm.
            d.files && d.files.proveniencia ? [" · ", h("a", { href: `/api/datasets/${d.uid}/download/proveniencia`,
              title: "Um cálculo por linha: versão do PolyCalc, programa e versão, nível de convergência e fórmula esperada × obtida (as mesmas colunas da aba proveniencia do XLSX)" }, "Proveniência (CSV)")] : null,
            // R7 (M7), decisão do Nexus (opção c): o CSV não leva a faixa nem o dicionário; quem baixa só ele precisa saber onde estão.
            hasSpectrum(d) ? h("span", { class: "small muted", style: { display: "block" } }, d.files && d.files.sobre
              ? "A faixa de comprimento de onda está no XLSX (aba sobre) e no Sobre (JSON); a descrição das colunas, só no XLSX (aba colunas)."
              : "A faixa de comprimento de onda e a descrição das colunas estão no XLSX (abas colunas e sobre).") : null) },
          { label: "Data", render: (d) => fmtDate(d.created_at) },
        ], datasets, { empty: "Nenhum dataset exportado." }))),
    h("div", { class: "card" }, h("h2", {}, "Pré-visualização"), alertsHost, previewHost, columnsHost));
  mount(previewHost, h("div", { class: "empty" }, "Configure e clique em “Pré-visualizar”."));
  syncMode();
}

boot();
