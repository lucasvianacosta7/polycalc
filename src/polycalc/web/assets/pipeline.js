// Tela principal do PolyCalc: SMILES → pontas → etapas (toggles + parâmetros) → execução.
import { liveSends, sendNotSent, sendStatusLabel, sendUnconfirmed, stateLabel } from "./states.js";
import { diagnosisSection, manualRefs, STAGE_NAME as DIAG_STAGE_NAME } from "./diagnosis.js";
import { molecule3d } from "./molview.js";
import { api } from "./api.js";
import { draftKey } from "./session.js";
import { badge, closeModal, debounce, fmtDate, glyph, h, helpTip, hidePaths, blueprintSchematicBg, legend, moleculeViewer, mount, openModal, parseNList, PURPOSE, toast } from "./ui.js";

const FETCH_OPTIONS = [
  ["summary", "só os resumos (padrão)", "Traz só as saídas que o PolyCalc lê para montar as tabelas. Todo o resto fica no computador de cálculo; é o que menos pesa no PC."],
  ["important", "os arquivos mais importantes", "Soma entradas, logs, geometrias e trajetórias leves (cada arquivo com menos de 20 MB). O que é pesado (.gbw, densidades, cubos) fica no computador de cálculo."],
  ["full", "os arquivos completos", "Copia a pasta inteira do cálculo para este PC. Pode ocupar gigabytes: use só se houver espaço."],
];
// Memória do PBS (revisão de UX A1): o que o campo faz, em uma frase, e a conta que o pesquisador precisa fazer.
const MEM_HELP = "Memória pedida ao PBS (#PBS -l mem=), usada só com PBS. Precisa cobrir núcleos × MaxCore das etapas do ORCA: se faltar, o nó encerra o cálculo. Vazio = não pede memória (vale a padrão da fila). Com Slurm este campo não é usado.";

// Resumo do que o perfil pede ao escalonador (revisão de UX A1): confere-se antes de enviar ao computador de cálculo.
function profileSummary(p) {
  if (!p) return [];
  const gb = /^(\d+)gb$/i.exec(p.mem || "");
  const queue = p.scheduler === "none" ? "sem fila (nohup)" : String(p.scheduler).toUpperCase();
  const parts = [queue, `${p.ntasks ?? 1} núcleos`,
    p.scheduler === "pbs" && p.mem ? (gb ? `${gb[1]} GB` : p.mem) : null,
    p.scheduler !== "none" ? p.walltime : null].filter(Boolean);
  const out = [h("p", { class: "small muted", style: { margin: "6px 0 0" } }, parts.join(" · "))];
  if (p.scheduler === "pbs" && !p.mem) {
    out.push(h("div", { class: "callout warn small", style: { marginTop: "6px" } },
      "Este perfil PBS não pede memória: o PBS dá a memória padrão da fila, que pode ser pouca para DFT e TD-DFT. Preencha em ",
      h("a", { href: "#/env" }, "Ambiente"), ", editando o perfil."));
  }
  return out;
}

// R7 (L7): o que é SMILES, com um exemplo genérico (uma unidade de tiofeno com as duas pontas).
export const SMILES_HELP = "SMILES é a estrutura escrita em uma linha de texto, não o nome do polímero. Exemplo, uma unidade de tiofeno: [*:1]c1ccc([*:2])s1. Programas de desenho de moléculas copiam o SMILES de uma estrutura desenhada.";

// R7 (L3): "perfil (none)" dizia o escalonador em código; sem fila, só o nome.
const profileOption = (p) => (p.scheduler && p.scheduler !== "none" ? `${p.name} (${String(p.scheduler).toUpperCase()})` : p.name);

const MODES = [
  ["package", "Pacote para download", "Gera geometria + entradas + run.sh; você roda onde quiser e importa de volta.", "Offline / ZIP"],
  ["local", "Executar neste computador", "Usa os programas instalados aqui (configure em Ambiente).", "Este PC"],
  // R7 (L3): "cluster" e "job" eram palavras de especialista; a tela fala em computador de cálculo.
  ["remote", "Enviar ao computador de cálculo", "Envia por SSH e põe na fila (Slurm/PBS) com um perfil de acesso.", "SSH / Fila"],
];

function loadDraft() {
  try { return JSON.parse(localStorage.getItem(draftKey()) || "null"); } catch { return null; }
}
function saveDraft(draft) {
  try { localStorage.setItem(draftKey(), JSON.stringify(draft)); } catch { /* sem storage */ }
}

const DRAFT_VERSION = 6; // 2: padrões novos e etapas reordenadas (2026-11-11); 5: padrão do primeiro uso; rascunho antigo não sobrepõe
// 6: "Quadrupolo na geometria centrada" passou a vir ligado. Rascunho v5 mantém as outras escolhas, mas não o valor
// antigo dessa opção (gravado como false sem a pessoa ter mexido); sem isso, quem já usou a tela seguia com "Atenção".
// Sprint leigo R1, item 1: sem rascunho, o Novo cálculo abre no caminho rápido que responde espectro e orbitais
// (xTB com IP/EA vertical + sTDA, N = 1, 2 e 3), sem DFT: nada pede funcional ou base. O resto fica em "Opções para especialista".
const FIRST_USE_STAGES = ["desc", "ff", "xtb", "stda"];
const FIRST_USE_N = [1, 2, 3];
function applyFirstUse(config) {
  for (const [sid, st] of Object.entries(config.stages)) {
    if (sid !== "oligomer" && "enabled" in st && !st.always_on) st.enabled = FIRST_USE_STAGES.includes(sid);
  }
  if (config.stages.oligomer) config.stages.oligomer.params.n_units = [...FIRST_USE_N];
  if (config.stages.xtb) config.stages.xtb.params.vipea = true;  // HOMO/LUMO no xTB = −IP e −EA verticais
}

// Botão "?" de cada campo: abre, logo abaixo do rótulo, a explicação curta e as ressalvas das opções.
function helpButton(prm, id, open, onToggle) {
  return h("button", { type: "button", class: `help-btn ${open ? "on" : ""}`, "aria-expanded": String(open), "aria-controls": id,
    "aria-label": `Ajuda: ${prm.label}`, title: "Ajuda", onclick: (e) => { e.stopPropagation(); onToggle(); } }, "?");
}

function helpBubble(prm, id) {
  const notes = (prm.options || []).filter((o) => o.note);
  return h("div", { class: "help-bubble", id, role: "note" },
    h("p", {}, prm.help),
    notes.length ? h("ul", {}, notes.map((o) => h("li", {}, h("strong", {}, o.label), ": ", o.note))) : null);
}

function isEmpty(value) {
  return value === null || value === undefined || value === "" || (Array.isArray(value) && value.some((v) => v === null || v === ""));
}

function visible(prm, values) {
  if (prm.hide_if && Object.entries(prm.hide_if).some(([k, blocked]) => blocked.includes(values[k]))) return false;
  if (!prm.show_if) return true;
  return Object.entries(prm.show_if).every(([k, allowed]) => allowed.includes(values[k]));
}

// ---------------------------------------------------------------------------
// Controles de parâmetro
// ---------------------------------------------------------------------------

function control(prm, values, onChange) {
  const value = values[prm.key];
  const set = (v) => { values[prm.key] = v; onChange(); };
  switch (prm.type) {
    case "select": {
      const groups = [...new Set(prm.options.map((o) => o.group).filter(Boolean))];
      const optionEl = (o) => h("option", { value: JSON.stringify(o.value), selected: JSON.stringify(o.value) === JSON.stringify(value) }, o.label);
      const sel = h("select", { onchange: (e) => set(JSON.parse(e.target.value)) },
        value === null || value === undefined ? h("option", { value: "null", selected: true }, "— escolha —") : null,
        groups.length ? groups.map((g) => h("optgroup", { label: g }, prm.options.filter((o) => o.group === g).map(optionEl)))
          .concat(prm.options.filter((o) => !o.group).map(optionEl)) : prm.options.map(optionEl));
      return sel;
    }
    case "number":
      return h("input", { type: "number", value: value ?? "", step: prm.step ?? "any", min: prm.min, max: prm.max,
        oninput: (e) => set(e.target.value === "" ? null : Number(e.target.value)) });
    case "text": {
      const input = h("input", { value: value ?? "", placeholder: prm.placeholder || "", oninput: (e) => set(e.target.value) });
      if (!prm.suggestions) return input;
      const listId = `sug-${prm.suggestions.length}-${prm.suggestions[0]}`;
      input.setAttribute("list", listId);
      return h("span", { class: "with-list" }, input, h("datalist", { id: listId }, prm.suggestions.map((v) => h("option", { value: v }))));
    }
    case "textarea":
      return h("textarea", { rows: 3, class: "mono", spellcheck: "false", placeholder: prm.placeholder || "", oninput: (e) => set(e.target.value) }, value ?? "");
    case "toggle":
      return switchEl(!!value, (v) => set(v), { label: prm.label });
    case "chips-multi": {
      const current = new Set(value || []);
      return h("div", { class: "chips" }, prm.options.map((o) => h("button", { type: "button",
        class: `chip ${current.has(o.value) ? "on" : ""}`, onclick: () => {
          current.has(o.value) ? current.delete(o.value) : current.add(o.value);
          set(prm.options.map((x) => x.value).filter((v) => current.has(v)));
        } }, o.label)));
    }
    case "group-chips": {
      const groups = [...new Set(prm.options.map((o) => o.group))];
      const host = h("div", { class: "group-chips" });
      let active = prm.options.find((o) => o.value === value)?.group || groups[0];
      const draw = () => mount(host,
        h("div", { class: "seg small" }, groups.map((g) => h("button", { type: "button", class: g === active ? "on" : "",
          onclick: () => { active = g; draw(); } }, g))),
        h("div", { class: "chips" }, prm.options.filter((o) => o.group === active).map((o) => h("button", { type: "button",
          class: `chip ${o.value === value ? "on" : ""}`, title: o.note || "", onclick: () => set(o.value) }, o.label))));
      draw();
      return host;
    }
    case "vector3":
    case "vector4": {
      const n = prm.type === "vector3" ? 3 : 4;
      const arr = Array.isArray(value) ? [...value] : Array(n).fill(null);
      return h("div", { class: "vector" }, arr.map((v, i) => h("input", { type: "number", step: prm.step ?? "any", value: v ?? "",
        oninput: (e) => { arr[i] = e.target.value === "" ? null : Number(e.target.value); set([...arr]); } })));
    }
    case "layers":
      return layersEditor(value || [], (layers) => set(layers));
    default:
      return h("span", { class: "muted" }, "?");
  }
}

function switchEl(on, onToggle, { disabled = false, label = "" } = {}) {
  return h("button", { type: "button", class: `switch ${on ? "on" : ""}`, role: "switch", "aria-checked": String(on),
    "aria-label": label, disabled, onclick: (e) => { e.stopPropagation(); onToggle(!on); } }, h("span"));
}

function layersEditor(layers, onChange) {
  const host = h("div", { class: "layers" });
  const draw = () => {
    mount(host,
      h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, ["#", "Função", "Material", "Espessura (nm)", "n,k", "Arquivo n,k (λ n k)", ""].map((c) => h("th", {}, c)))),
        h("tbody", {}, layers.map((l, i) => h("tr", {},
          h("td", {}, i + 1),
          h("td", {}, h("select", { onchange: (e) => { l.role = e.target.value; onChange(layers); } },
            ["substrato", "anodo", "catodo", "HTL", "ETL", "ativa", "outra"].map((r) => h("option", { value: r, selected: r === l.role }, r)))),
          h("td", {}, h("input", { value: l.material || "", oninput: (e) => { l.material = e.target.value; onChange(layers); } })),
          h("td", {}, l.role === "substrato" ? h("span", { class: "muted small" }, "semi-infinito")
            : h("input", { type: "number", value: l.thickness_nm ?? "", style: { width: "90px" },
              oninput: (e) => { l.thickness_nm = e.target.value === "" ? null : Number(e.target.value); onChange(layers); } })),
          h("td", {}, h("select", { onchange: (e) => { l.nk = e.target.value; onChange(layers); draw(); } },
            h("option", { value: "db", selected: l.nk === "db" }, "base Lumerical"), h("option", { value: "file", selected: l.nk === "file" }, "arquivo"))),
          h("td", {}, l.nk === "file" ? h("input", { value: l.nk_file || "", placeholder: "/caminho/nk.txt",
            oninput: (e) => { l.nk_file = e.target.value; onChange(layers); } }) : h("span", { class: "muted small" }, "nome do material = base")),
          h("td", {}, h("button", { type: "button", class: "ghost icon", title: "remover",
            onclick: () => { layers.splice(i, 1); onChange(layers); draw(); } }, "✕"))))))),
      h("button", { type: "button", class: "ghost", onclick: () => { layers.push({ role: "outra", material: "", thickness_nm: null, nk: "file" }); onChange(layers); draw(); } }, "+ camada"));
  };
  draw();
  return host;
}

// ---------------------------------------------------------------------------
// Resumo compacto de cada etapa (quando recolhida)
// ---------------------------------------------------------------------------

function stageSummary(stage, values) {
  const label = (key) => {
    const prm = stage.params.find((p) => p.key === key);
    const v = values[key];
    const o = prm?.options?.find((x) => x.value === v);
    return o ? o.label : v;
  };
  // Método composto (3c) já traz a base: o resumo não repete uma base que não vai para a entrada.
  // Sem padrão neutro, funcional e base podem estar vazios: o resumo diz o que falta, nunca "null".
  const level = () => {
    const fn = values.functional ? label("functional") : null;
    if (!visible(stage.params.find((p) => p.key === "basis"), values)) return fn || "funcional a escolher";
    const basis = values.basis || null;
    if (!fn && !basis) return "funcional e base a escolher";
    return `${fn || "funcional a escolher"}/${basis || "base a escolher"}`;
  };
  switch (stage.id) {
    case "oligomer": return `N = ${(values.n_units || []).join(", ") || "—"}`;
    case "ff": return `${label("method")} · ${values.n_conformers} conformeros`;
    case "xtb": return `${label("method")} · ${values.opt_level} · ${values.etemp} K · ${values.solvation === "none" ? "gás" : `${values.solvation} ${values.solvent || "?"}`}${values.vipea ? " · IP/EA" : ""}`;
    case "stda": return `${label("method")} · até ${values.energy_window} eV · geometria ${values.geometry}`;
    case "dftb": return `${values.sk_set} · ${values.periodic ? "periódico" : "molécula"} · ${label("task")}`;
    case "dft": return `${level()} · ${label("task")}`;
    case "tddft": return `${level()} · ${values.nroots} estados · ${values.tda ? "TDA" : "RPA"}`;
    case "md": return `${label("engine")} · ${values.temperature} K · ${values.time_ps} ps · ${values.solvation === "none" ? "gás" : `${values.solvation} ${values.solvent || "?"}`}`;
    default: return "";
  }
}

// ---------------------------------------------------------------------------
// Tela
// ---------------------------------------------------------------------------

// Primeiro "Polímero N" que nenhum estudo visível usa (também "Polímero N (pessoa)", nome dado a estudos de outros).
export function suggestName(projects) {
  const used = (projects || []).map((p) => String(p.name || "").toLowerCase());
  for (let i = 1; ; i += 1) {
    const name = `Polímero ${i}`, low = name.toLowerCase();
    if (!used.some((u) => u === low || u.startsWith(`${low} (`))) return name;
  }
}

export const nameForDraft = (name, autoName) => (name.trim() === autoName ? "" : name);

