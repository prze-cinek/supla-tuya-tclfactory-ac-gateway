// DpChangeNotice (S3): the air conditioner has stopped sending DPs of its
// learned set (for about an hour) or uses another protocol (three reads in a
// row), often after a firmware update. It names the DPs and the functions that lost theirs,
// links to the capture wizard's "verify" mode and lets the user accept the
// new set as the device's baseline.

import { h, icon } from "./dom.js";
import { segment } from "../services/api.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {import("../types.js").DpChange} DpChange */

/**
 * The lines of the notice: i18n keys with their values; empty parts are left out.
 * @param {DpChange} change
 * @param {(name: string) => string} functionName
 * @returns {{ key: string, params: Record<string, string> }[]}
 */
export function dpChangeLines(change, functionName) {
  /** @type {{ key: string, params: Record<string, string> }[]} */
  const lines = [];
  if (change.protocol_before !== change.protocol_now) {
    lines.push({
      key: "dp_change.protocol",
      params: { before: change.protocol_before ?? "?", now: change.protocol_now ?? "?" },
    });
  }
  if (change.missing_functions.length > 0) {
    lines.push({
      key: "dp_change.missing_functions",
      params: { functions: change.missing_functions.map(functionName).join(", ") },
    });
  }
  if (change.missing.length > 0) {
    lines.push({ key: "dp_change.missing", params: { dps: change.missing.join(", ") } });
  }
  if (change.added.length > 0) {
    lines.push({ key: "dp_change.added", params: { dps: change.added.join(", ") } });
  }
  return lines;
}

/**
 * @param {AppContext} ctx
 * @param {string} deviceId
 * @returns {{ el: HTMLElement, update: (device: Device) => void }}
 */
export function createDpChangeNotice(ctx, deviceId) {
  const { i18n } = ctx;
  const lines = h("ul", { class: "dp-change-lines" });
  const status = h("p", { class: "settings-status", role: "status" });
  const accept = h("button", {
    type: "button",
    class: "btn btn-small",
    "data-testid": "dp-change-accept",
    text: i18n.t("dp_change.accept"),
    onclick: () => void acceptChange(),
  });
  const el = h(
    "div",
    { class: "dp-change", role: "region", "aria-label": i18n.t("dp_change.title"), hidden: true, "data-testid": "dp-change" },
    h("p", { class: "dp-change-title" }, icon("alert-triangle"), h("strong", { text: i18n.t("dp_change.title") })),
    h("p", { text: i18n.t("dp_change.lead") }),
    lines,
    h(
      "div",
      { class: "settings-row" },
      h("a", {
        class: "btn btn-primary btn-small",
        href: `#/diagnostics/${segment(deviceId)}/capture/verify`,
        "data-testid": "dp-change-verify",
        text: i18n.t("dp_change.verify"),
      }),
      accept,
    ),
    status,
  );
  let shown = "";

  async function acceptChange() {
    const result = await ctx.api.post(`/devices/${segment(deviceId)}/dp-baseline`, {});
    status.textContent = result.ok ? i18n.t("dp_change.accepted") : i18n.error(result.code);
    status.classList.toggle("form-error", !result.ok);
    if (result.ok) {
      ctx.announce(i18n.t("dp_change.accepted"));
    }
  }

  return {
    el,
    update(device) {
      const change = device.dp_change ?? null;
      el.hidden = change === null;
      const next = change ? JSON.stringify(change) : "";
      if (next === shown) {
        return;
      }
      shown = next;
      lines.replaceChildren(
        ...(change ? dpChangeLines(change, (name) => i18n.functionName(name)) : []).map((line) =>
          h("li", { text: i18n.t(line.key, line.params) }),
        ),
      );
      if (change) {
        status.textContent = "";
      }
    },
  };
}
