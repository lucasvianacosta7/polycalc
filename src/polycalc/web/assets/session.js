// Sessão do pesquisador na interface (E11-S01; specs sign-in e session-menu; ADR-006).
// A sessão vive num cookie HttpOnly no servidor; aqui só guardamos quem está usando, para a UI.

import { api } from "./api.js";
import { h, blueprintSchematicBg, mount, PURPOSE, s, toast } from "./ui.js";

export const session = { user: null };

const DRAFT_PREFIX = "polycalc-pipeline-draft";

// Rascunho do pipeline por pesquisador: na conta Windows compartilhada, o rascunho de um não aparece para outro.
export function draftKey() {
  return `${DRAFT_PREFIX}:${session.user ? session.user.uid : "anon"}`;
}

export function clearDraft() {
  try {
    localStorage.removeItem(draftKey());
    localStorage.removeItem(DRAFT_PREFIX); // rascunho antigo, de antes do login
  } catch { /* sem storage */ }
}

function waves() {
  // Ondas discretas só na Entrada (design system, p. 2).
  const paths = [0, 1, 2, 3, 4, 5].map((i) =>
    s("path", { d: `M0 ${40 + i * 14} C 180 ${10 + i * 14}, 360 ${80 + i * 14}, 560 ${40 + i * 14} S 900 ${10 + i * 14}, 1200 ${50 + i * 14}` }));
  return s("svg", { class: "waves", viewBox: "0 0 1200 160", preserveAspectRatio: "none", "aria-hidden": "true" }, paths);
}

// ---------------------------------------------------------------------------
// Tela de Entrada
// ---------------------------------------------------------------------------

export async function renderSignIn(host, { expired = false, onSignedIn }) {
  document.body.classList.add("signed-out");
  let users = [];
  try { users = await api.get("/api/auth/users"); } catch { /* lista indisponível: segue com cadastro */ }
  const last = (() => { try { return localStorage.getItem("polycalc-last-user"); } catch { return null; } })();

  const card = h("div", { class: "signin-card", "data-testid": "e11-s01-signin" });
  const banner = expired
    ? h("div", { class: "callout", role: "status" },
      "Sua sessão terminou depois de 8 h sem uso. As credenciais do computador de cálculo foram apagadas da memória.")
    : null;

  function passwordField(id, label, autocomplete, helpText) {
    const input = h("input", { id, type: "password", autocomplete, "aria-describedby": `${id}-err` });
    const toggle = h("button", { type: "button", class: "ghost small", "aria-pressed": "false", "aria-label": "Mostrar senha",
      onclick: () => {
        const show = input.type === "password";
        input.type = show ? "text" : "password";
        toggle.setAttribute("aria-pressed", String(show));
        toggle.setAttribute("aria-label", show ? "Ocultar senha" : "Mostrar senha");
        toggle.textContent = show ? "ocultar" : "mostrar";
      } }, "mostrar");
    const error = h("div", { id: `${id}-err`, class: "field-error" });
    return { input, error, node: h("div", { class: "field" }, h("label", { for: id }, label),
      h("div", { class: "row nowrap" }, input, toggle), helpText ? h("div", { class: "small muted" }, helpText) : null, error) };
  }

  function showError(field, message) {
    field.error.textContent = message;
    field.error.setAttribute("role", "alert");
  }

  async function finish(user, welcome) {
    session.user = user;
    try { localStorage.setItem("polycalc-last-user", user.name); } catch { /* ignore */ }
    document.body.classList.remove("signed-out");
    if (welcome) toast(`Bem-vindo(a), ${user.name.split(" ")[0]}.`);
    await onSignedIn(user);
  }

  function signInForm() {
    const select = h("select", { id: "e11-s01-user", "aria-label": "Pesquisador" },
      users.map((u) => h("option", { value: u.name, selected: u.name === last }, u.name)));
    const pwd = passwordField("e11-s01-password", "Senha", "current-password");
    const submit = h("button", { type: "submit" }, "Entrar");
    const forgot = h("div", { class: "small muted", hidden: true },
      "A senha não pode ser recuperada, só redefinida. Peça a quem mantém o PolyCalc no lab para rodar ",
      h("code", {}, `polycalc user reset-password "<seu nome>"`), " neste computador.");
    const form = h("form", { novalidate: true, onsubmit: async (ev) => {
      ev.preventDefault();
      pwd.error.textContent = "";
      submit.disabled = true;
      submit.textContent = "Entrando…";
      try {
        const user = await api.post("/api/auth/login", { name: select.value, password: pwd.input.value });
        await finish(user, false);
      } catch (err) {
        pwd.input.value = "";
        pwd.input.focus();
        showError(pwd, err.message);
      } finally {
        submit.disabled = false;
        submit.textContent = "Entrar";
      }
    } },
    h("div", { class: "field" }, h("label", { for: "e11-s01-user" }, "Pesquisador"), select),
    pwd.node, submit);
    mount(card, h("h1", {}, "Quem está usando o PolyCalc?"), h("p", { class: "muted signin-purpose" }, PURPOSE), banner, form,
      h("div", { class: "signin-links" },
        h("button", { type: "button", class: "link", onclick: () => mount(card, registerForm()) }, "Cadastrar novo pesquisador"),
        h("button", { type: "button", class: "link", "aria-expanded": "false", onclick: (ev) => {
          forgot.hidden = !forgot.hidden;
          ev.currentTarget.setAttribute("aria-expanded", String(!forgot.hidden));
        } }, "Esqueceu a senha?")),
      forgot, shared());
    (users.length ? (last ? pwd.input : select) : select).focus();
  }

  function registerForm() {
    const name = h("input", { id: "e11-s01-name", type: "text", autocomplete: "name", "aria-describedby": "e11-s01-name-err" });
    const nameError = h("div", { id: "e11-s01-name-err", class: "field-error" });
    const pwd = passwordField("e11-s01-new-password", "Senha", "new-password",
      "Pelo menos 10 caracteres. Não deixe o navegador salvar a senha neste computador.");
    const again = passwordField("e11-s01-again", "Repita a senha", "new-password");
    const submit = h("button", { type: "submit" }, "Cadastrar e entrar");
    const form = h("form", { novalidate: true, onsubmit: async (ev) => {
      ev.preventDefault();
      for (const f of [pwd, again]) f.error.textContent = "";
      nameError.textContent = "";
      if (!name.value.trim()) { nameError.textContent = "Informe o nome do pesquisador."; nameError.setAttribute("role", "alert"); name.focus(); return; }
      if (pwd.input.value.length < 10) { showError(pwd, "Pelo menos 10 caracteres na senha."); pwd.input.focus(); return; }
      if (pwd.input.value !== again.input.value) { showError(again, "As senhas não conferem."); again.input.focus(); return; }
      submit.disabled = true;
      try {
        const user = await api.post("/api/auth/register", { name: name.value, password: pwd.input.value });
        await finish(user, true);
      } catch (err) {
        if (err.payload?.error?.code === "NAME_TAKEN") { nameError.textContent = err.message; nameError.setAttribute("role", "alert"); name.focus(); }
        else showError(pwd, err.message);
      } finally {
        submit.disabled = false;
      }
    } },
    h("div", { class: "field" }, h("label", { for: "e11-s01-name" }, "Nome"), name, nameError),
    pwd.node, again.node,
    h("div", { class: "row" }, submit,
      users.length ? h("button", { type: "button", class: "tertiary", onclick: () => signInForm() }, "Voltar") : null));
    queueMicrotask(() => name.focus());
    return [h("h1", {}, "Cadastrar novo pesquisador"), h("p", { class: "muted signin-purpose" }, PURPOSE),
      users.length ? null : h("p", { class: "muted" }, "Nenhum pesquisador cadastrado neste computador ainda."),
      form, shared()];
  }

  function shared() {
    return h("p", { class: "small muted signin-shared" },
      "ⓘ Este computador é compartilhado. Ao terminar, use ", h("strong", {}, "Sair"),
      " (menu do seu nome, no canto superior direito).");
  }

  mount(host, h("div", { class: "signin" }, blueprintSchematicBg(), waves(), card));
  if (users.length) signInForm(); else mount(card, registerForm());
}

