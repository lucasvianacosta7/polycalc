// R7 (M4): passo 3 depois do envio. DOM mínimo copiado de leigo_wizard.mjs (Sprint leigo R2).
// API falsa com dados SINTÉTICOS; o schema é o real, gravado pelo teste num arquivo.
// Uso: node leigo_m4.mjs <pasta web/assets> <schema.json>  → imprime um JSON com o que a tela fez.
import { readFileSync } from "node:fs";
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
globalThis.window = { dispatchEvent() {}, addEventListener() {}, scrollTo() {} };
globalThis.location = { hash: "#/", reload() {} };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k),
  key: (i) => [...store.keys()][i] ?? null, get length() { return store.size; } };
globalThis.sessionStorage = globalThis.localStorage;
// value e checked como propriedades, como no navegador
const realSet = Element.prototype.setAttribute;
Element.prototype.setAttribute = function (k, v) { if (k === "value") this.value = String(v); realSet.call(this, k, v); };
globalThis.setTimeout = () => 0; globalThis.clearTimeout = () => {};
globalThis.setInterval = () => 0; globalThis.clearInterval = () => {};
globalThis.requestAnimationFrame = () => 0;

const schema = JSON.parse(readFileSync(process.argv[3], "utf8"));
const errors = [];
// R7 (M4): depois de enviar, o passo 3 dizia "✓ Pronto para executar" com "Calcular" ativo e convidava a mandar o
// mesmo cálculo de novo. Aqui: SMILES com pontas (prévia sintética), envio, "Enviado" e botão parado; mudou a
// molécula, volta "Calcular". Dados sintéticos; nenhuma janela de envio de verdade.
const sentBodies = [];
const REMOTE = process.argv[4] === "remote";  // computador de cálculo padrão (envio) ou só o pacote
// Venustas e Censor (#60 r1): a execução enviada, como o servidor a devolve a cada releitura; o lote; erro no POST.
let RUN = null;
let BATCH = null;
let FAIL_POST = false;
// Venustas e Censor (#60 r2): contagem de leituras e de conferências, conferência fora do ar e pedido que demora.
let READS = 0, PREFLIGHTS = 0, PREFLIGHT_DOWN = false, holdPost = null;
let PREVIEW_ERR = null;   // R7 (L7): prévia recusada
function route(url, body) {
  if (url === "/api/pipeline/PIPE-M4") { READS += 1; return RUN ?? { __status: 500, error: { message: "sem execução" } }; }
  if (url === "/api/pipeline/batch" && body) { sentBodies.push(body); return BATCH; }
  if (url === "/api/pipeline/schema") return schema;
  if (url === "/api/projects") return [{ uid: "PRJ-1", name: "Polímero 1" }];
  if (url === "/api/pipeline/preflight") { PREFLIGHTS += 1; return { errors: [], warnings: [] }; }
  if (url === "/api/pipeline" && body) {
    sentBodies.push(body);
    return FAIL_POST ? { __status: 500, error: { message: "Falha sintética do pedido." } } : { uid: "PIPE-M4" };
  }
  if (url === "/api/structures/preview") {
    if (PREVIEW_ERR) return { valid: false, error: PREVIEW_ERR };
    return { valid: true, kind: "wildcard_smiles", summary: { warnings: [] }, depiction: { svg: "", width: 10, height: 10, atoms: [] },
      repeat_unit: { template_smiles: body?.smiles === "[*]c1ccc([*])s1" ? "[*:1]c1ccc([*:2])s1" : body?.smiles || "", tail_atom_idx: 0, head_atom_idx: 1 } };
  }
  if (url === "/api/structures/side-chains") {
    const one = { depiction: { svg: "" }, formula: "C4H2S", n_heavy_atoms: 5 };
    return { full: one, capped: one, capped_h: one, has_side_chains: false };
  }
  if (url.startsWith("/api/environment/profiles")) return { profiles: REMOTE ? [{ name: "calc", scheduler: "none" }] : [] };
  if (url === "/api/environment/where-to-run") return REMOTE ? { choice: "remote", profile: "calc", missing_local: [] } : { choice: "package" };
  if (url.startsWith("/api/notifications") || url.startsWith("/api/pipeline?")) return [];
  return {};
}
globalThis.fetch = async (url, opts = {}) => {
  if (PREFLIGHT_DOWN && String(url) === "/api/pipeline/preflight") throw new TypeError("Failed to fetch");
  if (holdPost && String(url) === "/api/pipeline" && opts.body) await holdPost;
  const r = route(String(url), opts.body ? JSON.parse(opts.body) : null);
  const status = r?.__status || 200;
  const b = JSON.stringify(r);
  return { status, ok: status < 400, text: async () => b, json: async () => JSON.parse(b) };
};
const late = [];
process.on("unhandledRejection", (err) => late.push(String(err)));  // a janela do envio (showPipeline) fica fora
const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };
const fire = async (el, type) => {
  for (const fn of el.listeners[type] || []) {
    try { await fn({ target: el, preventDefault() {}, stopPropagation() {} }); } catch (err) { errors.push(String(err)); }
  }
};
const settle = () => new Promise((r) => setImmediate(r));
const assets = path.resolve(process.argv[2]);
const { viewPipeline } = await import(pathToFileURL(path.join(assets, "pipeline.js")).href);
const app = new Element("main"); app.root = true;
await viewPipeline(app, { pollers: new Set() });
await settle(); await settle();
// o debounce roda na hora; a releitura da execução enviada (3 s) e a da lista (2,5 s) esperam a vez do teste
const polls = [];
globalThis.setTimeout = (fn, ms) => { if (ms >= 1000) { polls.push(fn); return 0; } fn(); return 0; };
const runPolls = async () => { const now = polls.splice(0); for (const fn of now) await fn(); await settle(); await settle(); };
const smi = walk(app).find((e) => e.tagName === "textarea" || (e.tagName === "input" && e.id === "pc-smiles"));
const LABELS = ["Calcular", "Enviado", "Gerar pacote", "Pacote gerado", "Enviando…", "Gerando…", "Não confirmado", "Pedido feito", "Concluído", "Calculando"];
const runBtn = () => walk(app).find((e) => e.tagName === "button" && LABELS.includes(e.textContent));
const btn = () => ({ text: runBtn()?.textContent, disabled: !!runBtn()?.disabled });
const setSmiles = async (v) => { smi.value = v; await fire(smi, "input"); await settle(); await settle(); };
const send = async () => { await fire(runBtn(), "click"); await settle(); await settle(); await settle(); };
const has = (t) => app.textContent.includes(t);
const openLink = () => walk(app).find((e) => e.getAttribute("data-focus") === "sent-open");
await setSmiles("[*]c1ccc([*])s1");  // a prévia devolve as pontas numeradas: o resumo mostra a da prévia
const out = { before: btn() };
// R7 (L1, L3): o resumo do passo 3 mostra o SMILES e os tamanhos; o perfil sem fila não ganha "(none)"; o modo diz
// "computador de cálculo", não "cluster"; a caixa de lote não repete a variante.
await fire(walk(app).find((e) => e.tagName === "button" && e.textContent === "Continuar: Executar →"), "click");
await settle();
const sumText = walk(app).find((e) => e.tagName === "ul" && e.className === "sumlist")?.textContent ?? "";
out.l1 = { smiles: sumText.includes("[*:1]c1ccc([*:2])s1") && !sumText.includes("[*]c1ccc([*])s1"), sizes: sumText.includes("s1 · 1, 2 e 3 unidades"),
  desc: sumText.includes("Descritores (RDKit, Mordred)"), doubleParen: sumText.includes(") ("),
  batch: app.textContent.includes(" Aplicar a todos os polímeros do projeto escolhido") && !app.textContent.includes("(na variante escolhida)") };
