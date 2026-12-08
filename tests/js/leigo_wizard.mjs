// Sprint leigo R2 (#44, Venustas r2): abre a tela Novo cálculo (viewPipeline) num DOM mínimo e digita no Nome.
// Pega o que os testes estáticos não pegam: um nome local que encobre uma função do módulo quebra a tela inteira.
// API falsa com dados SINTÉTICOS; o schema é o real, gravado pelo teste num arquivo.
// Uso: node leigo_wizard.mjs <pasta web/assets> <schema.json>  → imprime um JSON com o que a tela fez.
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
let previewFor = null;  // R7 (G2): prévia sintética que responde conforme as pontas pedidas
function route(url, body = null) {
  if (url === "/api/pipeline/schema") return schema;
  if (url === "/api/projects") return [{ uid: "PRJ-1", name: "Polímero 1" }];
  if (url === "/api/pipeline/preflight") return { errors: [], warnings: [] };
  if (url === "/api/structures/side-chains") {
    const one = { depiction: { svg: "" }, formula: "C4H2S", n_heavy_atoms: 5 };
    return { full: one, capped: one, capped_h: one, has_side_chains: false };
  }
  if (url === "/api/structures/preview") return previewFor ? previewFor(body) : { valid: false, error: { message: "prévia fora deste teste" } };
  if (url.startsWith("/api/environment/profiles")) return { profiles: [] };
  if (url.startsWith("/api/notifications") || url.startsWith("/api/pipeline?")) return [];
  return {};
}
// R7 (G2 r2): a resposta pode vir depois (Promise) ou com erro ({ __status, error }).
globalThis.fetch = async (url, opts = {}) => {
  const r = await route(String(url), opts.body ? JSON.parse(opts.body) : null);
  const status = r?.__status || 200;
  const b = JSON.stringify(r);
  return { status, ok: status < 400, text: async () => b, json: async () => JSON.parse(b) };
};
const walk = (el, out = []) => { if (el instanceof Element) { out.push(el); el.childNodes.forEach((c) => walk(c, out)); } return out; };
const fire = async (el, type) => {
  for (const fn of el.listeners[type] || []) {
    try { await fn({ target: el, preventDefault() {}, stopPropagation() {} }); } catch (err) { errors.push(String(err)); }
  }
};
const settle = () => new Promise((r) => setImmediate(r));
const assets = path.resolve(process.argv[2]);
const { viewPipeline } = await import(pathToFileURL(path.join(assets, "pipeline.js")).href);
const draftOf = () => { for (const [, v] of store) { try { const d = JSON.parse(v); if (d && "smiles" in d) return d; } catch { /* outro */ } } return null; };
const app = new Element("main"); app.root = true;

