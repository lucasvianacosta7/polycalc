// UX v2, lote 2: lista "Execuções" e janela do pipeline num DOM mínimo, com API falsa de dados SINTÉTICOS.
// Revisão IRIS do lote 2: "Ver resultados" só com execução registrada, nome no aria-label e foco do teclado mantido
// quando a leitura periódica volta (sem redesenho se nada mudou; com redesenho, o foco volta ao elemento equivalente).
// Uso: node ux2_pipeline.mjs <pasta web/assets>  → imprime um JSON com o que a tela fez (temporizadores, links, colunas).
import { pathToFileURL } from "node:url";
import path from "node:path";

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  append(...items) {
    for (const item of items) {
      if (item === null || item === undefined || item === false) continue;
      const n = item instanceof Node ? item : new Text(String(item));
      n.parentNode = this; this.childNodes.push(n);
    }
  }
  replaceChildren(...items) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...items); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n.root === true; }
}
class Text extends Node { constructor(t) { super(); this.data = t; } get textContent() { return this.data; } }
class Element extends Node {
  constructor(tag) { super(); this.tagName = tag; this.attributes = {}; this.listeners = {}; this.style = {}; this.hidden = false; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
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
  contains(n) { while (n) { if (n === this) return true; n = n.parentNode; } return false; }
  querySelector(sel) {
    const m = /^\[data-focus="(.*)"\]$/.exec(sel);
    return m ? walk(this).find((e) => e.getAttribute("data-focus") === m[1]) || null : null;
  }
  querySelectorAll() { return []; }
  focus() { document.activeElement = this; }
  remove() { if (this.parentNode) { this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); this.parentNode = null; } }
}
globalThis.Node = Node;
globalThis.HTMLElement = Element;
const body = new Element("body"); body.root = true;
const modal = new Element("div"); modal.root = true; modal.hidden = true;
const modalBody = new Element("div"); modal.append(modalBody);
const card = new Element("div");
modal.querySelector = () => card;
let modalMounts = 0;
const realReplace = modalBody.replaceChildren.bind(modalBody);
modalBody.replaceChildren = (...items) => { modalMounts++; realReplace(...items); };
globalThis.document = {
  body, createElement: (tag) => new Element(tag), createElementNS: (_ns, tag) => new Element(tag), createTextNode: (t) => new Text(t),
  addEventListener() {}, querySelector: () => null, activeElement: null, documentElement: new Element("html"),
  getElementById: (id) => (id === "modal" ? modal : id === "modal-body" ? modalBody : new Element("div")),
};
globalThis.window = { dispatchEvent() {}, addEventListener() {} };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };

// ---- temporizadores controlados pelo teste ----
const timers = new Map();
let nextId = 1;
globalThis.setTimeout = (fn, ms) => { const id = nextId++; timers.set(id, { fn, ms }); return id; };
globalThis.clearTimeout = (id) => { timers.delete(id); };
globalThis.clearInterval = (id) => { timers.delete(id); };
const settle = () => new Promise((r) => setImmediate(r));
async function fireAll() { const due = [...timers]; timers.clear(); for (const [, t] of due) await t.fn(); await settle(); await settle(); }

// ---- API falsa ----
const calls = [];
let pipeStatus = "running";
let pipeMode = "local";
let pkgDir = null;
let jobId = null;
let refreshError = null;       // mensagem do 502 de /refresh (cenário do computador de cálculo)
let remoteDir = null;          // pasta no computador de cálculo: gravada assim que o pacote é copiado (R6)
let pipeErrors = [];
let stageOverride = null;   // R7 (M3)
let stageWarn = null;       // pedido 1350: avisos por etapa (a API já manda o pior estado em stage_status)
const PIPE = () => ({ uid: "PIPE-TESTE", name: "P3HT", mode: pipeMode, status: pipeStatus, project_uid: "PRJ-TESTE",
  errors: pipeErrors, warnings: [], run_uids: pipeStatus === "running" || pipeMode === "package" ? [] : ["RUN-1", "RUN-2"], package_dir: pkgDir, remote_job_id: jobId, remote_dir: remoteDir,
  created_at: "2026-11-30T12:00:00Z", enabled_stages: ["xtb", "stda", "scan"],
  stage_warnings: stageWarn || {}, stage_status: stageOverride || { P3HT_truncated_N1: { ff: "done", xtb: "done", stda: pipeStatus === "running" ? "running" : "done", scan: "pending" } } });
