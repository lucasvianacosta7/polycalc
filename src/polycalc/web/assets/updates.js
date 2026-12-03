// Atualizações (E20): o PolyCalc contra o GitHub (botão para atualizar ou automático) e os pacotes contra a
// última versão publicada. Fica no fim da página Ambiente.
import { api } from "./api.js";
import { h, mount, toast } from "./ui.js";

function programBox(st, reload) {
  const auto = h("input", { type: "checkbox", checked: !!st.settings?.auto, onchange: async () => {
    try { await api.put("/api/updates/settings", { auto: auto.checked }); toast(auto.checked ? "Atualização automática ligada." : "Atualização automática desligada."); }
    catch (err) { toast(err.message, "error"); auto.checked = !auto.checked; }
  } });
  const apply = st.can_update ? h("button", { onclick: async (e) => {
    e.target.disabled = true;
    try { const r = await api.post("/api/updates/program/apply"); toast(r.message); reload(); }
    catch (err) { toast(err.message, "error"); e.target.disabled = false; }
  } }, `Atualizar agora (${st.behind})`) : null;
  return h("div", { class: "stack" },
    h("p", {}, h("strong", {}, `PolyCalc ${st.current}`),
      st.kind === "git" ? h("span", { class: "muted small" }, ` · ramo ${st.branch} · commit ${st.commit}${st.upstream ? ` · segue ${st.upstream}` : ""}`)
        : h("span", { class: "muted small" }, " · instalado pelo instalador")),
    h("div", { class: `callout ${st.can_update ? "warn" : st.behind ? "fail" : ""}` }, st.message || ""),
    (st.new_commits || []).length ? h("details", { class: "advanced" }, h("summary", {}, "O que mudou no GitHub"),
      h("ul", { class: "small mono" }, st.new_commits.map((c) => h("li", {}, c)))) : null,
    (st.dirty_files || []).length ? h("details", { class: "advanced" }, h("summary", {}, `Mudanças locais sem commit (${st.dirty_files.length})`),
      h("ul", { class: "small mono" }, st.dirty_files.map((f) => h("li", {}, f)))) : null,
    st.url && /^https:\/\/github\.com\//.test(st.url) ? h("a", { href: st.url, target: "_blank", rel: "noopener" }, "Página da versão nova no GitHub") : null,
    st.kind === "git" && !st.maintainer ? h("p", { class: "small muted" },
      "Só quem mantém o PolyCalc neste computador atualiza o programa (vale para todos os pesquisadores). Para marcar, no terminal: ",
      h("code", {}, 'polycalc user maintainer "SEU NOME"'), ".") : null,
    h("div", { class: "row" }, apply, h("button", { class: "secondary", onclick: reload }, "↻ Verificar de novo"),
      st.kind === "git" && st.maintainer ? h("label", { class: "row small" }, auto, " Atualizar sozinho ao abrir (só quando não há mudanças locais)") : null));
}

function packagesTable(rows) {
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Pacote"), h("th", {}, "Instalado"), h("th", {}, "Mais nova"), h("th", {}, "Situação"))),
    h("tbody", {}, rows.map((r) => h("tr", {},
      h("td", {}, r.name), h("td", { class: "mono" }, r.installed || "—"), h("td", { class: "mono" }, r.latest || "—"),
      h("td", { class: "small" }, r.error ? h("span", { class: "muted" }, "sem resposta da internet")
        : !r.installed ? h("span", { class: "muted" }, "não instalado")
          : r.update ? h("span", { class: "badge warn" }, "há versão nova") : h("span", { class: "badge completed" }, "em dia"),
        r.note ? h("div", { class: "muted" }, r.note) : null))))));
}

export function updatesCard({ showTitle = true } = {}) {
  const progHost = h("div", {}, h("p", { class: "muted small" }, "Consultando o GitHub…"));
  const pkgHost = h("div", {}, h("button", { class: "secondary", onclick: async (e) => {
    e.target.disabled = true;
    mount(pkgHost, h("p", { class: "muted small" }, "Consultando o PyPI e o conda-forge…"));
    try { mount(pkgHost, packagesTable(await api.get("/api/updates/packages")),
      h("p", { class: "small muted" }, "Só informa: o PolyCalc não troca pacotes sozinho. Atualizar um pacote pode mudar resultados; o RDKit fica fixo.")); }
    catch (err) { mount(pkgHost, h("div", { class: "callout fail" }, err.message)); }
  } }, "Verificar atualizações dos pacotes"));
  async function load() {
    mount(progHost, h("p", { class: "muted small" }, "Consultando o GitHub…"));
    try { mount(progHost, programBox(await api.get("/api/updates/program"), load)); }
    catch (err) { mount(progHost, h("div", { class: "callout fail" }, err.message)); }
  }
  load();
  return h("section", { class: "card", style: showTitle ? { marginTop: "18px" } : undefined },
    showTitle ? h("h2", {}, "Atualizações") : null,
    h("h3", {}, "Programa"), progHost, h("h3", {}, "Pacotes"), pkgHost);
}