export async function viewPipeline(app, ctx) {
  const [schema, projects] = await Promise.all([api.get("/api/pipeline/schema"), api.get("/api/projects")]);
  const draft = loadDraft();
  const config = structuredClone(schema.default_config);
  if (draft?.config?.fetch) config.fetch = draft.config.fetch;
  if (draft?.config && (draft.v === DRAFT_VERSION || draft.v === 5)) {
    if (draft.v === 5) delete draft.config.stages?.xtb?.params?.quad_centered;
    for (const [sid, st] of Object.entries(draft.config.stages || {})) {
      if (!config.stages[sid]) continue;
      config.stages[sid].enabled = st.enabled;
      Object.assign(config.stages[sid].params, st.params);
    }
  } else {
    applyFirstUse(config);
  }
  // Sprint leigo R2, item 1: o nome nunca trava. Vem preenchido com o primeiro "Polímero N" livre entre os estudos
  // visíveis (editável); campo apagado usa o mesmo nome. Antes: "✓ Pronto" no passo 1 e Calcular travado no passo 3.
  const autoName = suggestName(projects);
  // Venustas (#45 r1): rascunho de molécula já enviada não volta calado; começa vazio (SMILES, pontas e nome).
  const fresh = !!(draft?.smiles && draft.smiles === draft.sent);
  if (fresh) Object.assign(draft, { smiles: "", tail: null, head: null, name: "" });
  const state = {
    name: draft?.name || autoName, variant: draft?.variant || "full", smiles: draft?.smiles || "",
    tail: draft?.tail ?? null, head: draft?.head ?? null, mode: draft?.mode || "package", profile: draft?.profile || "",
    project: draft?.project || "", all: false, expanded: new Set(), help: new Set(), preview: null,
    modeChosen: !!draft?.modeChosen,  // sprint leigo, item 2: sem escolha explícita, o PolyCalc decide onde rodar
    sent: draft?.sent || null,  // R4, item 5: SMILES já enviado; o rascunho dele não é oferecido de novo
  };
  // R4, item 5: o visto só aparece num passo que a pessoa já abriu (antes "Etapas" vinha com visto sem visita).
  const visited = new Set([1]);
  const nameOf = () => state.name.trim() || autoName;
  // O nome automático não vai para o rascunho: na próxima molécula ele é sugerido de novo ("Polímero 2"), em vez de
  // voltar "Polímero 1" e bater no estudo que já existe (Censor, #44 r1).
  const persist = () => { syncChargeConfirms(); saveDraft({ ...state, name: nameForDraft(state.name, autoName), v: DRAFT_VERSION, all: undefined, expanded: undefined, help: undefined, preview: undefined, config }); };
  // Carga formal no SMILES: o pacote só sai com a confirmação explícita de carga e multiplicidade (não volta do rascunho).
  delete config.charge_declared;
  // O que o pesquisador confirma: carga e multiplicidade das etapas quânticas ligadas.
  const chargeValues = () => schema.stages.flatMap((sg) => {
    const st = config.stages[sg.id];
    const prms = st?.enabled ? sg.params.filter((p) => ["charge", "uhf", "multiplicity"].includes(p.key)) : [];
    return prms.length ? [`${sg.title}: ${prms.map((p) => `${p.label.toLowerCase()} ${st.params[p.key] ?? "—"}`).join(", ")}`] : [];
  }).join("; ") || "nenhuma etapa quântica ligada";
  // A marca vale para o que estava na tela: se os valores (ou o alvo) mudarem, ela se desfaz.
  const chargeConfirmation = (id, label, scope, target, onchange) => {
    let seen = null;
    const signature = () => JSON.stringify([chargeValues(), target()]);
    const box = h("input", { type: "checkbox", "aria-describedby": id, onchange: () => { seen = box.checked ? signature() : null; onchange(); } });
    const help = h("p", { class: "small muted", id });
    const el = h("div", {}, h("label", { class: "check-row" }, box, label), help);
    const reset = () => { box.checked = false; seen = null; };
    const sync = () => {
      if (box.checked && seen !== signature()) reset();
      help.textContent = `${scope()} Valores atuais: ${chargeValues()}. Para mudar, ajuste em “Etapas”.`;
    };
    return { el, box, reset, sync };
  };
  const applyCharge = (cfg, confirmation) => {
    if (confirmation.box.checked) cfg.charge_declared = true; else delete cfg.charge_declared;
    return cfg;
  };
  const chargeConfirm = chargeConfirmation("charge-help", "Conferi a carga e a multiplicidade das etapas quânticas",
    () => state.all ? "Vale para todos os polímeros do projeto que tenham carga formal; rode em separado os que pedirem outros valores."
      : "Necessário porque o SMILES tem átomos com carga formal.",
    () => [state.smiles, state.all, state.all ? state.project : null],
    () => { applyCharge(config, chargeConfirm); recheck(); });
  // A lista tem a própria confirmação: a da estrutura não vale para os polímeros colados.
  const listChargeConfirm = chargeConfirmation("list-charge-help", "Conferi a carga e a multiplicidade para os polímeros desta lista",
    () => "Marque se algum SMILES da lista tiver átomos com carga formal; vale para todos eles.",
    () => null, () => {});
  const syncChargeConfirms = () => { chargeConfirm.sync(); listChargeConfirm.sync(); applyCharge(config, chargeConfirm); };
  const resetChargeConfirm = () => { chargeConfirm.reset(); applyCharge(config, chargeConfirm); };

  // ---------- estrutura ----------
  const nameIn = h("input", { value: state.name, placeholder: autoName, "aria-describedby": "pc-name-help", oninput: (e) => { state.name = e.target.value; persist(); recheck(); } });
  // Cadeias laterais (E19): checkbox + janela com as duas versões; o pipeline corta de verdade quando marcado.
  state.capWith = state.variant === "truncated_h" ? "H" : (draft?.capWith || "CH3");
  const capBox = h("input", { type: "checkbox", checked: state.variant !== "full", onchange: () => setCapped(capBox.checked) });
  const variantIn = h("label", { class: "check-inline", title: "Troca as cadeias laterais alquílicas por CH3 (mesma regra do lote)" },
    capBox, " Remover cadeias laterais");
  const sideHost = h("div", { class: "side-chains" });
  let sideKey = null;
  let sideData = null;
  function setCapped(on) {
    state.variant = on ? (state.capWith === "H" ? "truncated_h" : "truncated") : "full";
    capBox.checked = on;
    persist(); renderSide(); recheck();
  }
  async function drawSideChains(pv) {
    const template = pv?.repeat_unit?.template_smiles;
    if (!template) { sideKey = null; mount(sideHost); return; }
    if (sideKey !== template) {
      sideKey = template; sideData = null;
      mount(sideHost, h("p", { class: "small muted" }, "Comparando a unidade com e sem cadeias laterais…"));
      try { sideData = await api.post("/api/structures/side-chains", { template_smiles: template }); }
      catch (err) { mount(sideHost, h("div", { class: "callout warn" }, err.message)); return; }
      if (sideKey !== template) return;
    }
    renderSide();
  }
  function renderSide() {
    const d = sideData;
    if (!d) return;
    const capped = state.variant !== "full";
    const capKey = state.capWith === "H" ? "capped_h" : "capped";
    const pane = (key, label) => {
      const chosen = (key !== "full") === capped;
      return h("button", { type: "button", class: `side-pane${chosen ? " chosen" : ""}`, "aria-pressed": String(chosen),
        onclick: () => setCapped(key !== "full") },
      h("div", { class: "row small" }, h("strong", {}, label), h("span", { class: "spacer" }),
        chosen ? h("span", { class: "badge completed" }, "vai para o cálculo") : null),
      h("div", { class: "side-svg", html: d[key].depiction.svg }),
      h("div", { class: "small muted mono" }, `${d[key].formula} · ${d[key].n_heavy_atoms} átomos pesados`));
    };
    const view3d = h("div");
    const nSel = h("select", { "aria-label": "Unidades na prévia 3D", style: { width: "auto" } }, [1, 2, 3, 4].map((n) => h("option", { value: n }, `N = ${n}`)));
    const show3d = h("button", { type: "button", class: "secondary small", onclick: async (e) => {
      e.target.disabled = true;
      mount(view3d, h("p", { class: "small muted" }, "Gerando a geometria 3D…"));
      try {
        const template = d[capped ? capKey : "full"].template_smiles;
        const g = await api.post("/api/structures/geometry", { template_smiles: template, n_units: Number(nSel.value) });
        const label = `${nameOf()} ${capped ? "sem cadeias laterais" : "com cadeias laterais"}, N = ${g.n_units}`;
        mount(view3d, molecule3d(g, { title: label, filename: `${nameOf().replace(/[^\p{L}\p{N}_-]+/gu, "_")}_${capped ? `capeada_${state.capWith}` : "completa"}_N${g.n_units}.xyz` }));
      } catch (err) { mount(view3d, h("div", { class: "callout warn" }, err.message)); }
      e.target.disabled = false;
    } }, "Ver em 3D");
    mount(sideHost, h("div", { class: "side-card" },
      h("div", { class: "row" }, glyph("sidechain", "glyph glyph-inline"), h("strong", {}, "Cadeias laterais"),
        helpTip("Cadeias laterais alquílicas (hexil, octil, 2-etil-hexil…) deixam a molécula maior e o cálculo mais caro, e mudam pouco os níveis eletrônicos do esqueleto conjugado. Removidas, elas viram CH3 (metila) ou H. Grupos ligados ao anel por O, S ou N ficam (ex.: O-CH3).", "cadeias laterais"),
        h("span", { class: "spacer" }),
        h("span", { class: "small muted" }, "clique numa das versões para escolher")),
      capped && d.changed ? h("div", { class: "row small", role: "radiogroup", "aria-label": "Capear as pontas cortadas com" },
        h("span", {}, "Capear com:"),
        ["CH3", "H"].map((c) => h("label", { class: "row small" },
          h("input", { type: "radio", name: "cap-with", value: c, checked: state.capWith === c,
            onchange: () => { state.capWith = c; setCapped(true); } }), c === "CH3" ? " CH3 (metila)" : " H"))) : null,
      d.changed ? h("p", { class: "small" }, `Ao remover: ${d.removed.join(", ")} viram ${state.capWith}.`)
        : h("p", { class: "small muted" }, "Esta unidade não tem cadeia lateral alquílica: as duas versões são iguais."),
      h("div", { class: "side-panes" }, pane("full", "Com cadeias laterais"), pane(capKey, `Sem cadeias laterais (${state.capWith})`)),
      h("div", { class: "row", style: { marginTop: "8px" } }, show3d, nSel,
        h("span", { class: "small muted" }, "Campo de força MMFF94, a mesma construção do pipeline. Arraste para girar.")),
      view3d));
  }
  const smilesIn = h("input", { class: "smiles-input", value: state.smiles, placeholder: "Cole o SMILES da unidade monomérica",
    spellcheck: "false", autocomplete: "off" });
  const viewer = h("div", { class: "viewer-host" });
  const unitInfo = h("div", { class: "unit-info" });

  // Venustas (#58 r1): só a resposta do último pedido vale. Uma resposta atrasada de um SMILES anterior mostrava a
  // sugestão (e o botão) de outra molécula; erro e campo vazio deixavam a prévia antiga e o rodapé "✓ Pronto".
  let previewSeq = 0;
  let previewFailed = null;
  async function refreshStructure() {
    const seq = ++previewSeq;
    const smi = state.smiles.trim();
    if (!smi) {
      state.preview = null; previewFailed = null;
      mount(viewer, h("div", { class: "empty soft" }, glyph("ring"), "A estrutura aparece aqui. Depois, clique na ponta de entrada (cauda) e na ponta de saída (cabeça)."));
      mount(unitInfo); drawSideChains(null); recheck(); return;
    }
    let pv;
    try {
      pv = await api.post("/api/structures/preview", { smiles: smi, tail_idx: state.tail, head_idx: state.head });
    } catch (err) {
      if (seq !== previewSeq) return;
      state.preview = null; previewFailed = err.message;
      // Venustas (#58 r2): "tente de novo" precisa de onde clicar; o passo 3 também espera por isso (recheck).
      mount(viewer, h("div", { class: "callout warn", role: "alert" }, h("p", { style: { margin: 0 } }, err.message),
        h("div", { class: "row", style: { marginTop: "6px" } },
          h("button", { type: "button", class: "secondary small", "data-retry": "preview", onclick: () => refreshStructure() }, "Tentar de novo"))));
      mount(unitInfo); drawSideChains(null); recheck(); return;
    }
    if (seq !== previewSeq) return;  // resposta de um pedido anterior: a do último ainda vem
    state.preview = pv; previewFailed = null;
    renderStructure();
    recheck();
  }
  const refreshSoon = debounce(() => { state.tail = state.head = null; refreshStructure(); persist(); }, 450);
  smilesIn.addEventListener("input", (e) => {
    state.smiles = e.target.value; resetChargeConfirm();
    // Nos 450 ms até a nova prévia, nada da molécula anterior fica clicável (sugestão, inverter) nem "✓ Pronto".
    previewSeq += 1; state.preview = null; mount(unitInfo); drawFlow(false);
    refreshSoon();
  });

  function pick(idx) {
    if (!state.preview) return;  // Censor (#58 r2): desenho da molécula anterior, com a prévia nova a caminho
    if (state.tail === idx) state.tail = null;
    else if (state.head === idx) state.head = null;
    else if (state.tail === null) state.tail = idx;
    else if (state.head === null) state.head = idx;
    else state.head = idx;
    persist();
    refreshStructure();
  }

  // R7 (G2): sugestão das pontas (servidor: a parte conjugada principal, chem/repeat_unit.py: suggest_ends) com um
  // botão para usar, e a prévia com 2 unidades ligadas, para conferir por onde a ligação passa antes de seguir.
  // Unidade com mais de um anel ou grupo ligado: o servidor não sugere (a cadeia lateral pode ser um anel) e a tela
  // diz por quê (Venustas, #58 r1).
  async function useSuggestion(sug) {
    state.tail = sug.tail; state.head = sug.head; persist();
    await refreshStructure();
    unitInfo.querySelector?.('[data-focus="swap"]')?.focus();  // o botão some; o foco vai para "⇄ inverter"
  }
  const useButton = (sug, label = "Usar as pontas sugeridas") =>
    h("button", { type: "button", class: "secondary small", onclick: () => useSuggestion(sug) }, label);
  function suggestEnds(pv) {
    if (pv.kind === "wildcard_smiles" || (state.tail !== null && state.head !== null)) return null;
    const sug = pv.suggested_ends;
    if (!sug) {
      return pv.ends_ambiguous ? h("p", { class: "small", style: { margin: "6px 0 0" } }, AMBIGUOUS_ENDS) : null;
    }
    return h("div", { class: "row small", style: { marginTop: "6px" } },
      h("span", {}, `Sugestão automática, confira: átomos ${sug.tail} e ${sug.head}, em anel ou ligação dupla ou tripla.`),
      useButton(sug));
  }
  // Aviso das pontas com a saída em um clique: a sugestão, quando há (Venustas, #58 r1).
  function endsCallout(pv) {
    const text = pv.ends_warning || (methylEnd(pv, state) ? METHYL_END : null);
    if (!text) return null;
    const sug = pv.suggested_ends;
    const other = sug && !(sug.tail === state.tail && sug.head === state.head);
    return h("div", { class: "callout warn", role: "alert" }, h("p", { style: { margin: 0 } }, text),
      other ? h("div", { class: "row", style: { marginTop: "6px" } }, useButton(sug, `Usar as pontas sugeridas (átomos ${sug.tail} e ${sug.head})`)) : null);
  }
  function dimerPreview(pv) {
    if (!pv.repeat_unit || !pv.dimer) return null;
    return h("div", { class: "dimer-preview", style: { marginTop: "8px" } },
      h("h3", { class: "small", style: { margin: 0 } }, "Prévia com 2 unidades ligadas"),  // depois do h2 do passo
      h("p", { class: "small muted", style: { margin: "2px 0 4px" } }, DIMER_HINT),
      pv.dimer.smiles && pv.dimer_depiction
        ? h("div", { class: "mol-scroll", role: "img", "aria-label": "Desenho de 2 unidades ligadas" }, moleculeViewer(pv.dimer_depiction, { maxHeight: 200 }))
        : h("div", { class: "callout fail" }, pv.dimer.message || "Não consegui ligar duas unidades com estas pontas."));
  }

  function renderStructure() {
    const pv = state.preview;
    if (!pv.valid) {
      // R7 (L7): quem digita o nome do polímero recebe "erro de sintaxe" sem saber o que é SMILES.
      mount(viewer, h("div", { class: "callout fail" }, pv.error.message,
        pv.error.code === "SYNTAX_ERROR" ? h("p", { class: "small", style: { margin: "6px 0 0" } }, SMILES_HELP) : null));
      mount(unitInfo);
      drawSideChains(null);
      return;
    }
    if (pv.kind === "wildcard_smiles") {
      mount(viewer, moleculeViewer(pv.depiction, { selection: { tail: pv.repeat_unit?.tail_atom_idx, head: pv.repeat_unit?.head_atom_idx }, maxHeight: MOL_MAX_H }));
    } else {
      keepFocus(viewer, () => mount(viewer, moleculeViewer(pv.depiction, { selectable: pv.selectable_atoms, selection: { tail: state.tail, head: state.head }, onPick: pick, interactive: true, maxHeight: MOL_MAX_H })));
    }
    const step = pv.kind === "wildcard_smiles" ? "✓ Encontramos as duas pontas de ligação."
      : state.tail === null ? "Clique na ponta de ENTRADA — cauda [*:1]"
        : state.head === null ? "Agora a ponta de SAÍDA — cabeça [*:2]" : "Pontas definidas.";
    mount(unitInfo,
      pv.kind === "wildcard_smiles"
        ? h("p", { class: "small muted", style: { margin: "0 0 6px" } }, "Os pontos azul e vermelho mostram onde uma unidade se liga à próxima.")
        : legend(),
      h("div", { class: "row" }, h("strong", { class: "step-hint" }, step), h("span", { class: "spacer" }),
        state.tail !== null ? badge("tail", `[*:1] átomo ${state.tail}`) : null,
        state.head !== null ? badge("head", `[*:2] átomo ${state.head}`) : null,
        pv.kind !== "wildcard_smiles" && state.tail !== null && state.head !== null
          ? h("button", { class: "ghost small", "data-focus": "swap", onclick: () => { [state.tail, state.head] = [state.head, state.tail]; persist(); refreshStructure(); } }, "⇄ inverter") : null),
      pv.repeat_unit ? h("div", { class: "mono small muted template" }, pv.repeat_unit.template_smiles) : null,
      pv.kind !== "wildcard_smiles" && !(state.tail !== null && state.head !== null)
        ? h("p", { class: "small muted", style: { margin: "4px 0 0" } }, "As pontas são os dois átomos por onde uma unidade se liga à vizinha, em geral na cadeia principal ou no anel, não na cadeia lateral.") : null,
      suggestEnds(pv),
      // R7 (G2): o aviso do servidor cobre a cadeia lateral e a posição errada no anel; o do CH₃ (#56) fica como reserva.
      endsCallout(pv),
      dimerPreview(pv),
      pv.unit_error ? h("div", { class: "callout fail" }, pv.unit_error.message) : null,
      (pv.summary?.warnings || []).length ? h("div", { class: "callout warn" }, pv.summary.warnings.join(" ")) : null);
    drawSideChains(pv);
  }

  // ---------- etapas ----------
  const stagesHost = h("div", { class: "stages" });
  function drawStages() {
    drawGoals();  // as caixas do passo 2 seguem as etapas (atalhos e chaves das Opções para especialista)
    mount(stagesHost, schema.stages.map((stage) => {
      const st = config.stages[stage.id];
      const open = state.expanded.has(stage.id);
      const toggle = stage.always_on ? h("span", { class: "switch on fixed", title: "sempre ativa" }, h("span"))
        : switchEl(st.enabled, (v) => { st.enabled = v; if (v) state.expanded.add(stage.id); persist(); drawStages(); recheck(); }, { label: stage.title });
      const head = h("div", { class: "stage-head", onclick: () => { open ? state.expanded.delete(stage.id) : state.expanded.add(stage.id); drawStages(); } },
        toggle,
        h("div", { class: "stage-title" },
          h("div", {}, h("strong", {}, stage.title),
            stage.program ? h("span", { class: "prog" }, stage.program) : null),
          h("div", { class: "small muted" }, st.enabled ? stageSummary(stage, st.params) : stage.summary)),
        h("span", { class: `chev ${open ? "open" : ""}` }, "›"));
      let body = null;
      if (open) {
        const basic = stage.params.filter((p) => !p.advanced && visible(p, st.params));
        const adv = stage.params.filter((p) => p.advanced && visible(p, st.params));
        const field = (prm) => {
          const key = `${stage.id}.${prm.key}`;
          const helpId = `help-${stage.id}-${prm.key}`;
          const helpOpen = state.help.has(key);
          const required = prm.source === null && !prm.optional && prm.type !== "toggle" && isEmpty(st.params[prm.key]);
          return h("div", { class: `param ${prm.type === "textarea" ? "wide" : ""}` },
            h("div", { class: "param-head" },
              h("label", {}, prm.label, prm.unit && !prm.label.includes("(") ? h("span", { class: "hint" }, ` (${prm.unit})`) : null),
              prm.help ? helpButton(prm, helpId, helpOpen, () => { helpOpen ? state.help.delete(key) : state.help.add(key); drawStages(); }) : null,
              required ? h("span", { class: "req" }, "obrigatório") : null),
            helpOpen ? helpBubble(prm, helpId) : null,
            control(prm, st.params, () => {
              // DFT: B97-3c é padrão só para otimização; ponto único exige escolha explícita do funcional.
              if (stage.id === "dft" && prm.key === "task") {
                const fn = stage.params.find((x) => x.key === "functional");
                if (st.params.task === "SP" && st.params.functional === fn.default) st.params.functional = null;
                else if (st.params.task !== "SP" && !st.params.functional) st.params.functional = fn.default;
                drawStages();
              }
              persist(); drawStagesSoon(); recheck();
            }));
        };
        body = h("div", { class: `stage-body ${st.enabled ? "" : "muted-body"}` },
          h("p", { class: "small muted" }, stage.summary),
          h("div", { class: "params" }, basic.map(field)),
          adv.length ? h("details", { class: "advanced" }, h("summary", {}, `Avançado (${adv.length})`), h("div", { class: "params" }, adv.map(field))) : null,
          (stage.notes || []).map((n) => h("p", { class: "small note" }, n)));
      }
      return h("div", { class: `stage ${st.enabled ? "on" : ""}` }, head, body);
    }));
    drawPresets();
    drawFlow(lastReady);
  }
  const drawStagesSoon = debounce(drawStages, 600);

  // ---------- execução ----------
  const modeHost = h("div");
  const checkHost = h("div", { class: "checks" });
  // Fora do checkHost, que é redesenhado a cada checagem: a caixa não perde o foco do teclado.
  const chargeHost = h("div", { class: "checks" }, chargeConfirm.el);
  chargeHost.hidden = true;
  const submitErrHost = h("div", { class: "submit-error" });
  const runBtn = h("button", { class: "primary big" }, "Gerar pacote");
  let tools = null;
  let profiles = [];
  let where = null;
  const envWarnHost = h("div");

  async function loadEnv() {
    [tools, { profiles }, where] = await Promise.all([api.get("/api/environment/tools"), api.get("/api/environment/profiles"),
      api.get("/api/environment/where-to-run").catch(() => null)]);
    if (where && !state.modeChosen) {  // botão único "Calcular": aqui, no computador de cálculo padrão ou o pacote
      state.mode = where.choice === "local" ? "local" : where.choice === "remote" ? "remote" : "package";
      if (where.choice === "remote") state.profile = where.profile;
    }
    // Sem programas aqui e sem computador de cálculo: dizer já no passo 1, não só ao executar.
    mount(envWarnHost, where?.choice === "none" ? h("div", { class: "callout warn", role: "note", style: { marginBottom: "12px" } },
      h("strong", {}, "Este computador ainda não consegue calcular espectro nem orbitais. "),
      "Você pode desenhar a molécula agora. Para calcular, peça a quem instalou o PolyCalc para ligar os programas ou um computador de cálculo. ",
      h("a", { href: "#/env" }, "Ver o que falta")) : null);
    drawMode();
  }

  function whereLine() {
    if (state.mode === "local") return "Vai rodar neste computador.";
    if (state.mode === "remote") return state.profile ? `Vai rodar no computador de cálculo ${state.profile}.` : "Escolha um computador de cálculo em Outras formas de executar.";
    return where?.choice === "none" && !state.modeChosen
      ? "Nenhum computador pode calcular agora: o PolyCalc gera um pacote para você rodar onde houver os programas."
      : "O PolyCalc gera um pacote para você rodar onde houver os programas e trazer de volta.";
  }

  function drawMode() {
    let extra = null;
    if (state.mode === "local" && tools) {
      extra = h("div", { class: "tools-inline" }, Object.entries(tools).filter(([k]) => k !== "LUMERICAL").map(([k, t]) =>
        h("span", { class: `tool ${t.found ? "ok" : "no"}`, title: t.resolved || "não encontrado" }, t.found ? "●" : "○", " ", t.label)),
        h("a", { href: "#/env" }, "configurar programas"), h("a", { href: "#/install" }, "como instalar"));
    }
    if (state.mode === "remote") {
      const profSummary = h("div", { class: "prof-summary", role: "status" });
      const drawProfSummary = () => mount(profSummary, ...profileSummary(profiles.find((p) => p.name === state.profile)));
      drawProfSummary();
      const cur = profiles.find((p) => p.name === state.profile);
      extra = h("div", {}, h("div", { class: "row" },
        h("select", { "aria-label": "Perfil de acesso", style: { maxWidth: "280px" }, onchange: (e) => { state.profile = e.target.value; state.modeChosen = true; persist(); drawMode(); recheck(); } },
          h("option", { value: "" }, profiles.length ? "— perfil de acesso —" : "nenhum perfil cadastrado"),
          profiles.map((p) => h("option", { value: p.name, selected: p.name === state.profile }, profileOption(p)))),
        cur ? badge(cur.unlocked ? "completed" : "queued", cur.unlocked ? "Desbloqueado" : "Bloqueado") : null,
        cur ? h("button", { type: "button", class: "ghost", onclick: () => unlockDialog(cur, loadEnv) }, cur.unlocked ? "trocar senha" : "desbloquear") : null,
        h("button", { type: "button", class: "ghost", onclick: () => profileForm(null, async (saved) => { state.modeChosen = true; await loadEnv(); state.mode = "remote"; state.profile = saved.name; persist(); drawMode(); recheck(); }) }, "+ novo perfil"),
        h("a", { href: "#/env" }, "gerenciar")),
        profSummary,
        h("div", { class: "row", style: { marginTop: "8px" } }, h("label", { class: "small" }, "Ao terminar, trazer para este PC"),
          h("select", { onchange: (e) => { config.fetch = e.target.value; state.modeChosen = true; persist(); drawMode(); } },  // drawMode → recheck
            FETCH_OPTIONS.map(([v, l]) => h("option", { value: v, selected: v === (config.fetch || "summary") }, l)))),
        h("p", { class: "small muted" }, FETCH_OPTIONS.find(([v]) => v === (config.fetch || "summary"))[2]));
    }
    const cards = h("div", { class: "mode-cards", role: "group", "aria-label": "Modo de execução" },
        MODES.map(([id, label, summary, tag], index) => {
          const active = id === state.mode;
          return h("button", { type: "button", class: `mode-card ${active ? "on" : ""}`, "aria-pressed": String(active),
            onclick: () => { state.mode = id; state.modeChosen = true; mount(submitErrHost); persist(); drawMode(); recheck(); } },
            h("div", { class: "mode-card-head" }, h("strong", {}, label), h("span", { class: "mode-pill" }, tag)),
            h("span", { class: "mode-card-desc" }, summary),
            h("span", { class: "mode-code", "aria-hidden": "true" }, `M-${String(index + 1).padStart(2, "0")}`));
        }));
    const others = h("details", { class: "more", open: state.modeChosen || null }, h("summary", {}, "Outras formas de executar"), cards, extra);
    mount(modeHost, h("p", { class: "where-line", role: "status" }, whereLine(),
      state.modeChosen && where ? h("button", { type: "button", class: "link back-auto", onclick: () => { state.modeChosen = false; persist(); loadEnv().then(recheck); } }, "voltar ao automático") : null),
    others);
    // Censor e Venustas (#60 r1): trocar "trazer para este PC" ou desbloquear o perfil passa por aqui; sem recheck, o
    // botão ficava "Calcular" desativado embaixo de "✓ Enviado".
    if (!sentNow()) runBtn.textContent = state.mode === "package" ? "Gerar pacote" : "Calcular";
    recheck();
  }

  function payload() {
    const pv = state.preview;
    return {
      name: nameOf(), variant: state.variant, smiles: state.smiles.trim(),
      tail_idx: pv?.kind === "monomer_smiles" ? state.tail : null, head_idx: pv?.kind === "monomer_smiles" ? state.head : null,
      project_uid: state.project || null, project_name: state.project ? null : nameOf(),
      mode: state.mode, profile: state.profile || null, config,
    };
  }

  // R7 (M4): depois de enviar, "✓ Pronto para executar" e "Calcular" ativos convidavam a mandar o mesmo cálculo de
  // novo. Guarda o que foi enviado (molécula, opções, variante e destino); enquanto nada mudar, o passo 3 diz em que pé
  // está o envio, lido do servidor (Venustas e Censor, #60 r1: antes dizia "Enviado" só porque o pedido foi aceito, e
  // travava até um envio que não começou).
  let lastSent = null;  // { uid, sig, mode, run, readFailed } ou, no lote, { sig, batch: { created, failed, pkg } }
  const sentSay = h("span", { class: "visually-hidden", role: "status" });  // sempre na tela: só fala quando muda
  function drawSent(view) {
    const key = `${lastSent.uid || ""}|${view.tone}|${view.text}`;
    if (checkHost.childNodes[0]?.getAttribute?.("data-sent") === key) return;
    const note = sentNote(view, lastSent.uid || null, state.mode === "package");
    note.setAttribute("data-sent", key);
    keepFocus(checkHost, () => mount(checkHost, note));
    sentSay.textContent = view.text;
  }
  const sendSig = () => JSON.stringify([state.all, state.variant, state.mode, state.profile || null, state.project || null, state.all ? config : payload()]);
  const sentNow = () => !!lastSent && lastSent.sig === sendSig();
  const sentLocked = () => sentNow() && sentView(lastSent).locked;
  let sentTimer = null;
  const stopFollow = () => { if (sentTimer !== null) { clearTimeout(sentTimer); ctx.pollers?.delete(sentTimer); sentTimer = null; } };
  // Relê a execução enviada enquanto o resultado não é certo (e enquanto está "não confirmado", que muda com Atualizar
  // andamento na janela). Lê o banco deste computador, não a máquina.
  function followSent() {
    stopFollow();
    const sent = lastSent;
    if (!sent?.uid || !sentView(sent).poll) return;
    sentTimer = setTimeout(async () => {
      ctx.pollers?.delete(sentTimer); sentTimer = null;
      // Censor (#60 r2): mudou o pedido (outra molécula ou opção): para de ler; voltar a ele retoma (recheck).
      if (lastSent !== sent || !sentNow() || runBtn.isConnected === false) return;
      const before = JSON.stringify(sentView(sent));
      try { sent.run = await api.get(`/api/pipeline/${sent.uid}`); sent.readFailed = false; } catch { sent.readFailed = true; }
      if (lastSent !== sent) return;
      if (sentNow() && JSON.stringify(sentView(sent)) !== before) recheck();
      followSent();
    }, sentView(sent).poll === "slow" ? REMOTE_POLL_MS : SENT_POLL_MS);  // "Enviado": devagar, até falhar ou terminar
    ctx.pollers?.add(sentTimer);
  }
  const recheck = debounce(async () => {
    mount(submitErrHost);
    syncChargeConfirms();
    if (state.all) {  // lote: o servidor confere cada polímero; aqui só precisa do projeto
      chargeHost.hidden = false;
      runBtn.disabled = !state.project || sentLocked();
      drawFlow(!!state.project);
      if (state.project && sentNow()) {  // R7 (M4): o lote acabou de ir
        const view = sentView(lastSent);
        runBtn.textContent = view.button;
        drawSent(view);
        return;
      }
      runBtn.textContent = state.mode === "package" ? "Gerar pacote" : "Calcular";
      sentSay.textContent = "";
      mount(checkHost, state.project
        ? h("div", { class: "ok-line" }, "✓ Um pipeline por polímero do projeto, na variante escolhida.")
        : h("ul", { class: "issues" }, h("li", {}, "Escolha um projeto.")));
      return;
    }
    if (sentNow() && sentView(lastSent).locked) {  // já foi aceito: não precisa conferir de novo
      const view = sentView(lastSent);
      runBtn.disabled = true;
      runBtn.textContent = view.button;
      drawFlow(true);
      drawSent(view);
      if (sentTimer === null) followSent();  // Censor (#60 r2): voltou ao mesmo cálculo: volta a acompanhar
      return;
    }
    const issues = [];
    if (!state.smiles.trim()) issues.push("Informe o SMILES.");
    else if (previewFailed) issues.push("Não consegui conferir a estrutura no passo 1. Volte a ele e clique em Tentar de novo.");
    else if (state.preview && !state.preview.valid) issues.push("SMILES inválido.");
    else if (state.preview?.kind === "monomer_smiles" && (state.tail === null || state.head === null)) issues.push("Selecione as duas pontas na estrutura.");
    // Censor (#58 r3): unidade ou prévia de 2 unidades que não se monta não é aviso: o cálculo falharia com essas pontas.
    else if (state.preview?.unit_error || (state.preview?.dimer && !state.preview.dimer.smiles)) issues.push("Não consegui montar a unidade com estas pontas no passo 1. Volte a ele e escolha outras pontas.");
    let res = { errors: [], warnings: [] };
    try { res = await api.post("/api/pipeline/preflight", payload()); } catch (err) { issues.push(err.message); }
    const errors = [...issues, ...res.errors.filter((e) => !(issues.length && /SMILES/.test(e)))];
    runBtn.disabled = errors.length > 0;
    drawFlow(errors.length === 0);
    if (!errors.length && sentNow()) {  // só chega aqui com o botão solto (falha certa)
      runBtn.textContent = state.mode === "package" ? "Gerar pacote" : "Calcular";
      drawSent(sentView(lastSent));
      if (sentTimer === null) followSent();  // a falha pode voltar a rodar pela janela (Venustas, #60 r2)
      return;
    }
    sentSay.textContent = "";
    runBtn.textContent = state.mode === "package" ? "Gerar pacote" : "Calcular";
    mount(checkHost,
      errors.length ? h("ul", { class: "issues" }, errors.map((e) => h("li", {}, e)))
        // Venustas (#58 r1): com aviso nas pontas, o passo 3 não diz "✓ Pronto" e leva de volta ao passo 1.
        : endsIssue() ? h("div", { class: "callout warn", role: "note" },
          h("p", { style: { margin: 0 } }, "Há um aviso sobre as pontas no passo 1. Confira antes de calcular. Se já conferiu, pode calcular."),
          h("div", { class: "row", style: { marginTop: "6px" } }, h("button", { type: "button", class: "secondary small", onclick: () => go(1) }, "Ver as pontas")))
        : h("div", { class: "ok-line" }, "✓ Pronto para executar."),
      // Onde o resultado fica: o estudo escolhido ou o seu estudo com o nome da molécula (o de outra pessoa não é usado).
      !errors.length ? h("p", { class: "small muted" }, state.project
        ? `Resultado no estudo ${projects.find((p) => p.uid === state.project)?.name || state.project}.`
        : `Resultado no seu estudo "${nameOf()}" (criado agora se ainda não existir).`) : null,
      res.warnings.length ? h("ul", { class: "warns" }, res.warnings.map((w) => h("li", {}, hidePaths(w)))) : null);
    chargeHost.hidden = !res.formal_charge;
  }, 350);

  // R4, item 5: depois do envio, o rascunho guarda que este SMILES já foi; ao reabrir, não pergunta "Continuar o
  // rascunho?" de um cálculo feito. Mudou o SMILES depois, volta a ser rascunho.
  const markSent = () => { state.sent = state.smiles || null; persist(); };
  let sending = false;
  runBtn.addEventListener("click", async () => {
    if (sending) return;
    sending = true;
    mount(submitErrHost);
    runBtn.disabled = true;
    const sig = sendSig();  // Censor (#60 r1): o que vale é o pedido feito, não o que mudar durante a espera
    const mode = state.mode;
    try {
      if (state.all) {
        const out = await api.post("/api/pipeline/batch", { project_uid: state.project, variant: state.variant,
          mode, profile: state.profile || null, config });
        if (!out.created.length) {
          const left = out.failed.map((f) => `${f.name} (${hidePaths(String(f.reason))})`).join("; ");
          mount(submitErrHost, h("div", { class: "callout fail", role: "alert" }, `Nenhum pedido foi feito. Ficaram de fora: ${left}.`));
          toast("Nenhum pedido foi feito. O motivo está no passo 3.", "error");
        } else {
          toast(out.failed.length ? "Parte do lote ficou de fora: veja no passo 3." : "Pedido recebido.", out.failed.length ? "error" : undefined);
          markSent();
          stopFollow();
          lastSent = { sig, batch: { created: out.created.length, failed: out.failed, pkg: mode === "package" } };
          recheck();
        }
        drawRuns();
        return;
      }
      const res = await api.post("/api/pipeline", payload());
      markSent();
      lastSent = { uid: res.uid, sig, mode, run: null, readFailed: false };
      if (sentNow()) {  // antes da janela abrir: ao fechar, o foco volta para "Abrir o envio"
        const view = sentView(lastSent);
        runBtn.textContent = view.button;
        drawSent(view);
        checkHost.querySelector?.('[data-focus="sent-open"]')?.focus();
      } else recheck();
      followSent();
      toast("Pedido recebido.");
      drawRuns();
      showPipeline(res.uid);
    } catch (err) {
      const detail = err.payload?.error?.detail;
      const what = { package: "gerar o pacote", local: "executar neste computador", remote: "enviar ao computador de cálculo" }[state.mode];
      const msg = `Não foi possível ${what}: ${Array.isArray(detail) ? detail.join(" · ") : err.message}`;
      mount(submitErrHost, h("div", { class: "callout fail", role: "alert" }, msg));
      toast(msg, "error");
    } finally { sending = false; runBtn.disabled = sentLocked(); }
  });

  // ---------- execuções recentes ----------
  const { host: runsHost, draw: drawRuns } = recentRuns(ctx);

  // ---------- lista de SMILES: vários polímeros de uma vez (E16-S01) ----------
  function parseList(text) {
    return text.split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith("#")).map((line) => {
      const cols = line.split(/[\t,;]\s*/).map((c) => c.trim());
      const [name, smiles, capped] = cols;
      return { name, smiles, ...(capped ? { capped_smiles: capped } : {}) };
    });
  }
  function listPanel() {
    const area = h("textarea", { rows: 5, spellcheck: "false", "aria-label": "Lista de polímeros", oninput: () => listChargeConfirm.reset(), placeholder: "Polimero1, [*:1]c1cc(OCCCCCC)c([*:2])s1\nOutroPolimero, [*:1]...[*:2]" });
    const out = h("div", { class: "small" });
    const go = h("button", { type: "button", onclick: async () => {
      const polymers = parseList(area.value);
      if (!polymers.length) return toast("Cole ao menos uma linha: nome, SMILES.", "error");
      if (!state.project) return toast("Escolha um projeto (acima, ao lado do nome).", "error");
      go.disabled = true;
      try {
        const res = await api.post("/api/pipeline/batch", { project_uid: state.project, variant: state.variant === "full" ? "truncated" : state.variant,
          mode: state.mode, profile: state.profile || null, config: applyCharge({ ...config }, listChargeConfirm), polymers });
        mount(out, h("p", {}, `${res.created.length} polímero(s) iniciado(s).`),
          res.failed.length ? h("ul", { class: "issues" }, res.failed.map((f) => h("li", {}, `${f.name || "(sem nome)"}: ${f.reason}`))) : null);
        drawRuns();
      } catch (err) { toast(err.message, "error"); } finally { go.disabled = false; }
    } }, "Rodar a lista");
    return h("details", { class: "panel" }, h("summary", { class: "panel-head" }, h("h2", {}, "Ou uma lista de polímeros")),
      h("p", { class: "small muted" }, "Uma linha por polímero: nome, SMILES da unidade com [*:1] e [*:2] (e, se quiser, o SMILES já capeado). A capeada com CH3 é calculada sozinha. Os cálculos quânticos rodam na capeada, os descritores na completa, com as etapas e o modo escolhidos abaixo. O projeto vem do seletor da Estrutura."),
      area, listChargeConfirm.el, h("div", { class: "row end", style: { marginTop: "8px" } }, go), out);
  }

  // ---------- avisos ----------
  const alertsHost = h("div", { class: "alerts" });
  async function drawAlerts() {
    const list = await api.get("/api/notifications").catch(() => []);
    mount(alertsHost, list.length ? list.slice(0, 6).map((n) => h("a", { class: `alert ${n.kind}`, href: n.link || "#/", title: hidePaths(n.message) },
      h("strong", {}, n.title), h("div", { class: "small muted" }, `${fmtDate(n.created_at)}${n.read ? "" : " · novo"}`)))
      : h("div", { class: "empty soft" }, "Nenhum aviso."));
    if (list.some((n) => !n.read)) api.post("/api/notifications/read", {}).catch(() => {});
  }

  const projectSel = h("select", { onchange: (e) => { state.project = e.target.value; persist(); recheck(); } },
    h("option", { value: "" }, "estudo: novo, com o nome da molécula (padrão)"),
    projects.map((p) => h("option", { value: p.uid, selected: p.uid === state.project }, `projeto: ${p.name}`)));

  // Novo cálculo em 3 passos (maquetes de UX aprovadas, 07/12/2026): Estrutura → Etapas → Executar.
  // Um passo visível por vez, com "Continuar"; os blocos são os mesmos de antes (checagens, carga formal, lote).
  state.step = 1;
  let lastReady = false;
  const unitReady = () => {
    const pv = state.preview;
    return !!pv?.valid && (pv.kind === "wildcard_smiles" || (state.tail !== null && state.head !== null));
  };
  // Venustas (#58 r1): aviso nas pontas (servidor ou CH₃), unidade ou prévia de 2 unidades que falhou: o passo 1 não
  // fica "concluído" nem diz "✓ Pronto" (não bloqueia: há unidades em que a escolha é mesmo essa).
  const endsIssue = () => {
    const pv = state.preview;
    if (state.all || !pv?.valid || pv.kind === "wildcard_smiles" || state.tail === null || state.head === null) return null;
    if (pv.unit_error || (pv.dimer && !pv.dimer.smiles)) return "Não consegui montar a unidade com estas pontas. Escolha outras.";
    if (pv.ends_warning || methylEnd(pv, state)) return "Pontas definidas: confira o aviso e a prévia com 2 unidades antes de seguir.";
    return null;
  };
  const unitMissing = () => {
    if (!state.smiles.trim()) return "Cole o SMILES da unidade.";
    if (previewFailed) return "Não consegui conferir a estrutura. Mude o SMILES ou tente de novo.";
    const pv = state.preview;
    if (pv && !pv.valid) return "O SMILES não é válido.";
    if (pv?.kind === "monomer_smiles" && (state.tail === null || state.head === null)) return "Clique nas duas pontas na estrutura.";
    return "Conferindo a estrutura…";
  };
  const STEPS = [[1, "Estrutura"], [2, "Etapas"], [3, "Executar"]];
  const stepsHost = h("ol", { class: "wz-steps", "aria-label": "Passos do novo cálculo" });
  const panes = {};
  const titles = {};
  function go(n) {
    state.step = n;
    visited.add(n);
    for (const [k, pane] of Object.entries(panes)) pane.hidden = Number(k) !== n;
    drawFlow(lastReady);
    if (n === 3) drawSummary();
    titles[n]?.focus({ preventScroll: true });
    window.scrollTo?.({ top: 0 });
  }
  const unitStatus = h("span", { class: "small", role: "status" });
  const toStages = h("button", { type: "button", class: "primary big", onclick: () => go(2) }, "Continuar: Etapas →");
  function drawFlow(ready) {
    lastReady = ready;
    const unitOk = unitReady() || state.all;
    const enabled = schema.stages.filter((sg) => config.stages[sg.id]?.enabled && !sg.always_on).length;
    const issue = unitOk && !state.all ? endsIssue() : null;
    const done = { 1: unitOk && !issue, 2: visited.has(2) && unitOk && enabled > 0, 3: false };
    mount(stepsHost, STEPS.map(([n, label]) => {
      const cur = n === state.step;
      return h("li", { class: cur ? "cur" : done[n] ? "done" : "" },
        h("button", { type: "button", "aria-current": cur ? "step" : null, onclick: () => go(n) },
          h("span", { class: "n", "aria-hidden": "true" }, done[n] && !cur ? "✓" : n), label,
          done[n] && !cur ? h("span", { class: "visually-hidden" }, " (concluído)") : null));
    }));
    toStages.disabled = !unitOk;
    // R7 (G2): com aviso nas pontas, não diz "✓ Pronto" (o leigo seguia com o polímero ligado pela cadeia lateral).
    unitStatus.className = issue ? "small warn" : unitOk ? "small ok" : "small muted";
    unitStatus.textContent = issue || (unitOk ? "✓ Pronto para o próximo passo" : unitMissing());
  }

  // Sprint leigo R1, item 1: o passo 2 pergunta o que a pessoa quer saber; as etapas e os métodos ficam para o especialista.
  const goalsHost = h("div", { class: "goals" });
  const toExec = h("button", { type: "button", class: "primary big", onclick: () => go(3) }, "Continuar: Executar →");
  const nOf = () => config.stages.oligomer?.params.n_units || [];
  const sizesText = () => (nOf().length ? `${nOf().slice(0, -1).join(", ")}${nOf().length > 1 ? " e " : ""}${nOf().at(-1)} unidade${nOf().length > 1 || nOf()[0] > 1 ? "s" : ""}` : "nenhum");
  function drawGoals() {
    const xtb = config.stages.xtb, stda = config.stages.stda;
    const spectrum = !!stda?.enabled;
    const orbitals = !!xtb?.enabled && !!xtb.params.vipea;
    const goal = (checked, title, why, onchange) => h("label", { class: "check-row goal" },
      h("input", { type: "checkbox", checked, onchange: (e) => { onchange(e.target.checked); persist(); drawGoals(); drawStages(); recheck(); } }),
      h("span", {}, h("strong", {}, title), h("span", { class: "small muted" }, ` (${why})`)));
    const nInput = h("input", { value: nOf().join(", "), style: { width: "120px" }, "aria-label": "Tamanhos da cadeia (unidades)",
      onchange: (e) => { const list = parseNList(e.target.value); if (list.length) { config.stages.oligomer.params.n_units = list; persist(); drawStages(); recheck(); } drawGoals(); } });
    const nEdit = h("span", { hidden: true }, " ", nInput);
    const sizes = sizesText();
    const fast = schema.stages.filter((sg) => config.stages[sg.id]?.enabled && !sg.always_on).every((sg) => FIRST_USE_STAGES.includes(sg.id));
    // Nada a calcular (as duas metas desmarcadas e nenhuma etapa de especialista): não deixa seguir para gerar um pacote vazio.
    const expertOnly = schema.stages.some((sg) => config.stages[sg.id]?.enabled && !sg.always_on && !FIRST_USE_STAGES.includes(sg.id));
    const nothing = !spectrum && !orbitals && !expertOnly;
    toExec.disabled = nothing;
    mount(goalsHost,
      goal(spectrum, "Espectro de absorção", "em que comprimento de onda, λ, a molécula calculada absorve", (v) => { stda.enabled = v; if (v) xtb.enabled = true; }),
      goal(orbitals, "Orbitais de fronteira", "HOMO, LUMO e a diferença entre eles, o gap", (v) => { xtb.params.vipea = v; if (v) xtb.enabled = true; }),
      nothing ? h("p", { class: "small", role: "alert" }, "Marque ao menos um: o espectro ou os orbitais.") : null,
      h("p", { style: { margin: "12px 0 2px" } }, h("strong", {}, "Tamanhos da cadeia: "), sizes, " ",
        h("button", { type: "button", class: "link", onclick: () => { nEdit.hidden = false; nInput.focus(); } }, "mudar"), nEdit),
      h("p", { class: "small muted", style: { margin: "0 0 8px" } }, "Calculamos pedaços curtos do polímero para ver a tendência quando a cadeia cresce."),
      h("p", { class: "small muted" }, fast ? "Método rápido (aproximado), já escolhido." : "Métodos escolhidos nas Opções para especialista."));
  }

  // Atalhos de etapas: só ligam e desligam; parâmetros e etapas fora da lista ficam como estão no rascunho.
  const PRESETS = [
    ["rapido", "Rápido", ["desc", "ff", "xtb"]],
    ["padrao", "Padrão", ["desc", "ff", "xtb", "stda"]],
    ["completo", "Completo", ["desc", "ff", "xtb", "dft", "stda", "tddft"]],
  ];
  const toggleable = () => schema.stages.filter((sg) => !sg.always_on).map((sg) => sg.id);
  const presetOn = (ids) => ids.every((sid) => config.stages[sid]) && toggleable().every((sid) => !!config.stages[sid]?.enabled === ids.includes(sid));
  const presetsHost = h("div", { class: "seg small", role: "group", "aria-label": "Atalhos de etapas" });
  function drawPresets() {
    mount(presetsHost, PRESETS.map(([id, label, ids]) => {
      const on = presetOn(ids);
      const names = ids.map((sid) => schema.stages.find((sg) => sg.id === sid)?.program || sid).join(" → ");
      return h("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), title: names,
        onclick: () => {
          for (const sid of toggleable()) if (config.stages[sid]) config.stages[sid].enabled = ids.includes(sid);
          persist(); drawStages(); recheck();
        } }, label);
    }));
  }
  const stageChain = () => schema.stages.filter((sg) => config.stages[sg.id]?.enabled && !sg.always_on)
    .map((sg) => sg.program && !sg.title.includes("(") ? `${sg.title} (${sg.program})` : sg.title);  // R7 (L1): sem "(RDKit, Mordred) (RDKit / Mordred)"

  // Passo 3: o que vai ser calculado, com atalho de volta a cada passo.
  const summaryHost = h("ul", { class: "sumlist" });
  function drawSummary() {
    const chain = stageChain();
    const edit = (n) => h("a", { href: "#", onclick: (e) => { e.preventDefault(); go(n); } }, "editar");
    mount(summaryHost,
      h("li", {}, h("b", {}, "Estrutura"), state.all ? h("span", {}, "todos os polímeros do projeto escolhido",  // Venustas (#64): variante e tamanhos também no lote
          state.variant !== "full" ? ` · sem cadeias laterais (${state.capWith})` : " · com as cadeias laterais", ` · ${sizesText()}`)
        // R7 (L1): o SMILES com as pontas escolhidas ([*:1] e [*:2]) e os tamanhos que vão ser calculados.
        : h("span", {}, `${nameOf()} · `, h("span", { class: "mono" }, state.preview?.repeat_unit?.template_smiles || state.smiles.trim() || "—"),
          state.variant !== "full" ? ` · sem cadeias laterais (${state.capWith})` : "", ` · ${sizesText()}`), h("span", { class: "spacer" }), edit(1)),
      h("li", {}, h("b", {}, "Etapas"), h("span", {}, chain.length ? chain.join(" → ") : "nenhuma etapa ligada"), h("span", { class: "spacer" }), edit(2)));
  }

  const runsToggle = h("button", { type: "button", class: "secondary", "aria-expanded": "false", "aria-controls": "pipeline-side",
    onclick: () => {
      const open = side.hidden;
      side.hidden = !open;
      runsToggle.setAttribute("aria-expanded", String(open));
      layout.classList[open ? "remove" : "add"]("no-side");
    } }, "Execuções e avisos");
  const side = h("aside", { class: "pipeline-side", id: "pipeline-side" }, h("h3", {}, "Execuções"), runsHost, h("h3", {}, "Avisos"), alertsHost,
    h("div", { class: "side-links" }, h("a", { href: "#/projects" }, "Estudos e datasets →"), h("a", { href: "#/env" }, "Ambiente: programas e computadores de cálculo →")));
  side.hidden = true;
  const title = (n, text) => (titles[n] = h("h2", { class: "wz-title", tabindex: "-1", id: `wz-t${n}` }, text));
  // Sprint leigo R1, item 6: o Novo cálculo não abre em silêncio com o anterior; pergunta se continua o rascunho.
  // O nome automático não vai para o rascunho (#44): sem nome digitado, a pergunta não fala de "sem nome".
  const draftLabel = draft?.smiles && draft.smiles !== draft.sent ? (draft.name || "").trim() : null;
  const draftAsk = draftLabel !== null ? h("div", { class: "callout", role: "status", style: { marginBottom: "12px" } },
    h("span", {}, draftLabel ? `Continuar o rascunho de ${draftLabel}?` : "Continuar o rascunho anterior?"), " ",
    h("button", { type: "button", class: "secondary small", onclick: () => draftAsk.remove() }, "Continuar"), " ",
    h("button", { type: "button", class: "ghost small", onclick: () => { saveDraft(null); location.reload(); } }, "Começar do zero")) : null;
  panes[1] = h("section", { class: "panel wz-pane", id: "sec-estrutura", "aria-labelledby": "wz-t1" },
    title(1, "Qual é a unidade repetitiva?"),
    h("p", { class: "muted wz-lead" }, PURPOSE),
    envWarnHost,  // ordem pedida pela Venustas: propósito, aviso de que não dá para calcular, rascunho
    draftAsk,
    h("label", { class: "fld-label", for: "pc-smiles" }, "SMILES da unidade (com [*:1] e [*:2] nas pontas, ou clique nas pontas)"),
    h("div", { class: "struct-row" }, smilesIn),
    viewer, unitInfo,
    h("label", { class: "fld-label", for: "pc-name" }, "Nome"),
    h("div", { class: "struct-row" }, nameIn),
    h("p", { class: "small muted", id: "pc-name-help", style: { margin: "2px 0 0" } }, "Pode trocar: é o nome que aparece nos resultados."),
    h("details", { class: "more" }, h("summary", {}, "Mais opções"),
      h("p", { class: "small muted" }, "Cadeias laterais, projeto onde o cálculo fica guardado e vários polímeros de uma vez."),
      h("div", { class: "struct-row two" }, variantIn, projectSel), sideHost, listPanel()),
    h("div", { class: "wz-footer" }, unitStatus, h("span", { class: "spacer" }), toStages));
  panes[2] = h("section", { class: "panel wz-pane", id: "sec-etapas", "aria-labelledby": "wz-t2", hidden: true },
    title(2, "O que você quer descobrir?"),
    goalsHost,
    h("details", { class: "more expert" }, h("summary", {}, "Opções para especialista"),
      h("div", { class: "row", style: { margin: "10px 0 14px" } }, h("span", { class: "small muted" }, "Atalho:"), presetsHost,
        h("span", { class: "spacer" }),
        h("button", { class: "ghost small", onclick: () => { if (confirmReset()) { saveDraft(null); location.reload(); } } }, "restaurar padrões")),
      h("p", { class: "small muted" }, "Ligue ou desligue cada etapa; clique no nome para ver os parâmetros. Os avançados ficam recolhidos dentro de cada etapa."),
      stagesHost),
    h("div", { class: "wz-footer" }, h("button", { type: "button", class: "secondary", onclick: () => go(1) }, "← Estrutura"),
      h("span", { class: "spacer" }), toExec));
  panes[3] = h("section", { class: "panel wz-pane", id: "sec-execucao", "aria-labelledby": "wz-t3", hidden: true },
    title(3, "Confira e execute"),
    summaryHost,
    h("h3", {}, "Onde executar"),
    modeHost,
    h("label", { class: "check-row" },
      h("input", { type: "checkbox", onchange: (e) => { state.all = e.target.checked; syncChargeConfirms(); drawSummary(); recheck(); } }),
      " Aplicar a todos os polímeros do projeto escolhido"),  // R7 (L1): a variante está na linha "Estrutura"
    checkHost, sentSay, chargeHost, submitErrHost,
    h("div", { class: "wz-footer" }, h("button", { type: "button", class: "secondary", onclick: () => go(2) }, "← Etapas"),
      h("span", { class: "spacer" }), runBtn));
  smilesIn.id = "pc-smiles";
  nameIn.id = "pc-name";
  const layout = h("div", { class: "pipeline-layout no-side" }, h("div", { class: "pipeline-main" }, panes[1], panes[2], panes[3]), side);
  mount(app,
    h("div", { class: "page-head" },
      h("div", {}, h("h1", {}, "Novo cálculo")),
      h("div", { class: "row" }, runsToggle, h("a", { class: "button secondary", href: "#/install" }, "Guia de instalação"))),
    stepsHost, layout);

  syncChargeConfirms();
  drawStages();
  drawRuns();
  drawAlerts();
  await loadEnv();
  await refreshStructure();
  recheck();
}