out.l3 = { profile: walk(app).filter((e) => e.tagName === "option" && e.getAttribute("value") === "calc").map((o) => o.textContent),
  modeLabel: has("Enviar ao computador de cálculo"), cluster: has("Enviar ao cluster") };
await send();
out.sent = sentBodies.length;
out.after = { ...btn(), pronto: has("Pronto para executar"), link: openLink()?.textContent ?? null,
  focus: document.activeElement?.getAttribute?.("data-focus") ?? null,
  msg: REMOTE ? has("Preparando o envio. O cálculo ainda não chegou ao computador de cálculo.") : has("Gerando o pacote.") };
RUN = REMOTE ? { uid: "PIPE-M4", mode: "remote", status: "submitted", remote_job_id: "321", errors: [] }
  : { uid: "PIPE-M4", mode: "package", status: "ready", errors: [] };
await runPolls();
out.settled = { ...btn(), msg: REMOTE ? has("✓ Enviado ao computador de cálculo.") : has("✓ Pacote gerado. Falta calcular: abra o pacote para baixar."),
  polling: polls.some(Boolean) };
// (b) trocar "Ao terminar, trazer para este PC" (só no envio) não deixa "Calcular" parado embaixo de "Enviado"
if (REMOTE) {
  const fetchSel = walk(app).find((e) => e.tagName === "select" && e.childNodes.some((o) => o.getAttribute?.("value") === "summary"));
  const other = fetchSel.childNodes.map((o) => o.getAttribute("value")).find((v) => v !== "summary");
  fetchSel.value = other; await fire(fetchSel, "change"); await settle(); await settle();
  out.fetchChanged = { ...btn(), done: has("✓ Enviado ao computador de cálculo.") };
  fetchSel.value = "summary"; await fire(fetchSel, "change"); await settle(); await settle();
  out.fetchBack = btn();
}
// (a) uma opção do passo 2 (o que a pessoa quer saber) muda o cálculo: solta; voltar ao mesmo trava de novo
const goal = walk(app).find((e) => e.tagName === "input" && e.getAttribute("type") === "checkbox"
  && walk(app).some((g) => g.className?.includes?.("goals") && g.contains(e)));
