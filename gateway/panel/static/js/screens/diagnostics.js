// S5 DiagnosticsScreen (BR7.1): raw DPS of one device, read only. The rows
// follow `raw_dps` of a second stream `/events?raw_device={id}`; a changed row
// says "zmieniono" for 3 s. Row changes are not announced (aria-live).
// The tools menu opens the capture wizard in one of its modes (discover,
// verify the reading, verify the writing, energy), the device health screen
// (connection, comparison with SUPLA, journal) and the support bundle.

import { h, icon, render, timeText, uid } from "../components/dom.js";
import { dataTable } from "../components/table.js";
import { segment } from "../services/api.js";
import { openRawStream } from "../services/events.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {{ dp: string, value: unknown, function: string | null, confidence: string | null, changed_at: string | null }} DpsRow */

export const HIGHLIGHT_MS = 3000;
/** The capture modes of the tools menu; the first one is the plain wizard link. */
export const TOOLS = ["discover", "verify", "verify_write", "energy"];

/**
 * Merge one `raw_dps` change into the rows; new DPs get "unknown" meaning.
 * @param {DpsRow[]} rows
 * @param {Record<string, unknown>} changed
 * @param {string} at
 * @returns {DpsRow[]}
 */
export function mergeRawDps(rows, changed, at) {
  const next = rows.map((row) => (row.dp in changed ? { ...row, value: changed[row.dp], changed_at: at } : row));
  for (const [dp, value] of Object.entries(changed)) {
    if (!rows.some((row) => row.dp === dp)) {
      next.push({ dp, value, function: null, confidence: null, changed_at: at });
    }
  }
  return next.sort((a, b) => Number(a.dp) - Number(b.dp) || a.dp.localeCompare(b.dp));
}

/**
 * @param {AppContext} ctx
 * @returns {Screen}
 */
