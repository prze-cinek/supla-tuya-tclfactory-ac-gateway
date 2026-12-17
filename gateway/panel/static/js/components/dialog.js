// Modal windows on the native <dialog> (showModal keeps the focus inside and
// makes the page behind inert). Escape cancels, and the focus goes back to
// the element that opened the window (frontend-components.md S7).

import { h, uid } from "./dom.js";

/** @typedef {import("../services/i18n.js").I18n} I18n */

/**
 * @param {{ role: "dialog" | "alertdialog", testid: string, onCancel: () => boolean | void }} options
 *   `onCancel` returns `false` to keep the window open (e.g. to ask first).
 */
export function createModal(options) {
  const titleId = uid("dialog-title");
  const dialog = h("dialog", {
    class: "modal",
    role: options.role,
    "aria-modal": "true",
    "aria-labelledby": titleId,
    "data-testid": options.testid,
  });
  /** @type {Element | null} */
  let opener = null;
  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    if (options.onCancel() !== false) {
      close();
    }
  });

  function open() {
    opener = document.activeElement;
    document.body.append(dialog);
    dialog.showModal();
  }

  function close() {
    if (dialog.open) {
      dialog.close();
    }
    dialog.remove();
    if (opener instanceof HTMLElement && opener.isConnected) {
      opener.focus();
    }
  }

  return { dialog, titleId, open, close };
}

/**
 * The confirmation window of S7: "Anuluj" is the default; with `requireTypedId`
 * the confirm button works only when the typed text equals the id.
 * @param {I18n} i18n
 * @param {{
 *   title: string,
 *   body: string[],
 *   confirmLabel: string,
 *   testid: string,
 *   requireTypedId?: string,
 *   fields?: HTMLElement[],
 *   primary?: boolean,
 *   onConfirm: (typed: string) => Promise<string | null>
 * }} options `onConfirm` resolves to an error text, or `null` to close; `fields`
 * (form fields) follow the text, `primary` gives a plain confirm button.
 */
export function openConfirmDialog(i18n, options) {
  const modal = createModal({ role: "alertdialog", testid: options.testid, onCancel: () => true });
  const error = h("p", { class: "form-error", role: "alert", hidden: true });
  const cancel = h("button", {
    type: "button",
    class: "btn",
    "data-testid": `${options.testid}-cancel`,
    text: i18n.t("action.cancel"),
    onclick: () => modal.close(),
  });
  const confirm = h("button", {
    type: "button",
    class: options.primary ? "btn btn-primary" : "btn btn-danger",
    "data-testid": `${options.testid}-confirm`,
    text: options.confirmLabel,
  });
  /** @type {HTMLInputElement | null} */
  let typed = null;
  /** @type {HTMLElement[]} */
  const children = [
    h("h2", { id: modal.titleId, text: options.title }),
    ...options.body.map((text) => h("p", { text })),
    ...(options.fields ?? []),
  ];
  if (options.requireTypedId !== undefined) {
    const inputId = uid("confirm-id");
    const expected = options.requireTypedId;
    const input = h("input", {
      id: inputId,
      type: "text",
      class: "input",
      autocomplete: "off",
      spellcheck: "false",
      "data-testid": `${options.testid}-typed`,
    });
    typed = input;
    confirm.disabled = true;
    input.addEventListener("input", () => {
      confirm.disabled = input.value !== expected;
    });
    children.push(
      h("label", { for: inputId, class: "field-label", text: i18n.t("dialog.type_id", { id: expected }) }),
      input,
    );
  }
  confirm.addEventListener("click", async () => {
    confirm.disabled = true;
    const message = await options.onConfirm(typed?.value ?? "");
    if (message === null) {
      modal.close();
      return;
    }
    error.textContent = message;
    error.hidden = false;
    confirm.disabled = typed !== null && typed.value !== options.requireTypedId;
  });
  modal.dialog.append(...children, error, h("div", { class: "dialog-actions" }, cancel, confirm));
  modal.open();
  cancel.focus();
  return modal;
}