function route(url) {
  calls.push(url);
  if (url.startsWith("/api/pipeline?limit=")) return [PIPE(), { ...PIPE(), uid: "PIPE-VELHO", status: "completed", run_uids: ["RUN-0"] }];
  if (url === "/api/pipeline/PIPE-TESTE") return PIPE();
  if (url === "/api/pipeline/PIPE-TESTE/tree") return pkgDir ? ["P3HT_truncated_N1/xtb/coord.xyz", "run.sh"] : [];
  if (url.startsWith("/api/pipeline/PIPE-TESTE/diagnosis")) return { diagnoses: [] };
  if (url === "/api/pipeline/PIPE-TESTE/refresh") return refreshError ? { __error: refreshError } : { overall: "running" };
  throw new Error(`rota não prevista no teste: ${url}`);
}
globalThis.fetch = async (url) => {
  if (url.endsWith("/refresh") && refreshError === "__sem_servidor") { calls.push(url); throw new TypeError("Failed to fetch"); }
  const data = route(url);
  const failed = data && data.__error;
  const b = JSON.stringify(failed ? { error: { message: data.__error } } : data);
  return { status: failed ? 502 : 200, ok: !failed, text: async () => b, json: async () => JSON.parse(b) };
};

const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };
const find = (root, pred) => walk(root).filter(pred);

const assets = path.resolve(process.argv[2]);
const { recentRuns, showPipeline } = await import(pathToFileURL(path.join(assets, "pipeline.js")).href);
const out = {};

// 1) Lista: um laço só, registrado em ctx.pollers; a troca de rota (stopPollers) não deixa temporizador.
const ctx = { pollers: new Set() };
const runs = recentRuns(ctx);
body.append(runs.host);
await runs.draw();
await runs.draw();                       // segunda leitura (ex.: depois de enviar) não soma outro laço
out.list = {
  timersAfterTwoDraws: timers.size, pollers: ctx.pollers.size,
  links: find(runs.host, (e) => e.tagName === "a").map((a) => [a.textContent, a.getAttribute("href"), a.getAttribute("aria-label")]),
};
for (const id of ctx.pollers) clearInterval(id);   // o que app.js faz em route() → stopPollers()
ctx.pollers.clear();
out.list.timersAfterRoute = timers.size;
// Lista fora da tela (sem troca de rota registrada): o temporizador que sobrar não volta a ler.
await runs.draw();
runs.host.remove();
const before = calls.length;
await fireAll();
out.list.readsAfterDetach = calls.length - before;
out.list.timersAfterDetach = timers.size;

// 1b) Foco do teclado na lista: leitura igual não redesenha; leitura diferente redesenha e devolve o foco.
const ctx2 = { pollers: new Set() };
const runs2 = recentRuns(ctx2);
body.append(runs2.host);
await runs2.draw();
let redraws = 0;
const realList = runs2.host.replaceChildren.bind(runs2.host);
runs2.host.replaceChildren = (...items) => { redraws++; realList(...items); };
const oldLink = find(runs2.host, (e) => e.getAttribute("data-focus") === "results:PIPE-VELHO")[0];
oldLink.focus();
await fireAll();                                   // mesma resposta da API
out.focus = { list: { sameRedraws: redraws, sameFocused: document.activeElement === oldLink } };
pipeStatus = "collecting";                         // a resposta muda (estado do pipeline que roda)
await fireAll();
out.focus.list.changedRedraws = redraws;
out.focus.list.changedFocusKey = document.activeElement && document.activeElement.getAttribute("data-focus");
out.focus.list.changedFocusIsNew = document.activeElement !== oldLink && document.activeElement.isConnected;
for (const id of ctx2.pollers) clearInterval(id);
ctx2.pollers.clear();
runs2.host.remove();
pipeStatus = "running";
document.activeElement = null;