export function createDiagnosticsScreen(ctx) {
  const { i18n } = ctx;
  const selectId = uid("diag-device");
  const select = h("select", { id: selectId, class: "input", "data-testid": "diagnostics-device-select" });
  /** @type {Record<string, string>} */
  const toolIcons = { discover: "stethoscope", verify: "eye", verify_write: "refresh", energy: "activity" };
  /**
   * One tool of the menu: a link card with an icon, a title and what it does.
   * @param {string} mode
   * @param {string} testid
   * @param {string} titleKey
   */
  const toolCard = (mode, testid, titleKey) =>
    h(
      "a",
      { class: "tool-card", "data-testid": testid, "data-mode": mode },
      icon(toolIcons[mode] ?? "stethoscope"),
      h("span", { class: "tool-title", text: i18n.t(titleKey) }),
      h("span", { class: "tool-desc", text: i18n.t(`diag.tool_desc.${mode}`) }),
    );
  const wizard = toolCard("discover", "diagnostics-capture-link", "diag.wizard");
  const tools = TOOLS.slice(1).map((mode) => toolCard(mode, `diagnostics-tool-${mode}`, `diag.tool.${mode}`));
  const health = h(
    "a",
    { class: "tool-card", "data-testid": "diagnostics-health" },
    icon("activity"),
    h("span", { class: "tool-title", text: i18n.t("diag.tool.health") }),
    h("span", { class: "tool-desc", text: i18n.t("diag.tool_desc.health") }),
  );
  const bundle = h(
    "a",
    { class: "tool-card", href: "/api/v1/diagnostics/bundle", download: true, "data-testid": "diagnostics-bundle" },
    icon("download"),
    h("span", { class: "tool-title", text: i18n.t("diag.tool.bundle") }),
    h("span", { class: "tool-desc", text: i18n.t("diag.tool_desc.bundle") }),
  );
  const toolsId = uid("diag-tools");
  const tableArea = h("div", { class: "dps-area", "data-testid": "dps-area" });
  const el = h(
    "section",
    { class: "screen diagnostics-screen" },
    h("h1", { text: i18n.t("diag.title") }),
    h(
      "div",
      { class: "toolbar" },
      h("label", { for: selectId, class: "field-label", text: i18n.t("diag.device") }),
      select,
      h("span", { class: "badge badge-muted" }, icon("eye"), h("span", { text: i18n.t("diag.read_only") })),
    ),
    h(
      "nav",
      { class: "diag-tools", "aria-labelledby": toolsId, "data-testid": "diagnostics-tools" },
      h("h2", { id: toolsId, text: i18n.t("diag.tools") }),
      h("p", { class: "section-lead", text: i18n.t("diag.tools_hint") }),
      h(
        "div",
        { class: "tool-grid" },
        h(
          "a",
          { class: "tool-card", href: "#/new-device", "data-testid": "diagnostics-new-device" },
          icon("plus"),
          h("span", { class: "tool-title", text: i18n.t("diag.tool.new_device") }),
          h("span", { class: "tool-desc", text: i18n.t("diag.tool_desc.new_device") }),
        ),
        health,
        wizard,
        ...tools,
        bundle,
      ),
    ),
    tableArea,
  );
  /** @type {DpsRow[]} */
  let rows = [];
  /** @type {Map<string, number>} */
  const highlighted = new Map();
  /** @type {(() => void) | null} */
  let closeRaw = null;
  let selected = ctx.memory.get("diagDevice") ?? "";
  let devicesSignature = "";
  /** @type {string | null} */
  let message = null;

  function draw() {
    const now = ctx.timers.now();
    render(tableArea, () => [
      message ? h("p", { class: "cmd-message", text: message }) : null,
      dataTable({
        caption: i18n.t("diag.caption"),
        testid: "dps-table",
        emptyText: message ? "" : i18n.t("diag.empty"),
        columns: [
          { key: "dp", label: "DP" },
          { key: "value", label: i18n.t("diag.col_value") },
          { key: "meaning", label: i18n.t("diag.col_meaning") },
          { key: "confidence", label: i18n.t("diag.col_confidence") },
          { key: "changed", label: i18n.t("diag.col_changed") },
        ],
        rows: rows.map((row) => {
          const fresh = (highlighted.get(row.dp) ?? 0) > now;
          return {
            dp: row.dp,
            value: JSON.stringify(row.value),
            meaning: row.function ? i18n.value("function", row.function) : i18n.t("diag.unknown"),
            confidence: row.confidence ? i18n.value("confidence", row.confidence) : "-",
            changed: [
              timeText(row.changed_at, i18n.lang, true) ?? "-",
              fresh ? h("span", { class: "badge badge-changed", text: i18n.t("diag.changed") }) : null,
            ],
          };
        }),
      }),
    ]);
  }

  /** @param {string} deviceId */
  async function choose(deviceId) {
    closeRaw?.();
    closeRaw = null;
    selected = deviceId;
    ctx.memory.set("diagDevice", deviceId);
    wizard.setAttribute("href", `#/diagnostics/${encodeURIComponent(deviceId)}/capture`);
    health.setAttribute("href", `#/diagnostics/${encodeURIComponent(deviceId)}/health`);
    for (const tool of tools) {
      tool.setAttribute("href", `#/diagnostics/${encodeURIComponent(deviceId)}/capture/${tool.dataset.mode}`);
    }
    rows = [];
    message = null;
    draw();
    if (!deviceId) {
      return;
    }
    const result = await ctx.api.get(`/diagnostics/${segment(deviceId)}/dps`);
    if (selected !== deviceId) {
      return;
    }
    if (!result.ok) {
      message = i18n.error(result.code);
      draw();
      return;
    }
    rows = Array.isArray(result.data?.dps) ? result.data.dps : [];
    draw();
    closeRaw = openRawStream(ctx.createSource, deviceId, (data) => {
      rows = mergeRawDps(rows, data.changed, data.at);
      const until = ctx.timers.now() + HIGHLIGHT_MS;
      for (const dp of Object.keys(data.changed)) {
        highlighted.set(dp, until);
      }
      draw();
      ctx.timers.setTimeout(draw, HIGHLIGHT_MS + 50);
    });
  }

  select.addEventListener("change", () => void choose(select.value));

  return {
    el,
    title: i18n.t("diag.title"),
    update(state) {
      const signature = state.devices.map((device) => `${device.id}:${device.name}`).join("|");
      if (signature === devicesSignature) {
        return;
      }
      devicesSignature = signature;
      select.replaceChildren(
        ...state.devices.map((device) => h("option", { value: device.id, text: device.name })),
      );
      if (!state.devices.some((device) => device.id === selected)) {
        selected = state.devices[0]?.id ?? "";
      }
      select.value = selected;
      if (selected && wizard.getAttribute("href") !== `#/diagnostics/${encodeURIComponent(selected)}/capture`) {
        void choose(selected);
      }
    },
    focusTarget: () => select,
    destroy() {
      closeRaw?.();
    },
  };
}