function confirmReset() {
  try { return window.confirm("Restaurar a configuração padrão (descarta o rascunho atual)?"); } catch { return true; }
}

// Estados de pipeline em que a tela volta a ler a lista/janela sozinha (só GET; a consulta ao cluster é só por botão).
const LIVE = ["preparing", "running", "collecting"];
const resultsHref = (projectUid) => `#/p/${projectUid}/analysis`;
// IRIS (lote 2): "Ver resultados" só quando há execução registrada (lista e janela), com o nome no aria-label (vários
// links iguais na lista).
const hasResults = (r) => Boolean(r.project_uid && r.run_uids && r.run_uids.length);
const resultsLabel = (r) => `Ver resultados de ${r.name} nos gráficos`;

// IRIS (lote 2): a leitura periódica redesenha só quando algo mudou e, quando redesenha, devolve o foco do teclado ao
// elemento equivalente (mesmo data-focus). Antes, a cada 2,5–3 s o link ou o botão focado era recriado e o foco se perdia.
export function keepFocus(host, render) {
  const active = document.activeElement;
  const key = active && typeof host.contains === "function" && host.contains(active) && active.getAttribute
    ? active.getAttribute("data-focus") : null;
  render();
  if (!key) return;
  const again = host.querySelector(`[data-focus="${key}"]`);
  if (again) again.focus();
}

