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

// Geometria reprovada no portão de frequências: o pesquisador pode liberá-la, só com motivo escrito. O motivo fica no
// cálculo, no manifesto e na exportação; a etapa liberada reaproveita o que já foi calculado.
const REASON_MIN = 10;
const RELEASE_LABEL = "Liberar e seguir";

// No modo pacote nada roda aqui; nos outros, só a etapa liberada reaproveita o cálculo (as puladas rodam pela 1ª vez).
export function releasedText(mode, skipped) {
  if (mode === "package") {
    return "Geometria liberada. Falta calcular: baixe o pacote novo e rode `bash run.sh`; o que já foi calculado é aproveitado.";
  }
  return "Geometria liberada. A etapa liberada aproveita o cálculo já feito"
    + (skipped === 1 ? "; a etapa que tinha sido pulada vai rodar agora."
      : skipped > 1 ? `; as ${skipped} etapas que tinham sido puladas vão rodar agora.` : ".");
}

function releaseForm(d, p, reopen) {
  if (!d.releasable) return null;
  const swap = d.rule === "swap_reject";  // troca recusada: liberar é seguir com a geometria ANTERIOR, não a nova
  const id = `release-${d.mol_dir}-${d.stage}`.replace(/[^A-Za-z0-9_-]/g, "_");
  const reason = h("textarea", { id, rows: 3, maxlength: 500, "aria-describedby": `${id}-hint`,
    placeholder: swap ? "Por que o cálculo segue com a geometria anterior"
      : "Por que esta geometria segue mesmo com o modo imaginário" });
  const hint = h("p", { id: `${id}-hint`, class: "small muted", "aria-live": "polite" });
  const sayHint = () => {
    const left = REASON_MIN - reason.value.trim().length;
    hint.textContent = left > 0
      ? `Escreva o motivo para liberar: ${left > 1 ? `faltam ${left} caracteres` : "falta 1 caractere"}.` : "";
  };
  const go = h("button", { type: "button", class: "secondary", disabled: true, onclick: async (e) => {
    e.target.disabled = true;
    e.target.textContent = "Liberando…";
    try {
      const r = await api.post(`/api/pipeline/${p.uid}/release-geometry`, { mol_dir: d.mol_dir, stage: d.stage, reason: reason.value });
      toast(releasedText(p.mode, Math.max(0, ((r && r.record && r.record.rerun) || []).length - 1)));
      reopen();
    } catch (err) { toast(err.message, "error"); e.target.textContent = RELEASE_LABEL; e.target.disabled = false; }
  } }, RELEASE_LABEL);
  reason.addEventListener("input", () => { go.disabled = reason.value.trim().length < REASON_MIN; sayHint(); });
  sayHint();
  return h("details", { class: "advanced" },
    h("summary", { class: "small" }, swap ? "Seguir com a geometria anterior mesmo assim" : "Liberar esta geometria mesmo assim"),
    h("p", { class: "small" }, swap
      ? "Use só quando o protocolo aceita seguir com a geometria anterior à troca. A geometria nova continua na pasta "
        + "troca_recusada e não é usada. Os resultados saem marcados como provisórios. Vale só para este oligômero e esta "
        + "etapa. O motivo fica gravado no cálculo, no manifesto e na exportação. Não há como desfazer pela tela: a "
        + "liberação fica no histórico do cálculo."
      : "Use só quando o protocolo mantém esta geometria de propósito (por exemplo, depois de uma "
      + "tentativa de reotimização). Vale só para este oligômero, esta etapa e estes modos. O motivo fica gravado no "
      + "cálculo, no manifesto e na exportação. Não há como desfazer pela tela: a liberação fica no histórico do cálculo."),
    h("label", { for: id }, `Motivo da liberação (obrigatório, de ${REASON_MIN} a 500 caracteres)`),
    reason, hint, h("div", { class: "row" }, go));
}

// Falha num passo intermediário (o resultado principal existe, um passo seguinte falhou): diz quais etapas foram puladas
// por dependerem desta. Elas rodam quando esta for refeita.
export const STAGE_NAME = { xtb: "xTB", stda: "sTDA", dftb: "DFTB+", dft: "DFT", tddft: "TD-DFT", md: "dinâmica", scan: "varredura" };
export function skippedText(d) {
  if (d.rule !== "step_failed") return null;
  const names = ((d.data && d.data.skipped) || []).map((sid) => STAGE_NAME[sid] || sid);
  if (!names.length) return "Nenhuma etapa dependia desta: nada foi pulado.";
  const list = names.length > 1 ? `${names.slice(0, -1).join(", ")} e ${names.at(-1)}` : names[0];
  return names.length > 1 ? `Etapas puladas por dependerem desta: ${list}.` : `Etapa pulada por depender desta: ${list}.`;
}

