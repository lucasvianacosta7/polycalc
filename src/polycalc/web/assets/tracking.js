// Aba "Acompanhamento" do projeto (E18): planos de trabalho do pesquisador, com o status de cada cálculo lido do
// banco (execuções importadas e pipelines em andamento), barra de progresso, falhas com detalhes e tarefas à mão.
import { api } from "./api.js";
import { closeModal, h, helpTip, hidePaths, mount, openModal, parseDate, parseNList, toast } from "./ui.js";
import { liveSendsBlock, showPipeline } from "./pipeline.js";

const STATUS = {
  done: ["Concluído", "✓"], warning: ["Concluído com ressalva", "!"], running: ["Rodando", "⟳"],
  queued: ["Aguardando", "…"], failed: ["Falhou", "✗"], not_started: ["Não iniciado", "·"],
};
const ORDER = ["done", "warning", "running", "queued", "failed", "not_started"];
const STAGES = [["rdkit", "RDKit"], ["mordred", "Mordred"], ["ff", "Campo de força"], ["xtb", "xTB"], ["stda", "sTDA"],
  ["dftb", "DFTB+"], ["dft", "DFT"], ["tddft", "TD-DFT"], ["md", "Dinâmica"]];
const VARIANT = { full: "cadeia completa", truncated: "capeada" };

function nLabel(ns) {
  const runs = [];
  for (const n of ns) {
    const last = runs[runs.length - 1];
    if (last && n === last[1] + 1) last[1] = n; else runs.push([n, n]);
  }
  return runs.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
}

export function progressBar(summary, { big = false } = {}) {
  const total = summary.total || 1;
  return h("div", { class: `plan-bar${big ? " big" : ""}`, role: "img",
    "aria-label": ORDER.map((k) => `${STATUS[k][0]}: ${summary[k]}`).join(", ") },
  ORDER.filter((k) => summary[k]).map((k) => h("span", { class: `seg ${k}`, style: { width: `${(100 * summary[k]) / total}%` }, title: `${STATUS[k][0]}: ${summary[k]}` })));
}

function legendRow(summary) {
  return h("div", { class: "plan-legend small" }, ORDER.map((k) => h("span", {},
    h("i", { class: `stage-chip ${k}`, "aria-hidden": "true" }, STATUS[k][1]), ` ${STATUS[k][0]} `, h("strong", {}, summary[k]))));
}

function cellDetail(c, row, item, ctx) {
  openModal(
    h("h2", {}, `${row.polymer} · ${ctx.labels[row.stage] || row.stage} · N = ${c.n}`),
    h("p", {}, h("span", { class: `stage-chip ${c.status}` }, STATUS[c.status][1]), " ", STATUS[c.status][0],
      c.stage_status ? h("span", { class: "muted small" }, ` (etapa no pipeline: ${c.stage_status})`) : null,
      c.at ? h("span", { class: "muted small" }, ` · ${parseDate(c.at).toLocaleString("pt-BR")}`) : null),
    (c.errors || []).length ? h("div", {}, h("h3", {}, "Erros"), c.errors.map((e) => h("div", { class: "callout fail" }, hidePaths(e)))) : null,
    (c.warnings || []).length ? h("div", {}, h("h3", {}, "Ressalvas"), c.warnings.map((w) => h("div", { class: "callout warn" }, hidePaths(w)))) : null,
    c.status === "not_started" ? h("p", { class: "muted" }, c.oligomer_uid
      ? "Ainda não há execução nem pipeline para este cálculo."
      : `O oligômero N = ${c.n} de ${row.polymer} (${VARIANT[item.variant]}) ainda não foi gerado.`) : null,
    h("div", { class: "row" },
      c.run_uid ? h("button", { class: "secondary", onclick: () => { closeModal(); ctx.showRun(c.run_uid); } }, "Ver execução") : null,
      c.pipeline_uid ? h("button", { class: "secondary", onclick: () => { closeModal(); showPipeline(c.pipeline_uid); } },
        c.status === "failed" ? "Ver pipeline e diagnóstico" : "Ver pipeline") : null));
}