goal.checked = goal.getAttribute("checked") === null;  // o contrário do que a tela desenhou (atributo, no DOM mínimo)
await fire(goal, "change"); await settle(); await settle();
out.goalChanged = btn();
goal.checked = !goal.checked; await fire(goal, "change"); await settle(); await settle();
out.goalBack = btn();
await setSmiles("[*:1]c1ccc([*:2])o1");
out.changed = { ...btn(), done: /✓ (Enviado|Pacote gerado)/.test(app.textContent) };
// falha certa depois do pedido: o botão volta e o texto diz o que houve
RUN = null;
await send();
RUN = REMOTE ? { uid: "PIPE-M4", mode: "remote", status: "failed", remote_job_id: null, errors: ["Falha na submissão: recusado"] }
  : { uid: "PIPE-M4", mode: "package", status: "failed", errors: ["Falha sintética"] };
await runPolls();
out.failed = { ...btn(), msg: REMOTE ? has("O último envio não começou. Abra o envio para ver o motivo; depois de corrigir, clique em Calcular.")
  : has("O último cálculo falhou. Abra para ver o motivo antes de repetir."), enviado: has("✓ Enviado") };
if (REMOTE) {  // sem confirmação: pode estar rodando; continua parado, sem "Enviado"
  await setSmiles("[*:1]c1ccc([*:2])[nH]1");
  RUN = null;
  await send();
  RUN = { uid: "PIPE-M4", mode: "remote", status: "failed", remote_job_id: null, errors: ["Não consegui confirmar o início em calc: sem resposta"] };
  await runPolls();
  out.unconfirmed = { ...btn(), msg: has("Envio não confirmado: o cálculo pode estar rodando."), enviado: has("✓ Enviado"), polling: polls.length > 0 };
}
// (d) erro no pedido: nada foi; "Calcular" ativo, sem "Enviado"
await setSmiles("[*:1]c1ccc([*:2])cc1");
FAIL_POST = true; RUN = null;
await send();
FAIL_POST = false;
out.postError = { ...btn(), enviado: /✓ (Enviado|Pacote gerado)/.test(app.textContent), alert: has("Falha sintética do pedido.") };
if (REMOTE) {
  // Venustas (#60 r2, 1): dois cliques com o pedido ainda a caminho mandam um só.
  await setSmiles("[*:1]c1ccc([*:2])c(F)c1");
  RUN = null;
  let release;
  holdPost = new Promise((r) => { release = r; });
  const before = sentBodies.length;
  const first = fire(runBtn(), "click");
  await settle();
  runBtn().disabled = false;  // como a releitura antiga fazia: botão solto durante o pedido
  await fire(runBtn(), "click");
  release(); holdPost = null;
  await first; await settle(); await settle();
  out.doubleClick = sentBodies.length - before;
  // Venustas (#60 r2, 2) e Censor (#60 r2, 1): o foco fica em "Abrir o envio" por dois ciclos; sem mudança, nada é
  // refeito e nenhuma conferência roda.
  RUN = { uid: "PIPE-M4", mode: "remote", status: "preparing", remote_job_id: null, errors: [] };
  await runPolls();
  openLink().focus();
  const focused = document.activeElement;
  const pre = PREFLIGHTS;
  await runPolls(); await runPolls();
  const projSel = walk(app).find((e) => e.tagName === "select" && e.childNodes.some((o) => o.getAttribute?.("value") === "PRJ-1"));
  await fire(projSel, "change"); await settle(); await settle();  // conferência sem mudança: a nota não é refeita
  out.quiet = { sameNode: document.activeElement === focused && openLink() === focused, preflights: PREFLIGHTS - pre };
  // Venustas (#60 r2, 3): a leitura falha com a conferência fora do ar: texto de "não consegui ler", nunca o erro cru.
  PREFLIGHT_DOWN = true; RUN = null;
  await runPolls();
  out.readDown = { ...btn(), msg: has("Pedido recebido, mas não consegui ler o andamento."), raw: has("Failed to fetch"),
    focus: document.activeElement?.getAttribute?.("data-focus") ?? null };
  PREFLIGHT_DOWN = false;
  // Censor (#60 r2, 3): "Enviado" segue relendo devagar; o job que falha depois solta o botão.
  RUN = { uid: "PIPE-M4", mode: "remote", status: "running", remote_job_id: "321", errors: [] };
  await runPolls();
  const enviado = btn();
  RUN = { uid: "PIPE-M4", mode: "remote", status: "failed", remote_job_id: "321", errors: ["Job sintético falhou"] };
  await runPolls();
  out.jobFailed = { enviado, after: btn(), msg: has("O último cálculo falhou. Abra para ver o motivo antes de repetir.") };
  // Venustas (#60 r2, 4): reenviado pela janela, a mesma execução volta a rodar: o passo 3 trava de novo (também
  // depois de a pessoa ir a outra molécula e voltar).
  await setSmiles("[*:1]c1ccc([*:2])c(Br)c1");
  await runPolls();  // fora do pedido, a releitura para
  await setSmiles("[*:1]c1ccc([*:2])c(F)c1");
  RUN = { uid: "PIPE-M4", mode: "remote", status: "submitted", remote_job_id: "322", errors: [] };
  await runPolls();
  out.retried = btn();
  // Censor (#60 r2, 2): mudou a molécula, a releitura para; voltar ao mesmo pedido retoma.
  await setSmiles("[*:1]c1ccc([*:2])c(Cl)c1");
  const reads = READS;
  await runPolls(); await runPolls();
  out.stoppedOnChange = READS - reads;
  await setSmiles("[*:1]c1ccc([*:2])c(F)c1");
  const back = READS;
  await runPolls();
  out.resumed = { ...btn(), reads: READS - back };
}
// (c) lote: texto fixo com quem ficou de fora; trocar "Remover cadeias laterais" solta o botão
const allBox = walk(app).find((e) => e.tagName === "input" && e.getAttribute("type") === "checkbox"
  && (e.parentNode?.textContent || "").includes("Aplicar a todos os polímeros"));