// 2) Janela do pipeline: link para os gráficos, coluna scan, e atualização sem reabrir.
await showPipeline("PIPE-TESTE");
await settle();
const ths = () => find(modalBody, (e) => e.tagName === "th").map((e) => e.textContent);
const liveRoot = find(modalBody, (e) => e.className === "pipeline-live")[0];
out.modal = {
  columns: ths(), mounts: modalMounts,
  results: find(modalBody, (e) => e.tagName === "a" && e.textContent === "Ver resultados").map((a) => a.getAttribute("href")),
  timers: timers.size,
};
pipeStatus = "completed";
await fireAll();                         // a leitura de 3 s chega com o pipeline concluído
out.modal.after = {
  mounts: modalMounts, sameLiveRoot: find(modalBody, (e) => e.className === "pipeline-live")[0] === liveRoot,
  badge: find(modalBody, (e) => e.tagName === "span" && e.className.startsWith("badge")).map((e) => e.textContent)[0],
  runsText: find(modalBody, (e) => e.tagName === "span" && e.textContent.includes("execuções registradas")).map((e) => e.textContent),
  timers: timers.size,               // concluído: o laço para sozinho
  results: find(modalBody, (e) => e.tagName === "a" && e.textContent === "Ver resultados").map((a) => [a.getAttribute("href"), a.getAttribute("aria-label")]),
};
// Foco na janela: com execuções registradas e o pipeline ainda coletando, a leitura de 3 s não recria o link focado.
pipeStatus = "collecting";
await showPipeline("PIPE-TESTE");
await settle();
const modalLink = find(modalBody, (e) => e.getAttribute("data-focus") === "results")[0];
modalLink.focus();
await fireAll();
out.focus.modal = { linkKept: modalLink.isConnected && document.activeElement === modalLink, timers: timers.size };
timers.clear();
document.activeElement = null;
// Janela fechada com o pipeline rodando: o laço não lê de novo.
pipeStatus = "running";
await showPipeline("PIPE-TESTE");
modal.hidden = true;
const b2 = calls.length;
await fireAll();
out.modal.readsAfterClose = calls.length - b2;
// Sprint leigo R1, item 4: modo pacote. O pacote fica pronto enquanto a janela está aberta: o botão de baixar, os
// passos e a lista de arquivos aparecem pela leitura de 3 s, sem reabrir a janela.
modal.hidden = false;
timers.clear();
pipeMode = "package"; pipeStatus = "preparing"; pkgDir = null;
await showPipeline("PIPE-TESTE");
await settle();
const downloads = () => find(modalBody, (e) => e.tagName === "a" && (e.getAttribute("href") || "").endsWith("/download")).map((a) => a.textContent);
const mountsBefore = modalMounts;
out.pkg = { before: { downloads: downloads(), text: modalBody.textContent.includes("Pacote pronto") } };
pipeStatus = "ready"; pkgDir = "/pacotes/PIPE-TESTE";
await fireAll();
out.pkg.after = {
  reopened: modalMounts !== mountsBefore, downloads: downloads(),
  ready: modalBody.textContent.includes("Pacote pronto: falta calcular"),
  missing: find(modalBody, (e) => e.tagName === "td" && e.textContent === "falta calcular").length,
  files: find(modalBody, (e) => e.tagName === "summary").map((e) => e.textContent),
  zipInput: find(modalBody, (e) => e.tagName === "input" && e.getAttribute("type") === "file").length,
};
// Sprint leigo R1, PR B r2: job no computador de cálculo. A janela consulta a cada 30 s; para no primeiro erro que não
// é "fora do ar" (chave recusada) e depois de 3 "fora do ar" seguidos, e diz o motivo.
const remoteRun = async (error) => {
  timers.clear();
  pipeMode = "remote"; pipeStatus = "submitted"; pkgDir = null; jobId = "4242"; refreshError = error;
  await showPipeline("PIPE-TESTE");
  await settle();
  const res = { delays: [...timers.values()].map((t) => t.ms), refreshes: 0 };
  for (let i = 0; i < 5 && timers.size; i += 1) {
    const before = calls.filter((c) => c.endsWith("/refresh")).length;
    await fireAll();
    res.refreshes += calls.filter((c) => c.endsWith("/refresh")).length - before;
  }
  res.timersLeft = timers.size;
  res.stopped = modalBody.textContent.includes("Parei de consultar o computador de cálculo");
  res.button = find(modalBody, (e) => e.tagName === "button" && e.textContent.includes("Atualizar andamento")).length;
  return res;
};
out.remote = {
  refused: await remoteRun("Permission denied (publickey)"),
  offline: await remoteRun("Computador de cálculo fora do ar: não consegui falar com calc."),
  noServer: await remoteRun("__sem_servidor"),
};
out.remote.noServerText = modalBody.textContent.includes("o PolyCalc não respondeu") && !modalBody.textContent.includes("Failed to fetch");
// Sprint leigo R2, item 2: janela aberta antes de o job existir. O botão aparece junto com a frase que manda clicar nele.
timers.clear();
pipeMode = "remote"; pipeStatus = "preparing"; jobId = null; refreshError = null;   // ainda enviando: sem job
await showPipeline("PIPE-TESTE");
await settle();
const refreshButtons = () => find(modalBody, (e) => e.tagName === "button" && e.textContent.includes("Atualizar andamento")).length;
out.remote.lateJob = { before: refreshButtons(), phraseBefore: modalBody.textContent.includes("clique em Atualizar andamento") };
pipeStatus = "submitted"; jobId = "4242";   // o serviço grava os dois juntos
await fireAll();
out.remote.lateJob.after = refreshButtons();
out.remote.lateJob.phraseAfter = modalBody.textContent.includes("clique em Atualizar andamento");
// R6, condições da Venustas no #51: "não foi enviado" só quando o pacote não foi copiado; copiado e sem confirmação
// do início, a janela diz que não deu para confirmar (o cálculo pode estar rodando).
const failedSend = async (dir, errors = []) => {
  timers.clear();
  pipeMode = "remote"; pipeStatus = "failed"; jobId = null; remoteDir = dir; refreshError = null; pipeErrors = errors;
  await showPipeline("PIPE-TESTE");
  await settle();
  const text = modalBody.textContent;
  return { notSent: text.includes("Este cálculo não começou"), unconfirmed: text.includes("não consegui confirmar se o cálculo começou"),
    cells: [...new Set(find(modalBody, (e) => e.tagName === "td" && e.textContent.startsWith("não ")).map((e) => e.textContent))] };
};
out.r6 = {
  copied: await failedSend("/pasta/remota/PIPE-TESTE", ["Não consegui confirmar o início em calc: o pacote foi copiado, mas a máquina não respondeu"]),
  notCopied: await failedSend(null, ["Computador de cálculo fora do ar"]),
  // Censor (#51 r2), Venustas (#51 r3): sbatch recusado depois da cópia não é "pode estar rodando"; é "não começou".
  refused: await failedSend("/pasta/remota/PIPE-TESTE", ["Falha na submissão: sbatch: error: invalid partition"]),
};
// R6 (L-3, L-5, L-6): execução gravada por versão anterior (erro cru do ssh, sem pasta remota). A janela traduz o erro,
// trata como "não confirmado" e põe "Atualizar andamento" junto do aviso.
out.r6.legacy = await failedSend(null, ["TimeoutExpired: Command 'ssh exemplo' timed out after 120 seconds"]);
out.r6.legacy.plainError = modalBody.textContent.includes("não respondeu em 2 minutos ao início do cálculo");
out.r6.legacy.button = find(modalBody, (e) => e.tagName === "button" && e.textContent.includes("Atualizar andamento")).length;
out.r6.copiedButton = (await failedSend("/pasta/remota/PIPE-TESTE", ["Não consegui confirmar o início em calc: sem resposta"]),
  find(modalBody, (e) => e.tagName === "button" && e.textContent.includes("Atualizar andamento")).length);