// UX v2, lote 2: lista "Execuções" com um laço só de atualização. O temporizador vai para ctx.pollers, que a troca de
// rota limpa (app.js: stopPollers); cada nova leitura cancela a anterior, e nada volta a ler com a lista fora da tela.
// Antes, cada visita e cada envio somavam um laço setTimeout(drawRuns, 2500) que nunca era cancelado.
// R7: com anel aromático na unidade, ponta num CH3 costuma ser o fim de uma cadeia lateral escolhido por engano.
// Só avisa (há unidades em que o CH3 é mesmo a ponta); não bloqueia.
export function methylEnd(pv, { tail, head }) {
  if (pv.kind === "wildcard_smiles") return false;
  const atoms = pv.depiction?.atoms || [];
  if (!atoms.some((a) => a.is_aromatic)) return false;
  return atoms.some((a) => (a.idx === tail || a.idx === head) && !a.is_aromatic && a.total_hs === 3);
}

// R7 (M4), Venustas (#60 r1): o passo 3 depois do envio segue o estado real da execução enviada. ``locked``: o mesmo
// cálculo não pode ser pedido de novo (está indo, foi, terminou ou pode estar rodando); ``poll``: o resultado ainda
// pode mudar e a tela relê a execução. Falha certa ("não começou", falhou) solta o botão.
const SENT_POLL_MS = 3000;
export function sentView(sent) {
  if (sent.batch) {
    const { created, failed, pkg } = sent.batch;
    const total = created + failed.length;
    const text = failed.length
      ? `${created} de ${total} pedidos. Ficaram de fora: ${failed.map((f) => `${f.name} (${hidePaths(String(f.reason))})`).join("; ")}. Para esses, desmarque Aplicar a todos e calcule um por vez; repetir o lote calcula de novo os que já foram.`
      : created === 1 ? (pkg ? "✓ 1 pacote pedido. Para ver e baixar, clique em Execuções e avisos, no alto da tela."
        : "✓ 1 cálculo pedido. Para ver como está, clique em Execuções e avisos, no alto da tela.")
      : pkg ? `✓ ${created} pacotes pedidos, um por polímero. Para ver e baixar cada um, clique em Execuções e avisos, no alto da tela.`
        : `✓ ${created} cálculos pedidos, um por polímero. Para ver como cada um está, clique em Execuções e avisos, no alto da tela.`;
    return { locked: true, button: "Pedido feito", tone: failed.length ? "warn" : "ok", text };
  }
  const r = sent.run;
  const wait = (button, text) => ({ locked: true, poll: true, button, tone: "info", text });
  const failedText = "O último cálculo falhou. Abra para ver o motivo antes de repetir.";
  if (sent.readFailed && r?.status !== "failed") return wait("Pedido feito", "Pedido recebido, mas não consegui ler o andamento. Abra o envio antes de enviar de novo.");
  if (!r) {
    return sent.mode === "package" ? wait("Gerando…", "Gerando o pacote.")
      : sent.mode === "local" ? wait("Calculando", "Cálculo pedido neste computador. Para calcular outra coisa, mude a molécula ou as opções.")
        : wait("Enviando…", "Preparando o envio. O cálculo ainda não chegou ao computador de cálculo.");
  }
  if (r.status === "completed" || r.status === "completed_with_warnings") {
    return { locked: true, button: "Concluído", tone: r.status === "completed" ? "ok" : "warn",
      text: r.status === "completed" ? "✓ Cálculo concluído." : "Cálculo concluído com ressalva." };
  }
  if (sent.mode === "remote" && sendUnconfirmed(r)) {
    return { ...wait("Não confirmado", "Envio não confirmado: o cálculo pode estar rodando. Abra o envio e clique em Atualizar andamento antes de enviar de novo."), tone: "warn" };
  }
  if (sent.mode === "remote" && sendNotSent(r)) {
    return { locked: false, poll: true, tone: "fail", text: "O último envio não começou. Abra o envio para ver o motivo; depois de corrigir, clique em Calcular." };
  }
  if (r.status === "failed") return { locked: false, poll: true, tone: "fail", text: failedText };
  if (sent.mode === "package") {
    return r.status === "ready" ? { locked: true, button: "Pacote gerado", tone: "ok", text: "✓ Pacote gerado. Falta calcular: abra o pacote para baixar." }
      : wait("Gerando…", "Gerando o pacote.");
  }
  if (sent.mode === "local") return wait("Calculando", "Cálculo pedido neste computador. Para calcular outra coisa, mude a molécula ou as opções.");
  // Venustas (#60 r3): reenvio após falha guarda o id antigo; enquanto prepara, ainda não é "Enviado".
  if (r.remote_job_id && r.status === "preparing") return wait("Enviando…", "Preparando o reenvio. O cálculo ainda não recomeçou no computador de cálculo.");
  if (r.remote_job_id) return { locked: true, poll: "slow", button: "Enviado", tone: "ok", text: "✓ Enviado ao computador de cálculo. Para calcular outra coisa, mude a molécula ou as opções." };
  return wait("Enviando…", "Preparando o envio. O cálculo ainda não chegou ao computador de cálculo.");
}
function sentNote(view, uid = null, pkg = false) {
  const open = uid ? h("button", { type: "button", class: "link small", "data-focus": "sent-open",
    onclick: ((u) => () => showPipeline(u))(uid) }, pkg ? "Abrir o pacote" : "Abrir o envio") : null;
  const cls = { ok: "ok-line", warn: "callout warn", fail: "callout fail", info: "small" }[view.tone];
  return h("div", { class: cls }, view.text, open ? " " : null, open);
}

