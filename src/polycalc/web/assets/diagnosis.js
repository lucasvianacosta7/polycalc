// Diagnóstico de uma execução com falha e reenvio com correção (E17). Mostra o que deu errado, a prova (linhas da
// saída), o que a correção automática muda e o que fica para o pesquisador. A IA só é consultada no clique.
import { api } from "./api.js";
import { h, hidePaths, mount, toast } from "./ui.js";

const FAILED = ["failed", "completed_with_warnings"];

function where(d) {
  return [d.mol_dir, d.stage, d.file].filter(Boolean).join(" · ") || "job no escalonador";
}

function change(c) {
  return h("li", {}, h("span", { class: "mono" }, `${c.stage || "fila"} · ${c.param}`), `: ${c.before ?? "—"} → `,
    h("strong", {}, String(c.after)));
}

function item(d) {
  return h("div", { class: `callout ${d.auto ? "warn" : "fail"}` },
    h("div", { class: "row" }, h("strong", {}, d.title), h("span", { class: "spacer" }),
      h("span", { class: "small" }, d.auto ? "correção automática" : "decisão sua")),
    h("div", { class: "small muted" }, where(d)),
    h("p", { class: "small" }, d.explanation),
    h("pre", { class: "code" }, hidePaths(d.evidence)),
    h("p", { class: "small" }, h("strong", {}, "O que fazer: "), d.fix),
    manualRefs(d.manual));
}

// Trechos dos manuais oficiais (biblioteca local) que tratam do erro; o link abre a página do manual.
export function manualRefs(refs) {
  if (!refs || !refs.length) return null;
  return h("details", { class: "manual-refs" }, h("summary", { class: "small" }, `No manual (${refs.length} trecho${refs.length > 1 ? "s" : ""})`),
    refs.map((m) => h("div", { class: "small", style: { marginTop: "6px" } },
      h("div", {}, h("strong", {}, m.title), ` · ${m.location || m.section || ""} `,
        m.local ? h("a", { href: m.local, target: "_blank", rel: "noopener" }, "abrir aqui") : null,
        m.link ? [" · ", h("a", { href: m.link, target: "_blank", rel: "noopener noreferrer" }, "fonte")] : null),
      h("div", { class: "muted" }, ...highlight(m.snippet)))));
}

function highlight(snippet) {
  return String(snippet || "").split(/(\[\[.*?\]\])/).map((part) =>
    part.startsWith("[[") ? h("mark", {}, part.slice(2, -2)) : part);
}

export function diagnosisSection(p, reopen, { empty = null } = {}) {
  if (!FAILED.includes(p.status)) return null;
  const host = h("div", { class: "stack", style: { marginTop: "12px" } }, h("p", { class: "small muted" }, "Lendo as saídas…"));
  api.get(`/api/pipeline/${p.uid}/diagnosis`).then((d) => {
    if (!d.diagnoses.length) { mount(host, empty); return; }
    const plan = d.plan;
    const aiHost = h("div");
    const retry = plan.fixed.length ? h("button", { onclick: async (e) => {
      e.target.disabled = true;
      try { await api.post(`/api/pipeline/${p.uid}/retry`); toast("Reenviado: só as etapas que falharam rodam de novo."); reopen(); }
      catch (err) { toast(err.message, "error"); e.target.disabled = false; }
    } }, plan.manual.length ? "Corrigir o que dá e reenviar"
      // Computador ocupado (código 75) ou etapa sem resultado, e nada mais: não há o que corrigir, só tentar de novo.
      : plan.fixed.every((x) => ["busy", "no_result"].includes(x.rule)) ? "Tentar de novo" : "Corrigir e reenviar") : null;
    const ask = h("button", { class: "secondary", onclick: async (e) => {
      e.target.disabled = true;
      mount(aiHost, h("p", { class: "small muted" }, "Consultando a IA…"));
      try {
        const r = await api.post(`/api/pipeline/${p.uid}/ask-ai`);
        mount(aiHost, h("div", { class: "callout" }, h("div", { class: "small muted" }, `Sugestão da IA (${r.model}) — nada foi aplicado`),
          h("p", { style: { whiteSpace: "pre-wrap" } }, r.text)));
      } catch (err) { mount(aiHost, h("div", { class: "callout fail" }, err.message)); }
      e.target.disabled = false;
    } }, "Pedir uma segunda opinião à IA");
    mount(host,
      h("h3", {}, "Diagnóstico"),
      d.diagnoses.map(item),
      plan.changes.length ? h("div", {}, h("p", { class: "small" }, "A correção muda:"), h("ul", { class: "small" }, plan.changes.map(change))) : null,
      h("p", { class: "small muted" },
        d.auto_fix ? `Reenvio automático: ${d.auto_left} restante(s) neste pipeline. Só entra sozinho o que não muda o resultado (convergência, memória, ciclos, tempo de fila).`
          : "Reenvio automático desligado neste pipeline."),
      h("div", { class: "row" }, retry, ask),
      h("p", { class: "small muted" }, "A IA recebe as últimas linhas das saídas e os parâmetros das etapas com falha — não o perfil do cluster. A credencial vem do ambiente (ANTHROPIC_API_KEY) e não é gravada."),
      aiHost,
      d.corrections.length ? h("details", { class: "advanced" }, h("summary", {}, `${d.corrections.length} reenvio(s) anterior(es)`),
        h("ul", { class: "small" }, d.corrections.map((c) => h("li", {}, `${c.at} · ${c.auto ? "automático" : "manual"} · ${c.rules.join(", ")} · ${c.rerun.length} etapa(s)${c.attempt ? ` · anterior em tentativas/${c.attempt}` : ""}`)))) : null);
  }).catch((err) => mount(host, h("div", { class: "callout fail" }, `Diagnóstico indisponível: ${err.message}`)));
  return host;
}