async function open() {
  app.replaceChildren();
  try { await viewPipeline(app, { pollers: new Set() }); } catch (err) { errors.push(`viewPipeline: ${err}`); if (process.env.STACK) console.error(err.stack); }
  await settle(); await settle();
  return walk(app).find((e) => e.tagName === "input" && e.getAttribute("aria-describedby") === "pc-name-help");
}
const out = {};
// 1) Sem rascunho: o campo vem com o primeiro "Polímero N" livre ("Polímero 1" já existe).
let name = await open();
out.fresh = { value: name?.value ?? null, errors: errors.length };
// 2) Digitar no Nome não quebra a tela e grava o nome digitado no rascunho.
name.value = "Meu material"; await fire(name, "input");
out.typed = { draft: draftOf()?.name ?? null, errors: [...errors] };
// 3) Voltar ao nome automático: ele não vai para o rascunho.
name.value = out.fresh.value; await fire(name, "input");
out.auto = { draft: draftOf()?.name ?? null };
// 4) Reabrir com rascunho de SMILES e sem nome: a faixa não fala de "sem nome".
const { draftKey } = await import(pathToFileURL(path.join(assets, "session.js")).href);
store.clear();
localStorage.setItem(draftKey(), JSON.stringify({ smiles: "[*:1]c1ccc([*:2])s1", name: "" }));
name = await open();
const text = app.textContent;
out.reopen = { value: name?.value ?? null, banner: text.includes("Continuar o rascunho anterior?"), semNome: text.includes("sem nome") };
// 5) Sprint leigo R4: rascunho de um SMILES já enviado não é oferecido de novo; outro SMILES no rascunho, sim.
store.clear();
localStorage.setItem(draftKey(), JSON.stringify({ smiles: "[*:1]c1ccc([*:2])s1", name: "", sent: "[*:1]c1ccc([*:2])s1" }));
await open();
out.sent = { banner: app.textContent.includes("Continuar o rascunho") };
store.clear();
localStorage.setItem(draftKey(), JSON.stringify({ smiles: "[*:1]c1ccc([*:2])o1", name: "", sent: "[*:1]c1ccc([*:2])s1" }));
await open();
out.sent.changed = app.textContent.includes("Continuar o rascunho anterior?");
// 5) Rascunho de molécula já enviada (Venustas, #45 r1): começa vazio, sem pergunta, com o nome automático.
store.clear();
localStorage.setItem(draftKey(), JSON.stringify({ smiles: "[*:1]c1ccc([*:2])s1", sent: "[*:1]c1ccc([*:2])s1", name: "Meu material" }));
name = await open();
const smilesBox = walk(app).find((e) => e.tagName === "textarea" || (e.tagName === "input" && e.id === "pc-smiles"));
out.sentDraft = { name: name?.value ?? null, smiles: smilesBox ? (smilesBox.value ?? "") : null,
  banner: app.textContent.includes("Continuar o rascunho") };
// 6) Venustas (#46 r1): rascunho v5 gravou quad_centered=false sem a pessoa mexer; o padrão novo (ligado) vence,
// e o resto do rascunho continua valendo. Num rascunho v6, a escolha da pessoa é mantida.
const quadAfter = async (v, quad) => {
  store.clear();
  localStorage.setItem(draftKey(), JSON.stringify({ smiles: "", name: "", v, config: { stages: { xtb: { enabled: true, params: { quad_centered: quad, vipea: false } } } } }));
  const box = await open();
  box.value = "Outro nome"; await fire(box, "input");
  const params = draftOf()?.config?.stages?.xtb?.params ?? {};
  return { quad: params.quad_centered ?? null, vipea: params.vipea ?? null };
};
out.oldDraft = await quadAfter(5, false);
out.newDraft = await quadAfter(6, false);
// 7) R7 (G2): sugestão das pontas com botão, prévia com 2 unidades e aviso que tira o "✓ Pronto". Átomos inventados
// (anel de 5 com um S); a resposta do servidor é sintética: o aviso vem quando as pontas não são as sugeridas.
store.clear();
const ring = { svg: "", width: 100, height: 40, atoms: [0, 1, 2, 3, 4].map((idx) => ({ idx, symbol: idx === 3 ? "S" : "C",
  total_hs: idx === 3 ? 0 : 1, is_aromatic: true, x: idx * 20, y: 10, map_number: 0 })) };
previewFor = (b) => ({ valid: true, kind: "monomer_smiles", summary: { warnings: [] }, selectable_atoms: [0, 1, 2, 4], depiction: ring,
  suggested_ends: { tail: 2, head: 4 },
  ...(b?.tail_idx != null && b?.head_idx != null ? { repeat_unit: { template_smiles: "[*:1]A[*:2]" }, dimer: { smiles: "AA" },
    dimer_depiction: ring, ends_warning: [b.tail_idx, b.head_idx].sort().join() === "2,4" ? null : "AVISO-PONTAS" } : {}) });
await open();
const realTimeout = globalThis.setTimeout;
globalThis.setTimeout = (fn) => { fn(); return 0; };  // o debounce do SMILES roda na hora
const smi = walk(app).find((e) => e.tagName === "textarea" || (e.tagName === "input" && e.id === "pc-smiles"));
smi.value = "c1ccsc1"; await fire(smi, "input"); await settle(); await settle();
const textOf = () => app.textContent;
const statusText = () => walk(app).filter((e) => /Pronto para o próximo passo|Pontas definidas: confira/.test(e.textContent || "")
  && !e.childNodes.some((c) => c instanceof Element)).map((e) => e.textContent);