// R7 (G2), textos da Venustas (#58 r1).
const AMBIGUOUS_ENDS = "Esta unidade tem mais de um anel ou grupo ligado: o PolyCalc não sugere as pontas. Escolha os átomos por onde a cadeia continua e confira a prévia com 2 unidades.";
const DIMER_HINT = "Veja a ligação nova, entre as duas cópias. Ela deve unir os átomos por onde a cadeia do polímero continua, e não um grupo lateral, mesmo que esse grupo seja um anel.";
const METHYL_END = "Confira as pontas: uma delas está num CH₃. Se for o fim de uma cadeia lateral, o polímero sai errado. Clique nela para desmarcar e escolha o átomo da cadeia principal.";

// Altura do desenho no passo 1 (CSS #sec-estrutura .svg-host svg): as plaquetas [*:n] crescem para caber nela.
const MOL_MAX_H = 280;

// Pacote gerado e ainda não rodado: "falta calcular" (o estado "ready" seria lido como concluído). Mesma regra na barra
// de execuções e na janela do pipeline.
const isPackageReady = (r) => r.mode === "package" && r.status === "ready";
// R6 (condição da Venustas no #51): com o pacote copiado e o início sem confirmação, o cálculo pode estar rodando; aí a
// tela diz "não confirmado", nunca "não foi enviado". As regras ficam em states.js (também usadas na Visão geral).
const isNotSent = sendNotSent;
const isUnconfirmed = sendUnconfirmed;
const unsentLabel = (r) => isNotSent(r) ? "não começou" : isUnconfirmed(r) ? "não confirmado" : null;
// Job no computador de cálculo ainda não terminado: o andamento só muda consultando a máquina (refresh).
// R7 (L2): no envio ao computador de cálculo, as execuções registradas antes do fim são só as geometrias de partida
// e o pacote é o que foi enviado; "Ver resultados" e "Baixar pacote" esperam o cálculo terminar.
const REMOTE_BUSY = ["preparing", "submitted", "running", "collecting"];  // estados de envio (db/models.py)
const remoteBusy = (r) => r.mode === "remote" && REMOTE_BUSY.includes(r.status);
const isRemoteWaiting = (r) => r.mode === "remote" && !!r.remote_job_id && ["submitted", "running"].includes(r.status);
const REMOTE_POLL_MS = 30000;
const runCount = (n) => `${n} ${n === 1 ? "execução registrada" : "execuções registradas"} no projeto`;

export function recentRuns(ctx = {}) {
  const host = h("div", { class: "runs" });
  const pollers = ctx.pollers || new Set();
  let timer = null;
  let visits = 0;
  let drawnSig = null;
  const stop = () => { if (timer !== null) { clearTimeout(timer); pollers.delete(timer); timer = null; } };
  async function draw() {
    stop();
    const mine = ++visits;
    const runs = await api.get("/api/pipeline?limit=12");
    if (mine !== visits) return;  // outra leitura começou depois desta
    const sig = JSON.stringify(runs.map((r) => [r.uid, r.name, r.status, r.mode, r.created_at, r.project_uid, (r.run_uids || []).length, r.stage_status]));
    if (sig !== drawnSig) {
      drawnSig = sig;
      keepFocus(host, () => mount(host, runs.length ? runs.map((r) => h("div", { class: "run-entry" },
        h("button", { class: "run-item", "data-focus": `run:${r.uid}`, onclick: () => showPipeline(r.uid) },
          h("div", { class: "row" }, h("strong", {}, r.name), h("span", { class: "spacer" }),
            isPackageReady(r) ? h("span", { class: "badge warning" }, "Falta calcular") : badge(r.status, sendStatusLabel(r) || undefined)),
          h("div", { class: "small muted" }, `${MODES.find((m) => m[0] === r.mode)?.[1] || r.mode} · ${fmtDate(r.created_at)}`),
          stageDots(r)),
        hasResults(r) && !isPackageReady(r) && !unsentLabel(r) && !remoteBusy(r) ? h("a", { class: "run-link small", href: resultsHref(r.project_uid), "data-focus": `results:${r.uid}`,
          "aria-label": resultsLabel(r) }, "Ver resultados") : null))
        : h("div", { class: "empty soft" }, glyph("chain"), "Nenhuma execução ainda.")));
    }
    if (runs.some((r) => LIVE.includes(r.status))) {
      timer = setTimeout(() => { pollers.delete(timer); timer = null; if (host.isConnected !== false) draw(); }, 2500);
      pollers.add(timer);
    }
  }
  return { host, draw, stop };
}

// R7 (M2): o envio em andamento aparece também em Cálculos e Acompanhamento (antes: "Nenhum plano ainda" e nenhuma
// execução enquanto o cálculo rodava), com o mesmo rótulo da janela e o botão para abrir.
// Venustas (#59 r1): "os resultados entram aqui" nem sempre é verdade (fila sem e-mail, acompanhamento parado, coleta
// interrompida); o cartão diz como conferir. role="note": é uma região com botões, não um aviso que o leitor relê.
export function liveSendsCard(sends) {
  if (!sends.length) return null;
  return h("div", { class: "callout", role: "note" },
    h("strong", {}, sends.length === 1 ? "Cálculo no computador de cálculo" : `${sends.length} cálculos no computador de cálculo`),
    h("ul", { class: "small", style: { margin: "4px 0 0", paddingLeft: "18px" } }, sends.map((p) => h("li", {},
      `${p.name} · ${sendStatusLabel(p)}. Para conferir se já terminou, abra o envio e clique em Atualizar andamento. `,
      h("button", { type: "button", class: "link small", "data-focus": `send:${p.uid}`, onclick: () => showPipeline(p.uid) }, "Abrir o envio")))));
}

// Venustas (#59 r1): o cartão (e o que se inscreve em onChange) se relê a cada 30 s e troca só a si mesmo, sem
// redesenhar a aba (Dados e Cálculos têm o que a pessoa marcou ou digitou); some quando o envio termina. Relê a lista
// deste computador, não a máquina. Para sozinho quando sai da tela ou não há mais envio; a troca de rota também limpa.
export const LIVE_SENDS_MS = 30000;
export function liveSendsBlock(projectUid, pipes, { pollers, get = (u) => api.get(u), every = LIVE_SENDS_MS, onChange } = {}) {
  const host = h("div");
  let sig = null;
  const draw = (all) => {
    const sends = liveSends(all, projectUid);
    const next = sends.map((p) => `${p.uid}:${sendStatusLabel(p)}`).join("|");
    if (next === sig) return;
    const first = sig === null;
    sig = next;
    keepFocus(host, () => mount(host, liveSendsCard(sends)));
    if (!first) onChange?.(sends, all);
  };
  draw(pipes);
  if (!sig || !pollers) return host;
  let reading = 0;  // a leitura mais nova vence: uma resposta atrasada não desenha estado velho
  const id = setInterval(async () => {
    if (!host.isConnected) { clearInterval(id); pollers.delete(id); return; }
    if (document.visibilityState === "hidden") return;  // aba do navegador escondida: não lê
    const mine = ++reading;
    let all;
    try { all = await get("/api/pipeline?limit=50"); } catch { return; }
    if (mine !== reading || !host.isConnected) return;
    draw(all);
    if (!sig) { clearInterval(id); pollers.delete(id); }
  }, every);
  pollers.add(id);
  return host;
}

