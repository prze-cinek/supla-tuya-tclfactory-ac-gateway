// S1 LoginScreen (WF2, BR1.2, BR1.3, BR1.9): no attempt counter, no length
// rules in the interface; the password lives only in the field and is
// cleared after every attempt.

import { h, icon, toggleAttr, uid } from "../components/dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../services/session.js").LoginOutcome} LoginOutcome */

export const MIN_ERROR_MS = 1000;

/** Login outcome -> message key; `ok` has none. */
export const LOGIN_MESSAGES = Object.freeze({
  unauthorized: "login.wrong_password",
  busy: "login.busy",
  unreachable: "login.unreachable",
  misconfigured: "login.misconfigured",
  forbidden: "error.forbidden_origin",
  open: "login.no_password",
  error: "error.generic",
});

/**
 * @param {AppContext} ctx
 * @returns {Screen}
 */
export function createLoginScreen(ctx) {
  const { i18n } = ctx;
  const inputId = uid("password");
  const errorId = uid("login-error");
  const error = h("p", {
    id: errorId,
    class: "form-error",
    tabindex: "-1",
    hidden: true,
    "data-testid": "login-error",
  });
  const input = h("input", {
    id: inputId,
    type: "password",
    class: "input",
    name: "password",
    autocomplete: "current-password",
    "aria-describedby": errorId,
    "data-testid": "login-password",
  });
  const reveal = h(
    "button",
    {
      type: "button",
      class: "btn-icon",
      "aria-pressed": "false",
      "data-testid": "login-show-password",
      onclick: () => {
        const showing = input.type === "text";
        input.type = showing ? "password" : "text";
        reveal.setAttribute("aria-pressed", String(!showing));
      },
    },
    icon("eye"),
    h("span", { class: "sr-only", text: i18n.t("login.show_password") }),
  );
  const submitText = h("span", { text: i18n.t("login.submit") });
  const spinner = h("span", { class: "spinner", hidden: true }, icon("loader-2"));
  const submit = h(
    "button",
    { type: "submit", class: "btn btn-primary btn-block", "data-testid": "login-submit" },
    spinner,
    submitText,
  );
  const fields = h(
    "div",
    { class: "login-fields" },
    h("label", { for: inputId, class: "field-label", text: i18n.t("login.password") }),
    h("div", { class: "input-with-button" }, input, reveal),
    submit,
  );
  const form = h("form", { class: "login-form", novalidate: true, "data-testid": "login-form" }, fields, error);
  const card = h(
    "div",
    { class: "login-card" },
    h("p", { class: "login-logo" }, icon("air-conditioning")),
    h("h1", { text: i18n.t("app.name") }),
    form,
  );
  const el = h("main", { id: "main", class: "login-screen", tabindex: "-1" }, card);

  /** @param {string | null} key */
  function showError(key) {
    toggleAttr(error, "hidden", key === null);
    error.textContent = key === null ? "" : i18n.t(key);
    if (key === null) {
      input.removeAttribute("aria-invalid");
    } else {
      input.setAttribute("aria-invalid", "true");
    }
  }

  /** @param {boolean} busy */
  function setBusy(busy) {
    input.disabled = busy;
    submit.disabled = busy;
    toggleAttr(spinner, "hidden", !busy);
    submitText.textContent = i18n.t(busy ? "login.submitting" : "login.submit");
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const password = input.value;
    if (password === "") {
      showError("login.empty");
      input.focus();
      return;
    }
    showError(null);
    setBusy(true);
    const started = ctx.timers.now();
    const outcome = await ctx.session.login(password);
    input.value = "";
    if (outcome === "ok") {
      setBusy(false);
      const target = ctx.memory.get("returnTo") ?? "#/";
      ctx.memory.delete("returnTo");
      ctx.navigate(target);
      return;
    }
    const wait = MIN_ERROR_MS - (ctx.timers.now() - started);
    if (wait > 0) {
      await new Promise((resolve) => ctx.timers.setTimeout(() => resolve(undefined), wait));
    }
    setBusy(false);
    const key = LOGIN_MESSAGES[/** @type {Exclude<LoginOutcome, "ok">} */ (outcome)];
    showError(key);
    ctx.announce(i18n.t(key));
    if (outcome === "misconfigured") {
      fields.hidden = true;
    } else {
      input.focus();
    }
  });

  const state = ctx.store.get();
  if (state.mode === "misconfigured") {
    fields.hidden = true;
    showError("login.misconfigured");
  } else if (state.mode === "unreachable") {
    showError("login.unreachable");
  } else if (state.expired) {
    showError("login.expired");
  }

  return {
    el,
    title: i18n.t("app.name"),
    update() {},
    focusTarget: () => (fields.hidden ? error : input),
  };
}