function calcItem(item, filter, ctx) {
  const ns = item.n_units;
  const rows = item.rows.filter((r) => filter === "all" || r.cells.some((c) => (filter === "failed" ? c.status === "failed" : !["done", "warning"].includes(c.status))));
  const title = `${item.polymer === "*" ? "Todos os polímeros" : item.polymer} · ${VARIANT[item.variant]} · N ${nLabel(ns)}`;
  const chip = (c, row) => h("button", {
    class: `stage-chip ${c.status}`, title: STATUS[c.status][0], "aria-label": `${row.polymer}, ${row.stage}, N ${c.n}: ${STATUS[c.status][0]}`,
    onclick: () => cellDetail(c, row, item, ctx),
  }, STATUS[c.status][1]);
  // O nome do polímero aparece só na primeira etapa dele: a grade de polímeros × etapas fica legível.
  const line = (row, i) => {
    const first = i === 0 || rows[i - 1].polymer !== row.polymer;
    return h("tr", { class: first ? "group-start" : "" }, h("td", {}, first ? h("strong", {}, row.polymer) : ""),
      h("td", {}, ctx.labels[row.stage] || row.stage), row.cells.map((c) => h("td", { class: "num" }, chip(c, row))));
  };
  const grid = h("div", { class: "table-wrap" }, h("table", { class: "plan-grid" },
    h("thead", {}, h("tr", {}, h("th", {}, "Polímero"), h("th", {}, "Etapa"), ns.map((n) => h("th", { class: "num" }, `N = ${n}`)))),
    h("tbody", {}, rows.map(line))));
  return h("div", { class: "card plan-item" },
    h("h3", {}, title),
    item.message ? h("div", { class: "callout warn small" }, hidePaths(item.message)) : null,
    rows.length ? grid : h("p", { class: "muted small" }, filter === "failed" ? "Nenhuma falha neste item." : "Nada pendente neste item."));
}

function taskItem(item, index, ctx, reload) {
  const box = h("input", { type: "checkbox", checked: item.done, id: `task-${index}` });
  box.addEventListener("change", async () => {
    try { await api.post(`/api/projects/${ctx.project.uid}/plans/${ctx.plan}/items/${index}/done`, { done: box.checked }); reload(); }
    catch (err) { toast(err.message, "error"); box.checked = !box.checked; }
  });
  return h("div", { class: "card plan-item task" }, h("label", { for: `task-${index}`, class: "row" }, box,
    h("span", { class: item.done ? "done-text" : "" }, item.text)));
}

async function editor(project, plan, onSaved) {
  const monomers = await api.get(`/api/projects/${project.uid}/monomers`).catch(() => []);
  const names = [...new Set(monomers.map((m) => m.name))].sort();
  const items = (plan?.items || []).map((i) => ({ ...i }));
  const name = h("input", { value: plan?.name || "", placeholder: "ex.: Capítulo 3 — séries D–A", required: true });
  const list = h("div", { class: "stack" });
  const draw = () => mount(list, items.length ? items.map((it, i) => h("div", { class: "row plan-edit-row" },
    h("span", { style: { flex: 1 } }, it.kind === "task" ? `☐ ${it.text}`
      : `${it.polymer === "*" ? "Todos" : it.polymer} · ${VARIANT[it.variant]} · N ${nLabel(it.n_units)} · ${it.stages.join(", ")}`),
    h("button", { type: "button", class: "link", onclick: () => { items.splice(i, 1); draw(); } }, "remover")))
    : h("p", { class: "muted small" }, "Nenhum item ainda. Adicione cálculos ou tarefas abaixo."));
  const polymer = h("select", {}, h("option", { value: "*" }, "Todos os polímeros do projeto"), names.map((n) => h("option", { value: n }, n)));
  const variant = h("select", {}, h("option", { value: "truncated" }, "capeada (truncated)"), h("option", { value: "full" }, "cadeia completa (full)"));
  const nText = h("input", { value: "1-4", placeholder: "1-4, 6, 8" });
  const checks = STAGES.map(([id, label]) => h("label", { class: "row small" },
    h("input", { type: "checkbox", value: id, checked: ["xtb", "stda", "dft", "tddft"].includes(id) }), label));
  const task = h("input", { placeholder: "ex.: medir UV-vis do Polimero1 em clorofórmio" });
  draw();
  const form = h("form", { class: "stack" },
    h("h2", {}, plan ? "Editar plano" : "Novo plano de trabalho"),
    h("label", { class: "stack" }, h("span", { class: "small" }, "Nome do plano"), name),
    h("h3", {}, "Itens"), list,
    h("details", { class: "advanced", open: true }, h("summary", {}, "Adicionar cálculo"),
      h("div", { class: "grid three", style: { marginTop: "8px" } },
        h("label", { class: "stack" }, h("span", { class: "small" }, "Polímero"), polymer),
        h("label", { class: "stack" }, h("span", { class: "small" }, "Variante"), variant),
        h("label", { class: "stack" }, h("span", { class: "small" }, "Valores de N"), nText)),
      h("div", { class: "row wrap", style: { marginTop: "8px" } }, checks),
      h("button", { type: "button", class: "secondary", style: { marginTop: "8px" }, onclick: () => {
        const ns = parseNList(nText.value);
        const stages = checks.map((c) => c.querySelector("input")).filter((c) => c.checked).map((c) => c.value);
        if (!ns.length || !stages.length) { toast("Informe os valores de N e ao menos uma etapa.", "error"); return; }
        items.push({ kind: "calc", polymer: polymer.value, variant: variant.value, n_units: ns, stages });
        draw();
      } }, "+ Adicionar cálculo")),
    h("details", { class: "advanced" }, h("summary", {}, "Adicionar tarefa manual"),
      h("div", { class: "row", style: { marginTop: "8px" } }, h("div", { style: { flex: 1 } }, task),
        h("button", { type: "button", class: "secondary", onclick: () => {
          if (!task.value.trim()) return;
          items.push({ kind: "task", text: task.value.trim(), done: false }); task.value = ""; draw();
        } }, "+ Adicionar tarefa"))),
    h("div", { class: "row end" }, h("button", { type: "button", class: "secondary", onclick: closeModal }, "Cancelar"),
      h("button", { type: "submit" }, "Salvar plano")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const body = { name: name.value, items };
      const saved = plan ? await api.put(`/api/projects/${project.uid}/plans/${plan.uid}`, body)
        : await api.post(`/api/projects/${project.uid}/plans`, body);
      closeModal(); toast("Plano salvo."); onSaved(saved.uid);
    } catch (err) { toast(err.message, "error"); }
  });
  openModal(form);
}