pipeErrors = [];
// R7 (M3): janela de um envio rodando no computador de cálculo: selo com o rótulo do envio; etapa que não rodou é
// "Aguardando", sem esconder "Falhou" nem "Pulada".
timers.clear();
pipeMode = "remote"; pipeStatus = "running"; jobId = "4242"; remoteDir = "/pasta/remota/PIPE-TESTE"; refreshError = null;
stageOverride = { P3HT_truncated_N1: { ff: "done", xtb: "running", stda: "failed", scan: "pending" }, P3HT_truncated_N2: { ff: "done", xtb: "skipped", stda: "skipped", scan: "pending" } };
await showPipeline("PIPE-TESTE");
await settle();
out.m3 = { badge: find(modalBody, (e) => e.tagName === "span" && e.className.startsWith("badge")).map((e) => e.textContent)[0],
  cells: [...new Set(find(modalBody, (e) => e.tagName === "td").map((e) => e.textContent))] };
stageOverride = null; timers.clear();
// R7 (L2, L9): envio ao computador de cálculo coletando, com execuções e pacote gravados: nem "Ver resultados" nem
// "Baixar pacote" antes de terminar; concluído, os dois aparecem e o botão "Atualizar andamento" some.
const remoteLinks = async (status) => {
  timers.clear();
  pipeMode = "remote"; pipeStatus = status; jobId = "4242"; remoteDir = "/pasta/remota/PIPE-TESTE"; pkgDir = "/pacotes/PIPE-TESTE"; refreshError = null;
  await showPipeline("PIPE-TESTE");
  await settle();
  const anchors = find(modalBody, (e) => e.tagName === "a").map((a) => a.textContent);
  const res = { results: anchors.filter((t) => t === "Ver resultados").length, download: anchors.filter((t) => t.includes("Baixar pacote")).length,
    refresh: find(modalBody, (e) => e.tagName === "button" && e.textContent.includes("Atualizar andamento")).length,
    subtitle: modalBody.textContent.includes("· nº 4242 no computador de cálculo") && !modalBody.textContent.includes("job 4242") };
  const lst = recentRuns({ pollers: new Set() });
  await lst.draw();
  res.listResults = find(lst.host, (e) => e.tagName === "a" && e.textContent === "Ver resultados" && e.getAttribute("data-focus") === "results:PIPE-TESTE").length;
  timers.clear();
  return res;
};
out.l2 = {};
for (const st of ["preparing", "submitted", "running", "collecting", "completed", "completed_with_warnings"]) out.l2[st] = await remoteLinks(st);
// Censor (#64, 5): com a janela aberta, o envio termina e a próxima leitura recria os links (chave com remoteBusy).
{
  timers.clear();
  pipeMode = "remote"; pipeStatus = "collecting"  /* as execuções já estão registradas: só o estado muda */; jobId = "4242"; remoteDir = "/pasta/remota/PIPE-TESTE"; pkgDir = "/pacotes/PIPE-TESTE"; refreshError = null;
  await showPipeline("PIPE-TESTE");
  await settle();
  const results = () => find(modalBody, (e) => e.tagName === "a" && e.textContent === "Ver resultados").length;
  const before = results();
  const mounts = modalMounts;
  pipeStatus = "completed";
  await fireAll();
  out.l2live = { before, after: results(), redrawnWindow: modalMounts !== mounts };
  timers.clear();
}
pkgDir = null; remoteDir = null; jobId = null;
// Pedido 1350: N2 com aviso no xTB, N1 sem aviso. A etapa e o pacote mostram o aviso; a lista abre com um clique.
{
  timers.clear();
  pipeMode = "local"; pipeStatus = "completed_with_warnings";
  stageOverride = { P3HT_truncated_N1: { ff: "done", xtb: "completed", stda: "completed" },
    P3HT_truncated_N2: { ff: "done", xtb: "completed_with_warnings", stda: "completed" } };
  stageWarn = { P3HT_truncated_N2: { xtb: [{ text: "A geometria final do xTB ficou com o centro de massa fora da origem.",
    affects: "Afeta só o quadrupolo.", fix: null }] } };
  await showPipeline("PIPE-TESTE");
  await settle();
  const pp = find(modalBody, (e) => e.className === "plain-progress")[0];
  const warned = find(pp, (e) => e.tagName === "details");
  const cells = find(modalBody, (e) => e.tagName === "td").map((e) => find(e, (x) => x.tagName === "span" && x.className.startsWith("badge"))[0])
    .filter(Boolean).map((e) => [e.textContent, e.className]);
  out.stageWarn = {
    head: find(pp, (e) => e.tagName === "strong")[0].textContent,
    items: find(pp, (e) => e.className.startsWith("pp-item")).map((e) => [e.tagName, e.className]),
    summary: warned.map((d) => find(d, (e) => e.tagName === "summary")[0].textContent),
    list: warned.map((d) => find(d, (e) => e.tagName === "li").map((e) => e.textContent)),
    cells,
    packageBadge: find(modalBody, (e) => e.tagName === "span" && e.className.startsWith("badge"))[0].className,
  };
  stageWarn = { P3HT_truncated_N2: {} };          // aviso sem frase gravada: a linha diz onde olhar
  await showPipeline("PIPE-TESTE");
  await settle();
  out.stageWarn.noText = find(modalBody, (e) => e.tagName === "details" && e.className === "pp-item warning")
    .map((d) => find(d, (e) => e.tagName === "li").map((e) => e.textContent))[0];
  // Censor #100 r1, itens 2 e 3: a linha que falhou mostra as frases coletadas; caminho no texto some; o "fix" aparece.
  // Venustas sugestão 1: a lista aberta continua aberta depois do redesenho.
  stageOverride = { P3HT_truncated_N1: { ff: "done", xtb: "completed", stda: "failed" },
    P3HT_truncated_N2: { ff: "done", xtb: "completed_with_warnings", stda: "completed" } };
  stageWarn = { P3HT_truncated_N1: { stda: [{ text: "Espectro não encontrado em /home/x/pacote/P3HT_N1/02_stda.",
    affects: null, fix: null }] },
  P3HT_truncated_N2: { xtb: [{ text: "Ocupação fracionária no HOMO.", affects: null, fix: "Refaça com mais iterações." }] } };
  await showPipeline("PIPE-TESTE");
  await settle();
  const rows = () => find(find(modalBody, (e) => e.className === "plain-progress")[0], (e) => e.tagName === "details");
  out.stageWarn.failedRow = rows().map((d) => [d.className, find(d, (e) => e.tagName === "summary")[0].textContent,
    find(d, (e) => e.tagName === "li").map((e) => e.textContent)]);
  const before = rows()[1];
  before.open = true;
  before.listeners.toggle.forEach((fn) => fn({ target: before }));
  await showPipeline("PIPE-TESTE");
  await settle();
  out.stageWarn.keptOpen = rows().map((d) => d.getAttribute("open") !== null);
  const ctx3 = { pollers: new Set() };
  const runs3 = recentRuns(ctx3);
  body.append(runs3.host);
  await runs3.draw();
  out.stageWarn.dots = find(runs3.host, (e) => e.tagName === "span" && e.className === "dot completed_with_warnings")
    .map((e) => e.getAttribute("aria-label"));
  for (const id of ctx3.pollers) clearInterval(id);
  timers.clear();
  stageOverride = null; stageWarn = null;
}
console.log(JSON.stringify(out));