// ---------------------------------------------------------------------------
// Menu do pesquisador (topbar)
// ---------------------------------------------------------------------------

export function renderSessionMenu(host, { onSignedOut }) {
  if (!session.user) { mount(host); return; }
  const idleHours = Math.round((session.user.idle_seconds || 28800) / 3600);
  const items = [];
  const menu = h("div", { class: "session-menu", role: "menu", hidden: true, id: "e11-s01-menu" });
  const button = h("button", { class: "session-button ghost", "aria-haspopup": "menu", "aria-expanded": "false",
    "aria-controls": "e11-s01-menu", "aria-label": `${session.user.name}, menu da sessão`, "data-testid": "e11-s01-session" },
  h("span", { class: "session-dot", "aria-hidden": "true" }), session.user.name, " ▾");

  function close(focusButton = true) {
    menu.hidden = true;
    button.setAttribute("aria-expanded", "false");
    if (focusButton) button.focus();
  }
  function open() {
    menu.hidden = false;
    button.setAttribute("aria-expanded", "true");
    items[0]?.focus();
  }
  async function signOut(message) {
    try { await api.post("/api/auth/logout"); } catch { /* servidor fora: limpamos o lado do navegador mesmo assim */ }
    clearDraft();
    session.user = null;
    close(false);
    toast(message);
    await onSignedOut();
  }

  const change = h("button", { role: "menuitem", class: "menu-item", onclick: () => signOut("Sessão encerrada. Escolha o pesquisador.") }, "Trocar de pesquisador");
  const exit = h("button", { role: "menuitem", class: "menu-item", onclick: () => signOut("Você saiu. Nenhuma credencial ficou neste computador.") }, "Sair");
  items.push(change, exit);
  mount(menu,
    h("div", { class: "menu-head" }, h("strong", {}, session.user.name),
      h("div", { class: "small muted" }, `Sessão ativa · expira após ${idleHours} h sem uso`)),
    h("hr"), change, exit);

  button.addEventListener("click", () => (menu.hidden ? open() : close()));
  menu.addEventListener("keydown", (ev) => {
    const i = items.indexOf(document.activeElement);
    if (ev.key === "Escape") { ev.preventDefault(); close(); }
    else if (ev.key === "ArrowDown") { ev.preventDefault(); items[(i + 1) % items.length].focus(); }
    else if (ev.key === "ArrowUp") { ev.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
  });
  document.addEventListener("click", (ev) => { if (!host.contains(ev.target) && !menu.hidden) close(false); });
  mount(host, h("div", { class: "session-wrap" }, button, menu));
}