const projectSel = walk(app).find((e) => e.tagName === "select" && e.childNodes.some((o) => o.getAttribute?.("value") === "PRJ-1"));
projectSel.value = "PRJ-1"; await fire(projectSel, "change");
allBox.checked = true; await fire(allBox, "change"); await settle(); await settle();
// Venustas (#64): no lote, a linha "Estrutura" também diz a variante e os tamanhos.
out.batchSummary = walk(app).find((e) => e.tagName === "ul" && e.className === "sumlist")?.textContent ?? "";
BATCH = { created: [{ uid: "PIPE-A" }, { uid: "PIPE-B" }], failed: [{ name: "Polímero C", reason: "sem SMILES em /home/fulano/x" }] };
await send();
await fire(projectSel, "change"); await settle(); await settle();  // nova conferência depois do pedido (no navegador, o debounce vem depois)
out.batch = { ...btn(), partial: has("2 de 3 pedidos. Ficaram de fora: Polímero C (sem SMILES em"), path: has("/home/fulano") };
const capBox = walk(app).find((e) => e.tagName === "input" && e.getAttribute("type") === "checkbox"
  && (e.parentNode?.textContent || "").includes("Remover cadeias laterais"));
capBox.checked = !capBox.checked; await fire(capBox, "change"); await settle(); await settle();
out.batchVariant = { ...btn(), partial: has("2 de 3 pedidos.") };
capBox.checked = !capBox.checked; await fire(capBox, "change"); await settle(); await settle();
BATCH = { created: [{ uid: "PIPE-A" }, { uid: "PIPE-B" }], failed: [] };
await send();
out.batchAll = { ...btn(), msg: REMOTE ? has("✓ 2 cálculos pedidos, um por polímero.") : has("✓ 2 pacotes pedidos, um por polímero.") };
// Venustas (#60 r2, 5): lote sem nenhum aceito diz o motivo; com um só, no singular.
capBox.checked = !capBox.checked; await fire(capBox, "change"); await settle(); await settle();
BATCH = { created: [], failed: [{ name: "Polímero C", reason: "sem SMILES" }] };
await send();
out.batchNone = { ...btn(), msg: has("Nenhum pedido foi feito. Ficaram de fora: Polímero C (sem SMILES).") };
capBox.checked = !capBox.checked; await fire(capBox, "change"); await settle(); await settle();
BATCH = { created: [{ uid: "PIPE-A" }], failed: [] };
await send();
out.batchOne = REMOTE ? has("✓ 1 cálculo pedido. Para ver como está") : has("✓ 1 pacote pedido. Para ver e baixar");
// A tabela inteira (Venustas, #60 r1), direto na função: botão, travado e se ainda relê.
const { sentView } = await import(pathToFileURL(path.join(assets, "pipeline.js")).href);
const view = (mode, run, extra = {}) => { const v = sentView({ mode, run, ...extra }); return [v.button ?? null, v.locked, !!v.poll, v.text]; };
out.table = {
  remotePreparing: view("remote", { status: "preparing", remote_job_id: null, mode: "remote", errors: [] }),
  remoteJob: view("remote", { status: "running", remote_job_id: "321", mode: "remote", errors: [] }),
  remoteResend: view("remote", { status: "preparing", remote_job_id: "321", mode: "remote", errors: [] }),
  localRunning: view("local", { status: "running", mode: "local", errors: [] }),
  localFailed: view("local", { status: "failed", mode: "local", errors: ["x"] }),
  done: view("remote", { status: "completed", remote_job_id: "321", mode: "remote", errors: [] }),
  doneWarn: view("local", { status: "completed_with_warnings", mode: "local", errors: [] }),
  unread: view("remote", null, { readFailed: true }),
  packagePreparing: view("package", { status: "preparing", mode: "package", errors: [] }),
};
// R7 (L7): nome do polímero no campo do SMILES. O erro de sintaxe ganha a explicação do que é SMILES; outro erro, não.
const { SMILES_HELP } = await import(pathToFileURL(path.join(assets, "pipeline.js")).href);
PREVIEW_ERR = { code: "SYNTAX_ERROR", message: "SMILES com erro de sintaxe." };
await setSmiles("Politiofeno");
out.l7 = { syntax: has(SMILES_HELP) };
PREVIEW_ERR = { code: "SANITIZE_ERROR", message: "Valência impossível." };
await setSmiles("[*:1]C(C)(C)(C)(C)[*:2]");
out.l7.other = has(SMILES_HELP);
PREVIEW_ERR = null;
console.log(JSON.stringify({ ...out, errors }));
