// Backup (S5, whole gateway): an encrypted copy of /data made by the gateway
// with a password typed here (never stored), then downloaded. The three
// newest stay in /data/backups and are listed with their download links.
// Restore is a CLI step on purpose: `gateway backup restore`.

import { h, render, uid } from "./dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {{ name: string, size: number, url: string }} BackupItem */

export const PASSWORD_MIN = 12;
export const PASSWORD_MAX = 128;

/**
 * What is wrong with the two passwords, as an i18n key; `null` when they can be used.
 * @param {string} password
 * @param {string} again
 * @returns {string | null}
 */
export function backupPasswordProblem(password, again) {
  if (password.length < PASSWORD_MIN || password.length > PASSWORD_MAX) {
    return "backup.password_length";
  }
  if (password !== again) {
    return "backup.password_mismatch";
  }
  return null;
}

/**
 * A size in kB or MB for people.
 * @param {number} bytes
 * @param {string} lang
 * @returns {string}
 */
export function sizeText(bytes, lang) {
  const format = new Intl.NumberFormat(lang, { maximumFractionDigits: 1 });
  if (bytes < 1024 * 1024) {
    return `${format.format(Math.max(bytes, 1) / 1024)} kB`;
  }
  return `${format.format(bytes / (1024 * 1024))} MB`;
}

/**
 * @param {AppContext} ctx
 * @returns {{ el: HTMLElement, load: () => Promise<void> }}
 */
export function createBackupPanel(ctx) {
  // The panel sits inside the "whole gateway" card of S5: its title is a level-3 heading.
  const { i18n } = ctx;
  const headingId = uid("backup-title");
  const passwordId = uid("backup-password");
  const againId = uid("backup-again");
  const hintId = `${passwordId}-hint`;
  /** @param {string} id @param {string} testid */
  const passwordInput = (id, testid) =>
    /** @type {HTMLInputElement} */ (
      h("input", {
        id,
        class: "input",
        type: "password",
        autocomplete: "new-password",
        minlength: String(PASSWORD_MIN),
        maxlength: String(PASSWORD_MAX),
        "aria-describedby": hintId,
        "data-testid": testid,
      })
    );
  const password = passwordInput(passwordId, "backup-password");
  const again = passwordInput(againId, "backup-password-again");
  /** @param {string} testid @param {string} key */
  const option = (testid, key) => {
    const box = /** @type {HTMLInputElement} */ (h("input", { type: "checkbox", "data-testid": testid }));
    return { box, label: h("label", { class: "checkbox" }, box, h("span", { text: i18n.t(key) })) };
  };
  const history = option("backup-history", "backup.with_history");
  const diagnostics = option("backup-diagnostics", "backup.with_diagnostics");
  const submit = /** @type {HTMLButtonElement} */ (
    h("button", { type: "submit", class: "btn btn-primary btn-small", "data-testid": "backup-create", text: i18n.t("backup.create") })
  );
  const status = h("p", { class: "settings-status", role: "status", "data-testid": "backup-status" });
  const list = h("ul", { class: "backup-list", "data-testid": "backup-list" });
  const form = h(
    "form",
    { class: "backup-form", novalidate: true },
    h("label", { for: passwordId, class: "field-label", text: i18n.t("backup.password") }),
    password,
    h("label", { for: againId, class: "field-label", text: i18n.t("backup.password_again") }),
    again,
    h("p", { class: "field-hint", id: hintId, text: i18n.t("backup.password_hint", { min: PASSWORD_MIN }) }),
    history.label,
    diagnostics.label,
    h("div", { class: "settings-row" }, submit),
  );
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void create();
  });
  const el = h(
    "section",
    { class: "backup-panel", "aria-labelledby": headingId, "data-testid": "backup-panel" },
    h("h3", { id: headingId, text: i18n.t("backup.title") }),
    h("p", { class: "section-lead", text: i18n.t("backup.lead") }),
    form,
    status,
    h("h4", { text: i18n.t("backup.kept") }),
    list,
    h("p", { class: "field-hint", text: i18n.t("backup.restore_hint") }),
  );

  /**
   * @param {string} text
   * @param {boolean} [error]
   */
  function say(text, error = false) {
    status.textContent = text;
    status.classList.toggle("form-error", error);
  }

  /** @param {BackupItem[]} items */
  function show(items) {
    render(list, () =>
      items.length === 0
        ? [h("li", { class: "empty-text", text: i18n.t("backup.none") })]
        : items.map((item) =>
            h(
              "li",
              {},
              h("a", { href: item.url, download: item.name, "data-testid": "backup-download", text: item.name }),
              h("span", { class: "field-hint", text: ` ${sizeText(item.size, i18n.lang)}` }),
            ),
          ),
    );
  }

  async function load() {
    const result = await ctx.api.get("/backups");
    show(result.ok && Array.isArray(result.data?.backups) ? result.data.backups : []);
  }

  async function create() {
    const problem = backupPasswordProblem(password.value, again.value);
    for (const input of [password, again]) {
      input.removeAttribute("aria-invalid");
    }
    if (problem) {
      const wrong = problem === "backup.password_mismatch" ? again : password;
      wrong.setAttribute("aria-invalid", "true");
      say(i18n.t(problem, { min: PASSWORD_MIN, max: PASSWORD_MAX }), true);
      wrong.focus();
      return;
    }
    submit.disabled = true;
    say(i18n.t("backup.working"));
    const result = await ctx.api.post("/backups", {
      password: password.value,
      history: history.box.checked,
      diagnostics: diagnostics.box.checked,
    });
    submit.disabled = false;
    if (!result.ok) {
      say(result.field === "password" ? i18n.t("backup.password_length", { min: PASSWORD_MIN, max: PASSWORD_MAX }) : i18n.error(result.code), true);
      return;
    }
    password.value = "";
    again.value = "";
    const text = i18n.t("backup.done", { name: result.data.name, size: sizeText(result.data.size, i18n.lang) });
    say(text);
    ctx.announce(text);
    await load();
    /** @type {HTMLElement | null} */ (list.querySelector("a"))?.focus();
  }

  return { el, load };
}