export async function tabTracking(project, body, ctx) {
  let selected = null;
  let filter = "all";
  const host = h("div", { class: "stack" });
  const detailHost = h("div", { class: "stack" });
  mount(body, host);

  async function showDetail() {
    if (!selected) { mount(detailHost); return; }
    const st = await api.get(`/api/projects/${project.uid}/plans/${selected}/status`);
    const local = { ...ctx, project, plan: selected, labels: st.stage_labels };
    const s = st.summary;
    const filters = [["all", "Tudo"], ["pending", "Pendentes"], ["failed", `Só falhas (${s.failed})`]];
    mount(detailHost,
      h("div", { class: "card" },
        h("div", { class: "row" }, h("h2", { style: { margin: 0 } }, st.plan.name), h("span", { class: "spacer" }),
          h("button", { class: "secondary", onclick: () => editor(project, st.plan, (uid) => { selected = uid; load(); }) }, "Editar"),
          h("button", { class: "secondary", onclick: () => load() }, "↻ Atualizar"),
          h("button", { class: "link danger", onclick: async () => {
            if (!window.confirm(`Excluir o plano "${st.plan.name}"? Os cálculos não são apagados.`)) return;
            await api.del(`/api/projects/${project.uid}/plans/${selected}`); selected = null; load();
          } }, "Excluir")),
        h("p", { class: "big-number" }, `${Math.round(100 * s.progress)}%`, h("span", { class: "muted small" }, ` concluído · ${s.done + s.warning} de ${s.total}`)),
        progressBar(s, { big: true }), h("div", { class: "row" }, legendRow(s), helpTip("O status vem sozinho do banco: um pipeline em andamento mais novo que o último resultado aparece como rodando ou aguardando; senão vale a última execução importada (concluída, concluída com ressalva ou falhou); um envio ao computador de cálculo que falhou também conta como falha. Tarefas manuais você marca.", "como o status é decidido")),
        h("div", { class: "row", style: { marginTop: "10px" } }, filters.map(([id, label]) => h("button", {
          class: id === filter ? "" : "secondary", "aria-pressed": String(id === filter), onclick: () => { filter = id; showDetail(); },
        }, label)))),
      st.items.map((item, i) => (item.kind === "task" ? (filter === "all" || !item.done ? taskItem(item, i, local, load) : null)
        : calcItem(item, filter, local))));
  }

  async function load() {
    const [plans, pipes] = await Promise.all([api.get(`/api/projects/${project.uid}/plans`), api.get("/api/pipeline?limit=50").catch(() => [])]);
    if (!plans.find((p) => p.uid === selected)) selected = plans[0]?.uid || null;
    mount(host,
      // R7 (M2): sem plano, o cálculo em andamento aparecia como "nada"; o cartão se relê sozinho (Venustas, #59 r1)
      liveSendsBlock(project.uid, pipes, { pollers: ctx.pollers }),
      h("div", { class: "row" }, h("p", { class: "muted", style: { margin: 0, flex: 1 } },
        "Monte o plano do que você quer calcular; o PolyCalc marca sozinho o que terminou, o que está rodando e o que falhou."),
      h("button", { onclick: () => editor(project, null, (uid) => { selected = uid; load(); }) }, "+ Novo plano")),
      plans.length ? h("div", { class: "plan-list" }, plans.map((p) => h("button", {
        class: `card flat plan-card${p.uid === selected ? " active" : ""}`, onclick: () => { selected = p.uid; load(); },
      }, h("strong", {}, p.name), progressBar(p.summary),
      h("span", { class: "small muted" }, `${Math.round(100 * p.summary.progress)}% · ${p.summary.failed} falha(s) · ${p.summary.running + p.summary.queued} em andamento`))))
        : h("div", { class: "empty" }, "Nenhum plano ainda. Crie um com os polímeros, os valores de N e as etapas que você quer."),
      detailHost);
    await showDetail();
  }

  await load();
  ctx.poll(() => { if (document.visibilityState === "visible" && selected) showDetail().catch(() => {}); }, 30000);
}