// Pedido 1350: etapa que rodou mas cujo cálculo tem aviso (a API já entrega o pior estado das execuções da etapa).
export const STAGE_WARNED = "completed_with_warnings";
const stageLabel = (st) => (st === STAGE_WARNED ? "Concluído com aviso" : stateLabel(st));

function stageDots(r) {
  const mols = Object.entries(r.stage_status || {});
  if (!mols.length) return null;
  return h("div", { class: "dots" }, mols.map(([mol, stages]) => h("div", { class: "dot-row", title: mol },
    h("span", { class: "mol" }, mol.replace(/^.*_N/, "N")),
    Object.entries(stages).map(([sid, st]) => {
      const label = isPackageReady(r) && st === "pending" ? "falta calcular"
        : unsentLabel(r) && ["pending", "queued", "submitted"].includes(st) ? unsentLabel(r)
          : sendStatusLabel(r) && ["pending", "queued", "submitted"].includes(st) ? "aguardando" : stageLabel(st);  // R7 (M3)
      return h("span", { class: `dot ${st}`, role: "img", title: `${sid}: ${label}`, "aria-label": `${sid}: ${label}` });
    }))));
}

// ---------------------------------------------------------------------------
// Detalhe de uma execução
// ---------------------------------------------------------------------------

// Uma janela de pipeline aberta por vez: o laço de atualização da anterior é cancelado ao abrir outra.
let pipelineTimer = null;
// Etapas na ordem do pipeline (inputs.RUN_ORDER), com a geometria (ff) na frente. Antes a lista era fixa e sem md e scan.
const STAGE_COLUMNS = ["ff", "xtb", "stda", "dftb", "dft", "tddft", "md", "scan"];

// Sprint leigo R1, item 3: andamento em português simples, sem códigos de etapa. A tabela técnica fica em "Detalhes".
const STAGE_PLAIN = { ff: "montando a molécula", xtb: "achando a forma da molécula", stda: "calculando o espectro",
  dftb: "calculando com DFTB+", dft: "refinando a forma (DFT)", tddft: "calculando o espectro (TD-DFT)",
  md: "simulando o movimento", scan: "girando as ligações" };
const STAGE_DONE = ["completed", "completed_with_warnings", "done", "ok"];
const STAGE_BAD = ["failed", "skipped"];
const unitsText = (n, pattern) => `${n ? `${n} unidade${n > 1 ? "s" : ""}` : "oligômero"}${pattern ? ` · ${pattern}` : ""}`;
// O que cada etapa entrega, para dizer o que ficou pronto e o que não terminou numa falha parcial.
const STAGE_RESULT = { xtb: "orbitais", stda: "espectro", dft: "orbitais (DFT)", tddft: "espectro (TD-DFT)",
  dftb: "DFTB+", md: "simulação", scan: "varredura" };
const andJoin = (list) => (list.length > 1 ? `${list.slice(0, -1).join(", ")} e ${list.at(-1)}` : list[0] || "");
function failedText(st, stages) {
  const done = stages.filter((sid) => STAGE_RESULT[sid] && STAGE_DONE.includes(st[sid])).map((sid) => STAGE_RESULT[sid]);
  const bad = stages.filter((sid) => STAGE_RESULT[sid] && STAGE_BAD.includes(st[sid])).map((sid) => STAGE_RESULT[sid]);
  if (!bad.length) return ": não terminou";
  const plural = (list) => list.length > 1 || /s$/.test(list[0].split(" ")[0]);  // "orbitais prontos", "espectro pronto"
  return `: ${done.length ? `${andJoin(done)} pronto${plural(done) ? "s" : ""}; ` : ""}${andJoin(bad)} não ${plural(bad) ? "terminaram" : "terminou"}`;
}
// Pedido 1350: um clique abre os avisos da linha, em frase simples, com a etapa onde apareceram e o que afetam. Vale
// também para a linha que falhou ou ficou pela metade quando a leitura deixou frases (Censor e Venustas, PR 100 r1).
const STAGE_NAME = { ff: "geometria", ...DIAG_STAGE_NAME };
const warnOpen = new Set();  // a janela se redesenha (3 s/30 s): a lista aberta continua aberta
function warningList(p, x, stages) {
  const per = (p.stage_warnings || {})[x.mol] || {};
  return stages.flatMap((sid) => (per[sid]?.length ? per[sid]
    : x.st[sid] === STAGE_WARNED ? [{ text: "o cálculo terminou com um aviso; para ler o detalhe, abra o estudo na aba "
      + "Cálculos e clique no cálculo." }] : []).map((w) => ({ sid, ...w })));
}
function stageWarnings(p, x, list, kind, label) {
  const key = `${p.uid}:${x.mol}`;
  return h("details", { class: `pp-item ${kind}`, open: warnOpen.has(key) || null,
    ontoggle: (e) => { if (e.target.open) warnOpen.add(key); else warnOpen.delete(key); } },
  h("summary", {}, label),
  h("ul", { class: "small", style: { margin: "4px 0 0", paddingLeft: "20px" } }, list.map((w) => h("li", {},
    h("strong", {}, `${STAGE_NAME[w.sid] || w.sid}: `), hidePaths(w.text),
    w.affects ? h("div", {}, w.affects) : null, w.fix ? h("div", { class: "muted" }, w.fix) : null))));
}

export function plainProgress(p, stages) {
  // Pasta "<nome>_N<n>" ou, num pacote com os dois padrões, "<nome>_N<n>_anti|syn".
  const mols = Object.entries(p.stage_status || {}).map(([mol, st]) => {
    const m = /_N(\d+)(?:_(anti|syn))?$/.exec(mol);
    return { mol, n: Number(m?.[1]) || null, pattern: m?.[2] || null, st };
  }).sort((a, b) => (a.n ?? 0) - (b.n ?? 0) || (a.pattern || "").localeCompare(b.pattern || ""));
  if (!mols.length) return null;
  const stateOf = (st) => {
    const vals = stages.map((sid) => st[sid]).filter(Boolean);
    const cur = stages.find((sid) => st[sid] === "running");
    if (cur) return { kind: "running", stage: cur };
    if (vals.length && vals.every((v) => STAGE_DONE.includes(v))) {
      return { kind: vals.includes(STAGE_WARNED) ? "warning" : "done" };  // pedido 1350: pronto, mas com aviso
    }
    if (vals.some((v) => STAGE_BAD.includes(v)) && !vals.some((v) => v === "pending")) return { kind: "failed" };
    return { kind: vals.some((v) => STAGE_DONE.includes(v)) ? "partial" : "waiting" };
  };
  const items = mols.map((m) => ({ ...m, state: stateOf(m.st) }));
  const running = items.find((x) => x.state.kind === "running");
  const warned = items.filter((x) => x.state.kind === "warning").length;
  const done = items.filter((x) => x.state.kind === "done").length + warned;
  const head = done === items.length ? `${p.name}: tudo calculado${warned ? `, ${warned} com aviso` : ""}`
    : running ? `${p.name}: calculando ${unitsText(running.n, running.pattern)} (${items.indexOf(running) + 1} de ${items.length})`
      : `${p.name}: ${done} de ${items.length} prontos`;
  const mark = { done: "✓", warning: "!", running: "●", failed: "✕", partial: "◐", waiting: "○" };
  return h("div", { class: "plain-progress", role: "status" },
    h("strong", {}, head),
    h("div", { class: "row small" }, items.map((x) => {
      const kind = x.state.kind;
      const label = `${mark[kind]} ${unitsText(x.n, x.pattern)}${kind === "warning" ? ": concluído com aviso"
        : kind === "running" ? `: ${STAGE_PLAIN[x.state.stage] || "calculando"}…` : kind === "failed" ? failedText(x.st, stages) : ""}`;
      const list = kind === "running" ? [] : warningList(p, x, stages);
      return list.length ? stageWarnings(p, x, list, kind, label) : h("span", { class: `pp-item ${kind}` }, label);
    })),
    // O tempo típico só vale para as etapas rápidas do primeiro uso (sem DFT, TD-DFT, MD nem varredura).
    running && stages.every((sid) => sid === "ff" || FIRST_USE_STAGES.includes(sid)) ? h("p", { class: "small muted", style: { margin: "4px 0 0" } }, "Costuma levar de segundos a poucos minutos. Pode sair desta tela.") : null);
}

// Sprint leigo R4, item 2: "Atenção" diz por quê. Cada motivo em frase simples, onde aconteceu e o que afeta; o texto
// gravado fica em "Detalhe técnico". Sem motivo nas execuções, diz que tudo foi calculado e onde olhar.
export function warningReasons(p) {
  if (p.status !== "completed_with_warnings") return null;
  const reasons = p.run_warnings || [];
  if (!reasons.length) {
    return p.warnings.length || p.errors.length ? null : h("div", { class: "callout warn", role: "note" },
      h("strong", {}, "Por que “Atenção”: "), "o cálculo terminou com um aviso. Veja os detalhes técnicos abaixo.");
  }
  return h("div", { class: "callout warn warn-reasons", role: "note" },
    h("strong", {}, "Por que “Atenção”:"),
    h("ul", { class: "small", style: { margin: "6px 0 0", paddingLeft: "20px" } }, reasons.map((r) => h("li", {},
      r.text, r.where?.length ? h("span", { class: "muted" }, ` (${r.where.join("; ")})`) : null,
      r.affects ? h("div", {}, r.affects) : null,
      r.fix ? h("div", { class: "muted" }, r.fix) : null,
      r.kind !== "other" && r.details?.length ? h("details", {}, h("summary", {}, "Detalhe técnico"),
        r.details.map((d) => h("div", { class: "mono" }, hidePaths(d)))) : null))));
}

export async function showPipeline(uid) {
  clearTimeout(pipelineTimer);
  pipelineTimer = null;
  let p = await api.get(`/api/pipeline/${uid}`);
  const viewerHost = h("div");
  const importPath = h("input", { placeholder: hidePaths(p.package_dir) || "/caminho/do/pacote/executado", "aria-label": "Pasta do pacote executado" });
  // Sprint leigo R1, item 4: baixar, o que fazer depois e a lista de arquivos ficam na parte que se atualiza; antes eram
  // montados uma vez, antes de o pacote existir, e só apareciam reabrindo a janela.
  const packageHost = h("div");
  const filesHost = h("div");
  let drawnPackage = null;
  let detailsOpen = false;  // a leitura de 3 s redesenha: a tabela técnica fica aberta se a pessoa abriu
  const packageReady = () => isPackageReady(p);
  const importDone = (r) => { toast(`${r.imported.length} resultados importados.`); showPipeline(uid); };
  // UX v2, lote 2: só esta parte muda sozinha a cada 3 s. A janela não é reaberta: rolagem, arquivo aberto e o que foi
  // digitado em "Importar" ficam como estão.
  const statusHost = h("span");
  const liveHost = h("div", { class: "pipeline-live" });
  const diagHost = h("div");
  const linksHost = h("span", { class: "row" });
  let drawnStatus = null;
  let drawnLinks = null;
  // Sprint leigo R2, item 2: o botão fica na parte que se atualiza. Montado uma vez, faltava quando a janela abria
  // antes de o job existir, e a frase de baixo mandava clicar num botão que não estava lá.
  const refreshHost = h("span");
  let drawnRefresh = null;
  // Consulta automática ao computador de cálculo: para no primeiro erro que não seja "fora do ar" (ex.: chave
  // recusada — repetir a cada 30 s pode fazer a máquina bloquear este servidor) e depois de 3 "fora do ar" seguidos.
  let remoteFails = 0;
  let remoteStopped = null;
  // R7 (G1): o que acontece se a janela fechar, conforme o campo ``follow`` da API (Venustas, #57 r1).
  const WINDOW_FOLLOW = {
    auto: "Se fechar a janela, o PolyCalc continua conferindo sozinho, a cada poucos minutos, e os resultados aparecem em Resultados.",
    stopped: "Com a janela fechada, o PolyCalc não está conferindo: ele parou depois de um erro. Para ele voltar, clique em Atualizar andamento.",
    off: "Se fechar a janela, o cálculo continua, mas o PolyCalc não confere sozinho: abra este envio de novo para ver o andamento.",
    queue: "Se fechar a janela, o cálculo continua. Sem o e-mail da fila ou a consulta automática ligados (Avançado → Ambiente), o PolyCalc pode não ver sozinho que o cálculo terminou.",
  };
  // Venustas (#57 r2): sem o perfil, nem esta janela consegue conferir; a frase substitui o parágrafo inteiro.
  const WINDOW_NOPROFILE = "O cálculo pode continuar no computador de cálculo, mas o PolyCalc não consegue conferir: não encontrei o perfil usado no envio. Recrie o perfil com o mesmo nome (Avançado → Ambiente) e clique em Atualizar andamento.";
  // R6 (L-6): o mesmo botão no rodapé (job acompanhado) e junto do aviso de envio sem confirmação. Na execução que
  // estava "Falhou", a resposta da máquina (pacote ausente, ainda não começou) vem no aviso e a janela é relida.
  const refreshButton = () => h("button", { class: "secondary", onclick: async (e) => {
    e.target.disabled = true;
    try {  // Venustas (#57 r1): o vigia já está consultando este envio; a resposta não traz andamento novo
      const out = await api.post(`/api/pipeline/${uid}/refresh`);
      toast(out?.busy ? "Já estou conferindo; o andamento aparece em instantes." : "Andamento atualizado.");
      showPipeline(uid);
    }
    catch (err) { toast(hidePaths(err.message), "error"); if (isUnconfirmed(p)) showPipeline(uid); }
    e.target.disabled = false;
  } }, "↻ Atualizar andamento");
  // R6 (L-3): erro gravado por versão anterior (exceção crua do ssh, com o comando) vira frase; o original fica recolhido.
  const errorCallout = (e) => /^TimeoutExpired\b/.test(e)
    ? h("div", { class: "callout fail" }, "O computador de cálculo não respondeu em 2 minutos ao início do cálculo.",
      h("details", {}, h("summary", { class: "small" }, "Detalhe técnico"), h("p", { class: "small mono" }, hidePaths(e))))
    : h("div", { class: "callout fail" }, hidePaths(e));
  function drawLive() {
    const stages = STAGE_COLUMNS.filter((s) => s === "ff" || p.enabled_stages.includes(s));
    // Envio ao computador de cálculo que falhou antes de virar job: nada está na fila, nada foi enviado.
    const notSent = isNotSent(p);
    const unsent = unsentLabel(p);
    // R7 (M3): no computador de cálculo, etapa que ainda não rodou é "Aguardando" (não "Na fila", que não existia).
    const cell = (st) => unsent && ["pending", "queued", "submitted"].includes(st) ? badge("pending", unsent)
      : sendStatusLabel(p) && ["pending", "queued", "submitted"].includes(st) ? badge("pending", "Aguardando")
        : badge(st, st === STAGE_WARNED ? stageLabel(st) : undefined);  // pedido 1350: mesmo selo e cor da importação
    mount(statusHost, packageReady() ? h("span", { class: "badge warning" }, "Pacote pronto: falta calcular") : badge(p.status, sendStatusLabel(p) || undefined));
    mount(liveHost,
      [...p.errors.map(errorCallout), ...p.warnings.map((w) => h("div", { class: "callout warn" }, hidePaths(w)))],
      warningReasons(p),
      notSent ? h("p", { class: "small" }, "Este cálculo não começou. Para tentar de novo, volte a ",
        h("a", { href: "#/", onclick: () => closeModal() }, "Novo cálculo"), " e clique em Calcular.") : null,
      isUnconfirmed(p) ? h("div", { class: "callout warn", role: "note" },
        h("p", { style: { margin: 0 } }, "O pacote foi para o computador de cálculo, mas não consegui confirmar se o cálculo ",
          "começou: ele pode estar rodando. Antes de enviar de novo, clique em Atualizar andamento. Se ele estiver rodando ",
          "ou já tiver terminado, volta a ser acompanhado aqui e os resultados vêm sem enviar de novo."),
        h("div", { class: "row", style: { marginTop: "8px" } }, refreshButton())) : null,
      isRemoteWaiting(p) ? (remoteStopped
        ? h("div", { class: "callout warn", role: "alert" }, `Parei de consultar o computador de cálculo: ${remoteStopped.replace(/\.?\s*$/, ".")} Para tentar de novo, clique em Atualizar andamento.`)
        : p.follow === "noprofile" ? h("p", { class: "small" }, WINDOW_NOPROFILE)
        : h("p", { class: "small" }, "O cálculo está no computador de cálculo. Esta janela confere o andamento a cada 30 s; para ver agora, clique em Atualizar andamento. ",
          WINDOW_FOLLOW[p.follow] || WINDOW_FOLLOW.off)) : null,  // R7 (G1): quem confere com a janela fechada
      packageReady() || unsent ? null : plainProgress(p, stages),  // "0 de 3 prontos" não convive com "não foi enviado"
      h("details", { class: "advanced", open: detailsOpen || null, ontoggle: (e) => { detailsOpen = e.target.open; } },
        h("summary", {}, "Detalhes técnicos (etapas)"),
        h("div", { class: "table-wrap", style: { marginTop: "10px" } }, h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, "Oligômero"), stages.map((s) => h("th", {}, s)))),
        h("tbody", {}, Object.entries(p.stage_status || {}).map(([mol, st]) => h("tr", {}, h("td", {}, mol),
          // Pacote pronto: as etapas não estão "na fila" de ninguém; faltam rodar fora do PolyCalc.
          stages.map((s) => h("td", {}, !st[s] ? "—" : packageReady() && st[s] === "pending"
            ? h("span", { class: "badge" }, "falta calcular") : cell(st[s]))))))))));
    if (drawnStatus !== p.status) {  // o diagnóstico tem campos próprios: só redesenha quando o estado muda
      drawnStatus = p.status;
      mount(diagHost, diagnosisSection(p, () => showPipeline(uid)));
    }
    const pkg = `${p.status}|${p.package_dir || ""}|${p.run_uids.length}`;
    if (drawnPackage !== pkg) {  // pacote apareceu, ficou pronto ou recebeu resultados: redesenha baixar e arquivos
      drawnPackage = pkg;
      drawPackage();
    }
    // Sem job, o botão fica junto do aviso (acima). R7 (L9): concluído, não há andamento a conferir.
    const canRefresh = p.mode === "remote" && !!p.remote_job_id && !["completed", "completed_with_warnings"].includes(p.status);
    if (drawnRefresh !== canRefresh) {
      drawnRefresh = canRefresh;
      mount(refreshHost, canRefresh ? refreshButton() : null);
    }
    const links = `${p.project_uid}|${p.run_uids.length}|${packageReady()}|${unsent}|${remoteBusy(p)}`;
    if (drawnLinks !== links) {  // o link só é recriado quando muda (o foco do teclado fica nele)
      drawnLinks = links;
      keepFocus(linksHost, () => mount(linksHost, packageReady() || unsent || remoteBusy(p) ? null : [
        hasResults(p) ? h("a", { class: "button secondary", href: resultsHref(p.project_uid), "data-focus": "results",
          "aria-label": resultsLabel(p), onclick: () => closeModal() }, "Ver resultados") : null,
        p.run_uids.length ? h("span", { class: "small muted" }, runCount(p.run_uids.length)) : null]));
    }
  }
  function zipImport() {
    const file = h("input", { type: "file", accept: ".zip,application/zip", "aria-label": "Arquivo .zip com os resultados" });
    const send = h("button", { type: "button", onclick: async () => {
      if (!file.files?.length) return toast("Escolha o arquivo .zip com os resultados.", "error");
      send.disabled = true;
      const form = new FormData();
      form.append("file", file.files[0]);
      try { importDone(await api.form(`/api/pipeline/${uid}/import-zip`, form)); } catch (err) { toast(err.message, "error"); }
      send.disabled = false;
    } }, "Trazer resultados");
    return h("div", { class: "row", style: { marginTop: "6px" } }, file, send);
  }
  async function drawPackage() {
    const download = p.package_dir && !remoteBusy(p) ? h("a", { class: "button secondary", href: `/api/pipeline/${uid}/download` }, "⬇ Baixar pacote (.zip)") : null;
    mount(packageHost, packageReady()
      ? h("div", { class: "callout", role: "note", style: { marginTop: "12px" } },
        h("strong", {}, "Pacote pronto: falta calcular."),
        h("ol", { class: "small", style: { margin: "6px 0 0", paddingLeft: "20px" } },
          h("li", {}, "Baixe o pacote. ", download),
          h("li", {}, "Num computador com os programas (xTB, sTDA…), descompacte e rode ", h("code", {}, "bash run.sh"), " dentro da pasta."),
          h("li", {}, "Traga de volta: compacte a pasta de novo em .zip e escolha o arquivo aqui.", zipImport())))
      : download ? h("div", { class: "row", style: { marginTop: "12px" } }, download,
        p.mode === "package" ? h("span", { class: "small muted" }, "Tem resultados novos? Escolha o .zip:") : null,
        p.mode === "package" ? zipImport() : null) : null);
    const tree = p.package_dir ? await api.get(`/api/pipeline/${uid}/tree`).catch(() => []) : [];
    mount(filesHost, tree.length ? h("details", { class: "files" }, h("summary", {}, `Arquivos do pacote (${tree.length})`),
      h("div", { class: "file-browser" },
        h("div", { class: "file-list" }, tree.map((f) => h("button", { class: "file", onclick: async () => {
          const text = await fetch(`/api/pipeline/${uid}/file?path=${encodeURIComponent(f)}`).then((r) => r.text());
          // R7 (privacidade): as saídas dos programas trazem a pasta pessoal da máquina. Só a exibição muda; o arquivo não.
          mount(viewerHost, h("div", { class: "small muted mono" }, f),
            h("p", { class: "small muted" }, "Na tela, caminhos, usuário e endereço aparecem ocultos; o arquivo baixado não muda."),
            h("pre", { class: "code" }, hidePaths(text)));
        } }, f))),
        viewerHost)) : null);
  }
  const modal = document.getElementById("modal");
  function schedule() {
    // Job no computador de cálculo: a janela aberta consulta a máquina a cada 30 s (o vigia automático pode estar
    // desligado); o resto, como antes, relê o banco a cada 3 s.
    const remote = isRemoteWaiting(p);
    if (remote && remoteStopped) return;
    if (!LIVE.includes(p.status) && !remote) return;
    pipelineTimer = setTimeout(async () => {
      pipelineTimer = null;
      if (modal.hidden || !liveHost.isConnected) return;  // janela fechada ou trocada por outra
      if (remote) {
        try {
          await api.post(`/api/pipeline/${uid}/refresh`);
          remoteFails = 0;
        } catch (err) {
          // "fora do ar" ou o próprio PolyCalc sem resposta (erro que não veio da API): tenta mais 2 vezes.
          const transient = err.status === undefined || /fora do ar/i.test(err.message);
          remoteFails += 1;
          if (!transient || remoteFails >= 3) remoteStopped = err.status === undefined ? "o PolyCalc não respondeu." : err.message;
        }
      }
      if (modal.hidden || !liveHost.isConnected) return;
      try { p = await api.get(`/api/pipeline/${uid}`); } catch { return; }
      if (modal.hidden || !liveHost.isConnected) return;
      drawLive();
      schedule();
    }, remote ? REMOTE_POLL_MS : 3000);
  }
  drawLive();
  openModal(
    h("div", { class: "row" }, h("h2", { style: { margin: 0 } }, `${p.name} · ${uid}`), h("span", { class: "spacer" }), statusHost),
    h("p", { class: "small muted" }, `${MODES.find((m) => m[0] === p.mode)?.[1]}${p.remote_job_id ? ` · nº ${p.remote_job_id} no computador de cálculo` : ""} · criado ${fmtDate(p.created_at)}`),
    liveHost,
    diagHost,
    packageHost,
    h("div", { class: "row", style: { marginTop: "12px" } },
      refreshHost,
      linksHost),
    p.mode === "package" ? h("details", { class: "advanced" }, h("summary", {}, "Importar de uma pasta deste computador"),
      h("p", { class: "small muted", style: { margin: "8px 0 0" } }, "Se a pasta do pacote já executado está neste computador, informe o caminho:"),
      h("div", { class: "row", style: { marginTop: "4px" } }, h("div", { style: { flex: 1 } }, importPath),
        h("button", { class: "secondary", onclick: async (e) => {
          e.target.disabled = true;
          try { importDone(await api.post(`/api/pipeline/${uid}/import`, { path: importPath.value || null })); }
          catch (err) { toast(err.message, "error"); }
          e.target.disabled = false;
        } }, "Importar da pasta"))) : null,
    filesHost);
  schedule();
}