function item(d, p, reopen) {
  const skipped = skippedText(d);
  return h("div", { class: `callout ${d.auto ? "warn" : "fail"}` },
    h("div", { class: "row" }, h("strong", {}, d.title), h("span", { class: "spacer" }),
      h("span", { class: "small" }, d.auto ? "correção automática" : "decisão sua")),
    h("div", { class: "small muted" }, where(d)),
    h("p", { class: "small" }, d.explanation),
    h("pre", { class: "code" }, hidePaths(d.evidence)),
    skipped ? h("p", { class: "small", "data-skipped": "" }, skipped) : null,
    h("p", { class: "small" }, h("strong", {}, "O que fazer: "), d.fix),
    releaseForm(d, p, reopen),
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

// Modo pacote: de qual pasta o diagnóstico leu as saídas (o servidor manda a origem, nunca o caminho).
export const SOURCE_TEXT = {
  zip: "Saídas lidas do .zip que você trouxe de volta.",
  folder: "Saídas lidas da pasta que você indicou ao trazer os resultados. Os botões do Diagnóstico (tentar de novo, corrigir ou liberar) gravam nessa pasta.",
  gone: "A pasta que voltou do cálculo não pode ser usada: sumiu deste computador, tem um atalho quebrado ou que leva para fora dela, uma subpasta sem permissão de leitura ou arquivos demais. Por isso vale a pasta original do pacote. Corrija a pasta ou traga o pacote de volta outra vez (.zip ou pasta).",
};

function sourceNote(source) {
  const text = SOURCE_TEXT[source];
  return text ? h("p", { class: `small ${source === "gone" ? "callout warn" : "muted"}`, "data-source": source }, text) : null;
}

export function diagnosisSection(p, reopen, { empty = null } = {}) {
  if (!FAILED.includes(p.status)) return null;
  const host = h("div", { class: "stack", style: { marginTop: "12px" } }, h("p", { class: "small muted" }, "Lendo as saídas…"));
  api.get(`/api/pipeline/${p.uid}/diagnosis`).then((d) => {
    if (!d.diagnoses.length) { mount(host, d.source === "gone" ? sourceNote(d.source) : null, empty); return; }
    const plan = d.plan;
    const aiHost = h("div");
    // Venustas (#68): no modo pacote nada é reenviado daqui; o botão gera o pacote novo para rodar lá fora.
    const resend = p.mode === "package" ? "gerar o pacote" : "reenviar";
    const retry = plan.fixed.length ? h("button", { onclick: async (e) => {
      e.target.disabled = true;
      try { await api.post(`/api/pipeline/${p.uid}/retry`); toast(p.mode === "package"
        ? "Pacote atualizado. Falta calcular: baixe o pacote novo e rode `bash run.sh`; o que já terminou não roda de novo."
        : "Reenviado: só as etapas que falharam rodam de novo."); reopen(); }
      catch (err) { toast(err.message, "error"); e.target.disabled = false; }
    } }, plan.manual.length ? `Corrigir o que dá e ${resend}`
      // Computador ocupado (código 75), etapa sem resultado ou interrompida por sinal, e nada mais: não há o que
      // corrigir, só tentar de novo.
      : plan.fixed.every((x) => ["busy", "no_result", "aborted"].includes(x.rule)) ? "Tentar de novo" : `Corrigir e ${resend}`) : null;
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
      sourceNote(d.source),
      d.diagnoses.map((x) => item(x, p, reopen)),
      plan.changes.length ? h("div", {}, h("p", { class: "small" }, "A correção muda:"), h("ul", { class: "small" }, plan.changes.map(change))) : null,
      h("p", { class: "small muted" },
        d.auto_fix ? `Reenvio automático: ${d.auto_left} restante(s) neste pipeline. Só entra sozinho o que não muda o resultado (convergência, memória, ciclos, tempo de fila).`
          : "Reenvio automático desligado neste pipeline."),
      h("div", { class: "row" }, retry, ask),
      h("p", { class: "small muted" }, "A IA recebe as últimas linhas das saídas e os parâmetros das etapas com falha — não o perfil de acesso ao computador de cálculo. A credencial vem do ambiente (ANTHROPIC_API_KEY) e não é gravada."),
      aiHost,
      d.corrections.length ? h("details", { class: "advanced" }, h("summary", {}, `${d.corrections.length} reenvio(s) anterior(es)`),
        h("ul", { class: "small" }, d.corrections.map((c) => h("li", {}, `${c.at} · ${c.auto ? "automático" : "manual"} · ${c.what || c.rules.join(", ")} · ${c.rerun.length} etapa(s)${c.attempt ? ` · anterior em tentativas/${c.attempt}` : ""}`)))) : null);
  }).catch((err) => mount(host, h("div", { class: "callout fail" }, `Diagnóstico indisponível: ${err.message}`)));
  return host;
}
