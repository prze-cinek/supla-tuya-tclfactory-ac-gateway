// The notice of S3 about settings chosen while the unit is off: which ones wait
// until it is turned on, with a button that forgets them all.

import { segment } from "../services/api.js";
import { flatten } from "../services/state.js";
import { h, icon, toggleAttr } from "./dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../types.js").Device} Device */

/**
 * @param {AppContext} ctx
 * @param {string} deviceId
 * @returns {{ el: HTMLElement, update: (device: Device) => void }}
 */
export function createHeldNotice(ctx, deviceId) {
  const { i18n } = ctx;
  const text = h("p");
  const problem = h("p", { class: "form-error", role: "status" });
  const cancel = h("button", {
    type: "button",
    class: "btn btn-small",
    "data-testid": "held-cancel",
    text: i18n.t("held.cancel"),
    onclick: () => void forget(),
  });
  const el = h(
    "div",
    { class: "notice held-notice", role: "region", "aria-label": i18n.t("held.title"), hidden: true, "data-testid": "held" },
    icon("info-circle"),
    h("div", { class: "held-text" }, h("strong", { text: i18n.t("held.title") }), text, problem),
    cancel,
  );

  async function forget() {
    cancel.disabled = true;
    const result = await ctx.api.del(`/devices/${segment(deviceId)}/held`);
    cancel.disabled = false;
    problem.textContent = result.ok ? "" : i18n.error(result.code);
    if (result.ok) {
      ctx.announce(i18n.t("held.cancelled"));
    }
  }

  return {
    el,
    update(device) {
      const names = Object.keys(flatten(device.held));
      toggleAttr(el, "hidden", names.length === 0);
      text.textContent = names.map((name) => i18n.functionName(name)).join(", ");
    },
  };
}