// ---------------------------------------------------------------------------
// Perfis de cluster e ambiente
// ---------------------------------------------------------------------------

function unlockDialog(profile, onDone) {
  const input = h("input", { type: "password", autocomplete: "new-password", required: true, placeholder: profile.auth === "password" ? "senha do computador de cálculo" : "frase da chave (deixe vazio se não tiver)" });
  const form = h("form", { class: "stack", autocomplete: "off" },
    h("h2", {}, `Desbloquear ${profile.name}`),
    h("p", { class: "small muted" }, `A credencial fica só na memória desta sessão: não é gravada em lugar nenhum e é apagada ao sair do PolyCalc.`),
    input, h("div", { class: "row end" }, h("button", { type: "submit" }, "Desbloquear")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api.post(`/api/environment/profiles/${encodeURIComponent(profile.name)}/unlock`, { secret: input.value }); closeModal(); toast(`${profile.name} desbloqueado nesta sessão.`); onDone?.(); }
    catch (err) { toast(err.message, "error"); }
  });
  openModal(form);
}

function profileForm(existing, onSaved) {
  const v = existing || { port: 22, auth: "key", scheduler: "slurm", ntasks: 24, walltime: "24:00:00" };
  const f = (key, label, attrs = {}) => h("div", {}, h("label", {}, label), h("input", { name: key, value: v[key] ?? "", ...attrs }));
  const auth = h("select", { name: "auth" }, h("option", { value: "key", selected: v.auth === "key" }, "chave SSH (recomendado)"),
    h("option", { value: "password", selected: v.auth === "password" }, "senha"));
  const sched = h("select", { name: "scheduler" }, ["slurm", "pbs", "none"].map((s) => h("option", { value: s, selected: v.scheduler === s }, s === "none" ? "sem fila (nohup)" : s.toUpperCase())));
  const binNames = ["XTB", "GXTB", "XTB4STDA", "STDA", "DFTBPLUS", "ORCA"];
  // Memória do PBS (#PBS -l mem=): a tela fala em GB e envia "<n>gb". Valor gravado em outra unidade (pela API)
  // aparece como dica e é mantido se o campo ficar vazio, para salvar a tela não apagar a memória.
  const memGb = /^(\d+)gb$/.exec(v.mem || "")?.[1] ?? "";
  const memOther = v.mem && !memGb ? v.mem : "";
  const isDefault = h("input", { type: "checkbox", checked: !!v.default });
  const form = h("form", { class: "stack", autocomplete: "off" },
    h("h2", {}, existing ? `Perfil ${v.name}` : "Novo perfil de computador de cálculo"),
    h("label", { class: "check-row" }, isDefault, " Computador de cálculo padrão (o botão Calcular usa este perfil, mesmo que este computador tenha os programas)"),
    h("p", { class: "form-subhead", style: { borderTop: "0", paddingTop: "0", marginTop: "0" } }, "Acesso SSH"),
    h("div", { class: "field-row" }, f("name", "Nome do perfil", { required: true, readonly: !!existing }), f("host", "Host", { required: true, placeholder: "cluster.universidade.br" }),
      f("port", "Porta", { type: "number" }), f("username", "Usuário", { required: true })),
    h("div", { class: "field-row" }, h("div", {}, h("label", {}, "Autenticação"), auth), f("key_path", "Chave privada", { placeholder: "~/.ssh/id_ed25519" }),
      h("div", {}, h("label", {}, "Senha ou frase da chave ", h("span", { class: "hint" }, "(só nesta sessão, nunca gravada)")), h("input", { name: "password", type: "password", autocomplete: "new-password", placeholder: v.unlocked ? "•••••• (informada nesta sessão)" : "" }))),
    h("p", { class: "form-subhead" }, "Recursos da fila"),
    h("div", { class: "field-row" }, h("div", {}, h("label", {}, "Escalonador"), sched), f("partition", "Partição / fila"), f("account", "Conta (opcional)"),
      f("ntasks", "Núcleos (por trabalho)", { type: "number" }), f("walltime", "Tempo máximo"),
      h("div", {}, h("label", {}, "Memória total (GB)", helpTip(MEM_HELP, "memória total")), h("input", { name: "mem", type: "number", min: 1, step: 1, value: memGb,
        placeholder: memOther ? `atual: ${memOther}` : "ex.: 64" }))),
    h("p", { class: "form-subhead" }, "Ambiente remoto"),
    h("div", { class: "field-row" }, f("remote_dir", "Pasta remota de trabalho", { placeholder: "/scratch/usuario/polycalc", required: true }),
      f("modules", "Módulos a carregar", { placeholder: "orca/6.1.1, xtb/6.7.1" }),
      f("notify_email", "E-mail de aviso (Slurm ou PBS)", { type: "email", placeholder: "voce@instituicao.br" })),
    h("details", { class: "advanced" }, h("summary", {}, "Caminhos dos programas no computador de cálculo"),
      h("div", { class: "field-row", style: { marginTop: "8px" } }, binNames.map((b) => h("div", {}, h("label", {}, b),
        h("input", { name: `bin_${b}`, value: v.binaries?.[b] || "", placeholder: b === "ORCA" ? "/opt/orca/orca (absoluto)" : "" })))),
      h("div", { style: { marginTop: "8px" } }, h("label", {}, "Variáveis de ambiente (uma por linha, NOME=valor)"),
        h("textarea", { name: "env_exports", rows: 3, placeholder: "XTB4STDAHOME=$HOME/xtb4stda\nLD_LIBRARY_PATH=$HOME/local/lib:${LD_LIBRARY_PATH}" },
          v.env_exports || ""))),
    h("p", { class: "small muted" }, "Senhas e frases de chave ficam só na memória, nesta sessão: não vão para arquivo, banco nem chaveiro, e somem ao sair ou fechar o PolyCalc. Você as informa de novo na próxima sessão."),
    h("div", { class: "row end" }, h("button", { type: "submit" }, "Salvar perfil")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const binaries = {};
    for (const b of binNames) { if (data[`bin_${b}`]) binaries[b] = data[`bin_${b}`]; delete data[`bin_${b}`]; }
    data.binaries = binaries;
    data.mem = data.mem ? `${data.mem}gb` : memOther;
    data.default = isDefault.checked;
    if (!data.password) delete data.password;
    try {
      const saved = await api.post("/api/environment/profiles", data);
      toast(`Perfil ${saved.name} salvo.`);
      closeModal();
      onSaved?.(saved);
    } catch (err) { toast(err.message, "error"); }
  });
  openModal(form);
}

async function scheduleCard() {
  const cfg = await api.get("/api/watch/schedule");
  const f = (name, label, value, attrs = {}) => h("div", {}, h("label", {}, label), h("input", { name, type: "number", value, ...attrs }));
  const enabled = h("input", { type: "checkbox", name: "enabled", checked: cfg.enabled });
  const form = h("form", { class: "stack", autocomplete: "off" },
    h("label", { class: "check-row" }, enabled, " Consultar o computador de cálculo sozinho, de tempos em tempos (reserva)"),
    h("div", { class: "field-row" },
      f("first_fraction", "1ª consulta após (% do tempo pedido)", Math.round(cfg.first_fraction * 100), { min: 1, max: 100, step: 1 }),
      f("min_hours", "Intervalo inicial (h)", cfg.min_hours, { min: 0.5, step: 0.5 }),
      f("max_hours", "Intervalo máximo (h)", cfg.max_hours, { min: 0.5, step: 0.5 })),
    h("div", { class: "row end" }, h("button", { type: "submit" }, "Salvar")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(form));
    try {
      await api.put("/api/watch/schedule", { enabled: enabled.checked, first_fraction: Number(d.first_fraction) / 100,
        min_hours: Number(d.min_hours), max_hours: Number(d.max_hours) });
      toast("Consulta automática salva.");
    } catch (err) { toast(err.message, "error"); }
  });
  return h("div", { class: "card" }, h("h2", {}, "Quando o PolyCalc consulta o computador de cálculo"),
    h("p", { class: "small muted" }, "Sempre: uma vez ao abrir o app, quando chega o e-mail de término ou falha do cálculo e quando você clica em ",
      h("em", {}, "Atualizar andamento"), ". A consulta de reserva é para quem deixa o app ligado (o PC do laboratório): a primeira acontece depois da fração escolhida do tempo pedido à fila, e o intervalo dobra a cada consulta até o máximo. Os envios ao mesmo computador de cálculo são consultados juntos, numa conexão só."),
    form);
}

async function mailCard(veiled, st, painters = []) {
  // Venustas (#62 r3): com a caixa ligada, servidor e usuário vazios mantêm os atuais (a dica diz isso); o novo,
  // digitado e não salvo, sai do campo ao ocultar, como o caminho dos programas, e é o que vale ao salvar.
  const fields = {}, typed = {}, keep = st.configured ? ["host", "user"] : [];
  const f = (name, label, attrs = {}) => h("div", {}, h("label", {}, label), (fields[name] = h("input", { name, ...attrs })));
  const form = h("form", { class: "stack", autocomplete: "off" },
    h("div", { class: "field-row" }, f("host", "Servidor IMAP", st.configured ? {} : { required: true, placeholder: "imap.gmail.com" }),
      f("port", "Porta", { type: "number", value: st.port || 993 }), f("user", "Usuário", st.configured ? {} : { required: true }),
      f("password", "Senha do e-mail", { type: "password", required: true, autocomplete: "new-password" })),
    h("div", { class: "row end" },
      st.configured ? h("button", { type: "button", class: "ghost", onclick: async () => { await api.del("/api/watch/mail"); toast("Leitura do e-mail desligada."); location.reload(); } }, "desligar") : null,
      h("button", { type: "submit" }, st.configured ? "Atualizar" : "Ligar")));
  const hint = (k) => fields[k].setAttribute("placeholder", typed[k] ? "o digitado (oculto)" : "em branco = manter o atual");
  const paintMail = () => keep.forEach((k) => {
    if (!envShown && fields[k].value) { typed[k] = fields[k].value; fields[k].value = ""; }
    else if (envShown && typed[k] && !fields[k].value) { fields[k].value = typed[k]; delete typed[k]; }
    hint(k);
  });
  keep.forEach((k) => { fields[k].addEventListener("input", () => { delete typed[k]; hint(k); }); });
  painters.push(paintMail); paintMail();
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(form));
    try { await api.post("/api/watch/mail", { ...d, host: d.host || typed.host || st.host, user: d.user || typed.user || st.user, port: Number(d.port) || 993 }); toast("Leitura do e-mail ligada."); location.reload(); }
    catch (err) { toast(err.message, "error"); }
  });
  return h("div", { class: "card" }, h("h2", {}, "Aviso por e-mail do computador de cálculo"),
    h("p", { class: "small muted" }, "Se o Slurm ou o PBS manda e-mail quando o cálculo termina ou falha, ligue aqui: o PolyCalc consulta aquele job na hora, sem precisar de consultas periódicas. ",
      "Só o assunto das mensagens novas é lido, e só o número do job é usado. A senha fica na memória do app, não é gravada, e some quando o PolyCalc fecha. Em Gmail use uma senha de app."),
    st.configured ? h("p", { class: "small" }, veiled(() => (envShown ? `✓ Lendo ${st.user} em ${st.host}.` : "✓ Caixa de e-mail configurada (endereço oculto)."))) : null,
    // O formulário vem preenchido com servidor e usuário: com a caixa já ligada, só abre se a pessoa pedir.
    st.configured ? h("details", { class: "advanced" }, h("summary", {}, "Ver, alterar ou desligar"), form) : form);
}