const useBtn = walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas");
out.g2 = { suggestion: textOf().includes("Sugestão automática, confira: átomos 2 e 4"), button: !!useBtn, dimerBefore: textOf().includes("Prévia com 2 unidades") };
if (useBtn) { await fire(useBtn, "click"); await settle(); await settle(); }
out.g2.focus = document.activeElement?.getAttribute?.("data-focus") ?? null;  // Venustas (#58 r1): o foco não se perde
out.g2.afterUse = { dimer: textOf().includes("Prévia com 2 unidades ligadas"), warn: textOf().includes("AVISO-PONTAS"),
  status: statusText(), button: walk(app).some((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas") };
// troca a cauda pelo átomo 1 (vizinho no anel): o servidor avisa e o passo deixa de dizer "✓ Pronto"
const atom = (i) => walk(app).find((e) => e.tagName === "circle" && e.getAttribute("data-focus") === `atom:${i}`);
await fire(atom(2), "click"); await settle(); await settle();
await fire(atom(1), "click"); await settle(); await settle();
out.g2.wrong = { warn: textOf().includes("AVISO-PONTAS"), status: statusText() };
// Venustas (#58 r1): o aviso traz a sugestão em um clique; o passo 1 não fica "concluído"; o passo 3 não diz "Pronto".
const steps = () => walk(app).filter((e) => e.tagName === "li" && e.parentNode?.getAttribute?.("aria-label") === "Passos do novo cálculo");
const step1DoneSeenFrom3 = async () => {  // o passo atual nunca aparece "concluído": olha do passo 3 e volta
  await fire(steps()[2].childNodes[0], "click"); await settle();
  const done = steps()[0].className.includes("done");
  await fire(steps()[0].childNodes[0], "click"); await settle();
  return done;
};
const warnBtn = walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas (átomos 2 e 4)");
out.g2.wrongMore = { warnButton: !!warnBtn, step1Done: await step1DoneSeenFrom3(),
  step3: textOf().includes("Há um aviso sobre as pontas no passo 1. Confira antes de calcular."),
  step3Pronto: textOf().includes("✓ Pronto para executar."), verPontas: walk(app).some((e) => e.tagName === "button" && e.textContent === "Ver as pontas") };
if (warnBtn) { await fire(warnBtn, "click"); await settle(); await settle(); }
out.g2.fixed = { warn: textOf().includes("AVISO-PONTAS"), status: statusText(), step1Done: await step1DoneSeenFrom3(),
  step3Pronto: textOf().includes("✓ Pronto para executar.") };
const statusAny = () => walk(app).find((e) => e.getAttribute("role") === "status" && e.tagName === "span")?.textContent ?? null;
const setSmiles = async (v) => { smi.value = v; await fire(smi, "input"); await settle(); await settle(); };
// resposta atrasada de um SMILES anterior não substitui a do último
let releaseOld;
const base = previewFor;
previewFor = (b) => b.smiles === "LENTO" ? new Promise((r) => { releaseOld = () => r({ ...base(b), suggested_ends: { tail: 0, head: 1 } }); }) : base(b);
smi.value = "LENTO"; await fire(smi, "input"); await settle();
await setSmiles("RAPIDO");
releaseOld(); await settle(); await settle(); await settle();
out.g2.stale = { mine: textOf().includes("átomos 2 e 4"), old: textOf().includes("átomos 0 e 1") };
// prévia que falha depois de "Pronto": sem prévia antiga, sem "Pronto", sem Continuar
const sug = walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas");
await fire(sug, "click"); await settle(); await settle();
const toStages = () => walk(app).find((e) => e.tagName === "button" && e.textContent === "Continuar: Etapas →");
const readyBefore = statusAny();
previewFor = () => ({ __status: 500, error: { message: "Falha sintética da prévia." } });
await fire(atom(1), "click"); await settle(); await settle();
out.g2.failed = { before: readyBefore, status: statusAny(), dimer: textOf().includes("Prévia com 2 unidades"), continueOff: !!toStages()?.disabled };
// Venustas (#58 r2): prévia que falhou: o passo 3 não diz "✓ Pronto" e o passo 1 tem onde clicar para tentar de novo.
await fire(steps()[2].childNodes[0], "click"); await settle(); await settle();
const failedStep3 = { issue: textOf().includes("Não consegui conferir a estrutura no passo 1. Volte a ele e clique em Tentar de novo."),
  pronto: textOf().includes("✓ Pronto para executar.") };
await fire(steps()[0].childNodes[0], "click"); await settle();
const retry = walk(app).find((e) => e.tagName === "button" && e.getAttribute("data-retry") === "preview");
previewFor = base;
if (retry) { await fire(retry, "click"); await settle(); await settle(); }
out.g2.retry = { ...failedStep3, button: retry?.textContent ?? null, after: statusAny() };
await setSmiles("c1ccsc1");
await fire(walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas"), "click"); await settle(); await settle();
const readyAgain = statusAny();
await setSmiles("");
out.g2.empty = { before: readyAgain, status: statusAny(), dimer: textOf().includes("Prévia com 2 unidades"), continueOff: !!toStages()?.disabled };
// unidade ambígua: sem sugestão, a tela diz por quê
previewFor = (b) => ({ ...base(b), suggested_ends: null, ends_ambiguous: true });
await setSmiles("AMBIGUA");
out.g2.ambiguous = textOf().includes("Esta unidade tem mais de um anel ou grupo ligado: o PolyCalc não sugere as pontas.");
// CH₃ de reserva (Censor, #58 r1, item 5): sem sugestão, ponta num CH₃ de unidade aromática avisa e tira o "Pronto"
const withMethyl = { ...ring, atoms: [...ring.atoms, { idx: 5, symbol: "C", total_hs: 3, is_aromatic: false, x: 120, y: 10, map_number: 0 }] };
previewFor = (b) => ({ ...base(b), depiction: withMethyl, selectable_atoms: [0, 1, 2, 4, 5], suggested_ends: null, ends_warning: null });
await setSmiles("METILA");
await fire(atom(2), "click"); await settle(); await settle();
await fire(atom(5), "click"); await settle(); await settle();
out.g2.methyl = { warn: textOf().includes("uma delas está num CH₃"), status: statusAny() };
// prévia de 2 unidades que falha: o rodapé diz para escolher outras pontas
previewFor = (b) => ({ ...base(b), ...(b?.tail_idx != null && b?.head_idx != null ? { dimer: { smiles: null, message: "Falha sintética do dímero." }, ends_warning: null } : {}) });
await setSmiles("DIMERO");
await fire(walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas"), "click"); await settle(); await settle();
out.g2.dimerFail = statusAny();
// nos 450 ms até a prévia nova, nada da molécula anterior fica clicável nem "Pronto" (Venustas, #58 r1)
previewFor = base;
await setSmiles("c1ccsc1");
await fire(walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas"), "click"); await settle(); await settle();
const waitingBefore = statusAny();
const pending = [];
globalThis.setTimeout = (fn) => { pending.push(fn); return 0; };
smi.value = "c1ccoc1"; await fire(smi, "input"); await settle();
out.g2.typing = { before: waitingBefore, status: statusAny(), swap: walk(app).some((e) => e.getAttribute("data-focus") === "swap"),
  continueOff: !!toStages()?.disabled };
globalThis.setTimeout = (fn) => { fn(); return 0; };
pending.forEach((fn) => fn()); await settle(); await settle();
// Censor r2: (a) com aviso, "Continuar" segue habilitado; (b) clique na molécula antiga enquanto a nova prévia não chega
previewFor = base;
await setSmiles("c1ccsc1");
await fire(walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas"), "click"); await settle(); await settle();
await fire(atom(2), "click"); await settle(); await settle();
await fire(atom(1), "click"); await settle(); await settle();
out.censor = { warnStatus: statusAny(), continueOnWarn: toStages() ? !toStages().disabled : null };
const sent = [];
let releaseNew;
previewFor = (b) => { sent.push(b); return b.smiles === "c1ccoc1" && b.tail_idx == null ? new Promise((r) => { releaseNew = () => r(base(b)); }) : base(b); };
const pend = [];
globalThis.setTimeout = (fn) => { pend.push(fn); return 0; };
smi.value = "c1ccoc1"; await fire(smi, "input"); await settle();
out.censor.oldAtomsDuringTyping = !!atom(2);
pend.splice(0).forEach((fn) => fn()); await settle();   // o debounce dispara; a prévia nova ainda não chegou
out.censor.oldAtomsAfterDebounce = !!atom(2);
if (atom(2)) { await fire(atom(2), "click"); await settle(); await settle(); }
if (releaseNew) { releaseNew(); await settle(); await settle(); }
out.censor.sentWithOldAtom = sent.filter((b) => b.smiles === "c1ccoc1" && (b.tail_idx != null || b.head_idx != null)).length;
out.censor.finalBadge = textOf().includes("[*:1] átomo") || textOf().includes("[*:2] átomo");
globalThis.setTimeout = (fn) => { fn(); return 0; };
// Censor r2: erro atrasado de um SMILES anterior não apaga a prévia do último
let rejectOld;
previewFor = (b) => b.smiles === "LENTO2" ? new Promise((r) => { rejectOld = () => r({ __status: 500, error: { message: "Falha antiga." } }); }) : base(b);
smi.value = "LENTO2"; await fire(smi, "input"); await settle();
await setSmiles("c1ccsc1");
rejectOld(); await settle(); await settle(); await settle();
out.censor.staleError = { mine: textOf().includes("átomos 2 e 4"), oldError: textOf().includes("Falha antiga.") };
previewFor = base;
// Censor r3: Calcular depois de prévia que falhou (Tentar de novo / SMILES novo) e o texto "pode calcular" com falha do dímero
const runB = () => walk(app).find((e) => e.tagName === "button" && /^(Gerar pacote|Calcular)$/.test(e.textContent));
const at3 = async (fn) => { await fire(steps()[2].childNodes[0], "click"); await settle(); await settle(); const r = fn(); await fire(steps()[0].childNodes[0], "click"); await settle(); return r; };
const look = () => ({ runOff: !!runB()?.disabled, podeCalcular: textOf().includes("Se já conferiu, pode calcular."),
  issue: textOf().includes("Volte a ele e clique em Tentar de novo."), dimerMsg: textOf().includes("Não consegui montar a unidade") });
out.censor3 = {};
previewFor = base;
await setSmiles("c1ccsc1");
await fire(walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas"), "click"); await settle(); await settle();
out.censor3.ok = await at3(look);
previewFor = () => ({ __status: 500, error: { message: "Falha sintética." } });
await fire(atom(1), "click"); await settle(); await settle();
out.censor3.failed = await at3(look);
previewFor = base;
const rt = walk(app).find((e) => e.tagName === "button" && e.getAttribute("data-retry") === "preview");
if (rt) { await fire(rt, "click"); await settle(); await settle(); }
out.censor3.afterRetry = await at3(look);
previewFor = () => ({ __status: 500, error: { message: "Falha sintética." } });
await fire(atom(1), "click"); await settle(); await settle();
previewFor = base;
await setSmiles("c1ccoc1");
await fire(walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas"), "click"); await settle(); await settle();
out.censor3.afterNewSmiles = await at3(look);
previewFor = (b) => ({ ...base(b), ...(b?.tail_idx != null && b?.head_idx != null ? { dimer: { smiles: null, message: "Falha sintética do dímero." }, ends_warning: null } : {}) });
await setSmiles("DIMERO2");
await fire(walk(app).find((e) => e.tagName === "button" && e.textContent === "Usar as pontas sugeridas"), "click"); await settle(); await settle();
out.censor3.dimerFail = await at3(look);
previewFor = base;
globalThis.setTimeout = realTimeout;
previewFor = null;
console.log(JSON.stringify({ ...out, errors }));