// R7 (M5, privacidade): Ambiente mostrava endereço, usuário e pasta de cada perfil (e o e-mail lido) à vista, em
// capturas de tela e apresentações. Ocultos por padrão; "mostrar endereço e pastas" vale até sair da tela de novo.
let envShown = false;
// Venustas (#62 r3, #69 r1): oculto, qualquer caminho com pasta aparece só pelo nome do arquivo. Encurtado pela regra
// geral, uma pasta com espaço no nome (ou D:\, ~/) deixava parte do caminho à vista.
export const veilPath = (p) => (/[\\/]/.test(p || "") ? `…/${String(p).split(/[/\\]/).pop()}` : p);
// O texto que volta do teste traz nome da máquina, usuário ou pasta: inteiro só depois de "mostrar".
export function testMessage(p, r) {
  if (envShown) return r.ok ? `Conexão OK: ${r.message}` : `Falhou: ${r.message}`;
  if (r.ok) return `Conexão OK com ${p.name} (fila no perfil: ${{ slurm: "Slurm", pbs: "PBS", none: "sem fila" }[p.scheduler] || "Slurm"}).`;  // Custos (#62 r1)
  const msg = String(r.message || "");
  if (/mudou desde a última conexão|IDENTIFICATION HAS CHANGED/i.test(msg)) return `Falhou: a chave de ${p.name} mudou desde a última conexão. Pode ser um servidor falso: confirme com a administração da máquina antes de corrigir o known_hosts.`;
  if (/ainda não é conhecida|known_hosts|host key verification failed/i.test(msg)) return `Falhou: a chave de ${p.name} ainda não é conhecida neste computador. Confira a impressão digital com a administração da máquina antes de aceitar.`;
  if (/Informe a senha/.test(msg)) return `Falhou: desbloqueie ${p.name} e teste de novo.`;
  if (/paramiko/.test(msg)) return "Falhou: para usar senha, falta o pacote 'paramiko'.";
  if (/permission denied|authentication/i.test(msg)) return `Falhou: ${p.name} recusou o acesso. Confira a chave ou a senha.`;
  return `Falhou: não consegui conectar com ${p.name}. Confira a rede (e a VPN, se for necessária). Para ver o detalhe, use "mostrar endereço e pastas" e teste de novo.`;
}

export async function viewEnvironment(app) {
  envShown = false;  // cada visita começa oculta
  // O botão reescreve só os trechos ocultáveis: foco, campos digitados e o cartão de atualizações ficam como estão.
  const painters = [];
  const veiled = (draw) => { const el = h("span"); const paint = () => mount(el, draw()); painters.push(paint); paint(); return el; };
  const [tools, prof, mail] = await Promise.all([api.get("/api/environment/tools"), api.get("/api/environment/profiles"), api.get("/api/watch/mail")]);
  const inputs = {}, kept = {};
  const toolRows = Object.entries(tools).filter(([k]) => k !== "LUMERICAL").map(([k, t]) => {
    // Censor e Venustas (#62 r2): caminho que a tela encurtaria (pasta pessoal ou outro caminho absoluto) fica fora do
    // DOM até "mostrar" (só o nome do arquivo na dica), o salvo e também o digitado e não salvo; salvar com ele oculto
    // grava o caminho guardado aqui.
    let current = t.configured || "", veiledPath = "";  // veiledPath: o caminho que está fora do campo agora
    inputs[k] = h("input", { "aria-label": `Caminho do ${t.label}`, autocomplete: "off", oninput: (e) => { current = e.target.value || veiledPath; } });
    kept[k] = () => current;
    const paintInput = () => {
      const masked = !envShown && veilPath(current) !== current;
      veiledPath = masked ? current : "";
      inputs[k].value = masked ? "" : current;
      inputs[k].setAttribute("placeholder", masked ? `${veilPath(current)} (oculto)` : `${t.default_binary} (PATH)`);
    };
    painters.push(paintInput); paintInput();
    return h("tr", {}, h("td", {}, h("strong", {}, t.label)), h("td", {}, inputs[k]),
      h("td", {}, t.found ? h("span", { class: "badge completed", title: veilPath(t.resolved) }, "encontrado") : h("span", { class: "badge warn" }, "não encontrado")),
      h("td", { class: "mono small muted" }, veiled(() => (envShown ? t.resolved || "" : veilPath(t.resolved || "")))));
  });
  const saveBtn = h("button", { onclick: async () => {
    const values = Object.fromEntries(Object.keys(inputs).map((k) => [k, kept[k]()]));
    try { await api.put("/api/environment/tools", values); toast("Programas salvos."); viewEnvironment(app); }
    catch (err) { toast(err.message, "error"); }
  } }, "Salvar caminhos");
  const toggleLabel = () => (envShown ? "ocultar endereço e pastas" : "mostrar endereço e pastas");
  const toggle = h("button", { type: "button", class: "ghost small",
    onclick: () => { envShown = !envShown; painters.forEach((paint) => paint()); toggle.textContent = toggleLabel(); } }, toggleLabel());
  const hasPaths = Object.values(tools).some((t) => t.configured || t.resolved);
  mount(app,
    h("div", { class: "page-head" }, h("div", {}, h("p", { class: "eyebrow" }, "Infraestrutura e credenciais"), h("h1", {}, "Ambiente"),
      h("p", { class: "muted" }, "Perfis de acesso aos computadores de cálculo, programas para execução local e consulta automática."))),
    h("div", { class: "card" },
      h("div", { class: "row" }, h("h2", { style: { margin: 0 } }, "Perfis de acesso"), h("span", { class: "spacer" }),
        prof.profiles.length || hasPaths || mail.configured ? toggle : null,
        h("button", { onclick: () => profileForm(null, () => viewEnvironment(app)) }, "+ novo perfil")),
      h("p", { class: "small muted" }, `Credenciais só na memória desta sessão (nada é gravado) · senha ou chave com frase ${prof.paramiko ? "disponível" : "requer 'paramiko'"}.`),
      prof.profiles.length ? h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, ["Perfil", "Acesso", "Escalonador · fila", "Pasta remota", ""].map((c) => h("th", {}, c)))),
        h("tbody", {}, prof.profiles.map((p) => h("tr", {},
          h("td", {}, h("strong", {}, p.name)),
          h("td", { class: "mono small" }, h("span", {}, veiled(() => (envShown ? `${p.username}@${p.host}:${p.port} · ` : "")), `${p.auth === "key" ? "chave" : "senha"} `),
            badge(p.unlocked ? "completed" : "queued", p.unlocked ? "Desbloqueado" : "Bloqueado")),
          h("td", {}, `${p.scheduler === "none" ? "sem fila" : p.scheduler}${p.partition ? ` · ${p.partition}` : ""}${p.scheduler === "pbs" && /^\d+gb$/i.test(p.mem || "") ? ` · ${p.mem.slice(0, -2)} GB` : ""}`),
          h("td", { class: "mono small" }, veiled(() => (!p.remote_dir ? "—" : envShown ? p.remote_dir : "definida"))),
          h("td", {}, h("div", { class: "row" },
            h("button", { class: "ghost small", onclick: async (e) => { e.target.disabled = true; const r = await api.post(`/api/environment/profiles/${encodeURIComponent(p.name)}/test`); toast(testMessage(p, r), r.ok ? "info" : "error"); e.target.disabled = false; } }, "testar"),
            h("button", { class: "ghost small", onclick: () => unlockDialog(p, () => viewEnvironment(app)) }, p.unlocked ? "trocar senha" : "desbloquear"),
            p.unlocked ? h("button", { class: "ghost small", onclick: async () => { await api.del(`/api/environment/profiles/${encodeURIComponent(p.name)}/unlock`); viewEnvironment(app); } }, "bloquear") : null,
            h("button", { class: "ghost small", onclick: () => profileForm(p, () => viewEnvironment(app)) }, "editar"),
            h("button", { class: "ghost small", "aria-label": `Remover o perfil ${p.name}`, onclick: async () => {
              if (!window.confirm(`Remover o perfil «${p.name}»? A senha desta sessão também é esquecida.`)) return;
              await api.del(`/api/environment/profiles/${encodeURIComponent(p.name)}`); viewEnvironment(app); } }, "remover")))))))) : h("div", { class: "empty soft" }, glyph("repeat"), "Nenhum perfil cadastrado.")),
    h("div", { class: "card" }, h("h2", {}, "Programas neste computador"),
      h("p", { class: "small muted" }, "Deixe em branco para procurar no PATH. Campo com \"(oculto)\" mantém o caminho guardado; para apagar, use antes \"mostrar endereço e pastas\". Para o ORCA paralelo use o caminho absoluto. ",
        h("a", { href: "#/install" }, "Como instalar cada programa")),
      h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Programa", "Caminho", "Status", "Resolvido"].map((c) => h("th", {}, c)))), h("tbody", {}, toolRows))),
      h("div", { class: "row end", style: { marginTop: "10px" } }, saveBtn)),
    h("div", { class: "grid env-cards" }, await scheduleCard(), await mailCard(veiled, mail, painters)),
    await manualsCard(app));
}

// Biblioteca de manuais: baixados da fonte oficial para a pasta de dados (nunca vão no git) e indexados para busca.
export async function manualsCard(app, { onReload, pollers } = {}) {
  const reload = onReload || (() => viewEnvironment(app));
  const data = await api.get("/api/manuals");
  const busy = data.manuals.some((m) => m.progress?.state === "baixando");
  const mb = (b) => `${(b / 1e6).toFixed(1)} MB`;
  const rows = data.manuals.map((m) => h("tr", {},
    h("td", {}, h("strong", {}, m.name), h("div", { class: "small muted" }, m.license)),
    h("td", { class: "small" }, (m.stages || []).join(", ") || "—"),
    h("td", { class: "small" }, m.progress?.state === "baixando" ? "baixando…" : m.progress?.state === "falhou" ? `falhou: ${m.progress.error}`
      : m.downloaded ? `${m.files} arquivo(s) · ${mb(m.bytes)} · ${m.chunks} trechos` : "não baixado"),
    h("td", {}, m.id.startsWith("local-") ? null : h("button", { class: "ghost small", disabled: busy, onclick: async () => {
      await api.post("/api/manuals/download", { ids: [m.id] }); toast(`Baixando ${m.name}…`); reload(); } }, m.downloaded ? "atualizar" : "baixar"))));
  const results = h("div", { class: "stack" });
  const q = h("input", { type: "search", "aria-label": "Buscar trecho nos manuais",
    placeholder: "ex.: SCF not converged, nroots, OMP stack size, qsub mem" });
  const run = async () => {
    if (!q.value.trim()) return;
    try {
      const r = await api.get(`/api/manuals/search?q=${encodeURIComponent(q.value)}&limit=10`);
      mount(results, r.results.length ? manualRefs(r.results) : h("p", { class: "small muted" }, "Nada encontrado nos manuais baixados."));
      results.querySelector("details")?.setAttribute("open", "");
    } catch (err) {
      mount(results, h("div", { class: "callout fail" }, err.message));
    }
  };
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
  if (busy) {
    // Só recarrega se o usuário continua na mesma tela (evita desenhar Ambiente dentro de Manuais).
    const origin = location.hash;
    const id = setTimeout(() => {
      pollers?.delete(id);
      if (location.hash === origin) reload();
    }, 5000);
    pollers?.add(id);
  }
  return h("div", { class: "card" },
    h("div", { class: "row" }, h("h2", { style: { margin: 0 } }, "Manuais dos programas"), h("span", { class: "spacer" }),
      h("button", { disabled: busy, onclick: async () => { await api.post("/api/manuals/download", {}); toast("Baixando todos os manuais…"); reload(); } }, "baixar todos")),
    h("p", { class: "small muted" }, "Baixados da fonte oficial para a pasta de dados deste computador (não vão no repositório). " +
      "O diagnóstico de falhas e a consulta à IA usam estes trechos. Manual que você já tem: polycalc manuais importar arquivo --programa nome."),
    h("div", { class: "row" }, q, h("button", { class: "secondary", onclick: run }, "buscar")), results,
    h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Manual", "Etapas", "Situação", ""].map((c) => h("th", {}, c)))), h("tbody", {}, rows))));
}

// ---------------------------------------------------------------------------
// Instalação: o que cada programa faz, se foi encontrado aqui e como instalar (Linux primeiro)
// ---------------------------------------------------------------------------

const SYSTEM_LABEL = { linux: "Linux", macos: "macOS", windows: "Windows" };
const TOOL_STATE = { found: ["completed", "Encontrado"], missing: ["failed", "Não encontrado"], unavailable: ["skipped", "Não existe para este sistema"] };

function steps(list) {
  if (!list || !list.length) return h("p", { class: "small muted" }, "Este programa não existe para este sistema. Rode a etapa no Linux ou no computador de cálculo.");
  return h("ol", { class: "install-steps" }, list.map((st) => h("li", {}, st.text,
    st.command ? h("div", { class: "cmd" }, h("code", {}, st.command),
      h("button", { type: "button", class: "ghost small", "aria-label": `Copiar comando: ${st.command}`,
        onclick: async () => { try { await navigator.clipboard.writeText(st.command); toast("Comando copiado."); } catch { toast("Não foi possível copiar; selecione o texto.", "error"); } } }, "copiar")) : null)));
}

export async function viewInstall(app) {
  const guide = await api.get("/api/environment/install-guide");
  let system = guide.os;
  const titles = Object.fromEntries((await api.get("/api/pipeline/schema")).stages.map((s) => [s.id, s.title]));
  const host = h("div");
  const needed = guide.programs.filter((p) => !p.optional);
  const found = needed.filter((p) => p.state === "found").length;

  function draw() {
    mount(host,
      h("div", { class: "seg", role: "group", "aria-label": "Sistema operacional" }, guide.systems.map((s) => h("button", { type: "button",
        class: s === system ? "on" : "", "aria-pressed": String(s === system), onclick: () => { system = s; draw(); } },
      SYSTEM_LABEL[s], s === guide.os ? " (este computador)" : ""))),
      h("div", { class: "card" }, h("h2", {}, "1. PolyCalc"),
        h("p", { class: "small muted" }, "O próprio aplicativo: ambiente conda com RDKit e Mordred. Se você está lendo esta tela, já está instalado aqui."),
        steps(guide.base[system])),
      h("div", { class: "card" }, h("h2", {}, "2. Programas de cálculo"),
        h("p", { class: "small muted" }, "Instale só o que for usar: cada etapa pede o seu programa. Etapas enviadas ao computador de cálculo usam os programas de lá."),
        guide.programs.map((p) => {
          const [status, label] = TOOL_STATE[p.state];
          return h("section", { class: "install-item" },
            h("div", { class: "row" }, h("h3", {}, p.label), p.optional ? h("span", { class: "small muted" }, "opcional") : null,
              h("span", { class: "spacer" }), system === guide.os ? badge(status, label) : null),
            h("p", {}, p.used_for, " ", h("span", { class: "muted" }, `Etapas: ${p.stages.map((s) => titles[s] || s).join(", ")}. ${p.license}`)),
            system === guide.os && p.path ? h("p", { class: "mono small muted" }, p.path) : null,
            p.state === "found" && system === guide.os ? null : steps(p.steps[system]),
            h("p", { class: "small muted" }, "Para conferir no terminal: ", h("code", {}, p.check)));
        })),
      h("div", { class: "card" }, h("h2", {}, "3. Acesso aos computadores de cálculo"), h("p", {}, guide.cluster),
        h("p", {}, h("a", { href: "#/env" }, "Abrir Ambiente"), " para informar caminhos de programas e perfis de acesso.")));
  }
  draw();
  mount(app,
    h("div", { class: "install-hero" }, blueprintSchematicBg(),
      h("div", { class: "page-head", style: { marginBottom: 0 } }, h("div", {}, h("p", { class: "eyebrow" }, "Guia do ambiente local"), h("h1", {}, "Instalação"),
        h("p", { class: "muted", style: { marginBottom: 0 } }, `Neste computador (${SYSTEM_LABEL[guide.os] || guide.os}): ${found} de ${needed.length} programas necessários encontrados. `,
          "Depois de instalar, recarregue esta página.")))),
    host);
}
