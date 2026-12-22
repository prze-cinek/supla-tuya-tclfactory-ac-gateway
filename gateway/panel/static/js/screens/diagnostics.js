// S5 DiagnosticsScreen (BR7.1): raw DPS of one device, read only. The rows
// follow `raw_dps` of a second stream `/events?raw_device={id}`; a changed row
// says "zmieniono" for 3 s. Row changes are not announced (aria-live).
// The screen is cards, like S1: the new-device wizard at the top, then
// "Whole gateway" (the support bundle and the encrypted backup of /data),
// then "Device": the device chosen on small tiles with the connection state
// (a radio group), the tools that act on it (device health, the capture
// wizard modes: discover, verify the reading, verify the writing, energy)
// and its raw DPS.

import { createBackupPanel } from "../components/backup.js";
import { createDevicePicture } from "../components/picture.js";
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
 * The look of a device tile: the connection dot and the state text key.
 * @param {{ connection_state: string, diagnostic_only?: boolean }} device
 * @returns {{ dot: string, key: string }}
 */
export function deviceTileLook(device) {
  if (device.diagnostic_only) {
    return { dot: "dot-warn", key: "diag.no_profile" };
  }
  if (device.connection_state === "online") {
    return { dot: "dot-ok", key: "conn.online" };
  }
  if (device.connection_state === "connecting") {
    return { dot: "dot-warn", key: "conn.connecting" };
  }
  return { dot: "dot-bad", key: `conn.${device.connection_state}` };
}

/**
 * @param {AppContext} ctx
 * @returns {Screen}
 */
export function createDiagnosticsScreen(ctx) {
  const { i18n } = ctx;
  const pickerId = uid("diag-device");
  const picker = h("div", { class: "device-picker", role: "radiogroup", "aria-labelledby": pickerId, "data-testid": "diagnostics-devices" });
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
  const health = h(
    "a",
    { class: "tool-card", "data-testid": "diagnostics-health" },
    icon("activity"),
    h("span", { class: "tool-title", text: i18n.t("diag.tool.health") }),
    h("span", { class: "tool-desc", text: i18n.t("diag.tool_desc.health") }),
  );
  const wizard = toolCard("discover", "diagnostics-capture-link", "diag.wizard");
  const tools = TOOLS.slice(1).map((mode) => toolCard(mode, `diagnostics-tool-${mode}`, `diag.tool.${mode}`));
  const toolsId = uid("diag-tools");
  const gatewayId = uid("diag-gateway");
  const toolsHeading = h("h3", { id: toolsId, text: i18n.t("diag.tools") });
  const picture = createDevicePicture({ className: "diag-picture", testid: "diagnostics-picture" });
  const deviceNote = h("div", {});
  const tableArea = h("div", { class: "dps-area", "data-testid": "dps-area" });
  const backup = createBackupPanel(ctx);
  void backup.load();
  const el = h(
    "section",
    { class: "screen diagnostics-screen" },
    h("h1", { text: i18n.t("diag.title") }),
    h(
      "div",
      { class: "start-banner", "data-testid": "diagnostics-start" },
      icon("plus"),
      h(
        "div",
        { class: "start-banner-text" },
        h("strong", { text: i18n.t("diag.new_title") }),
        h("span", { text: i18n.t("diag.tool_desc.new_device") }),
      ),
      h("a", { class: "btn btn-primary", href: "#/new-device", "data-testid": "diagnostics-new-device" }, h("span", { text: i18n.t("diag.tool.new_device") })),
    ),
    h(
      "section",
      { class: "card diag-card", "aria-labelledby": gatewayId, "data-testid": "diagnostics-gateway" },
      h("h2", { id: gatewayId, text: i18n.t("diag.whole_gateway") }),
      h("p", { class: "section-lead", text: i18n.t("diag.gateway_lead") }),
      h(
        "div",
        { class: "gateway-tools" },
        h(
          "a",
          { class: "btn btn-small", href: "/api/v1/diagnostics/bundle", download: true, "data-testid": "diagnostics-bundle" },
          icon("download"),
          h("span", { text: i18n.t("diag.tool.bundle") }),
        ),
        h("span", { class: "field-hint", text: i18n.t("diag.bundle_hint") }),
      ),
      backup.el,
    ),
    h(
      "section",
      { class: "card diag-card", "aria-labelledby": pickerId, "data-testid": "diagnostics-device-card" },
      h("h2", { id: pickerId, text: i18n.t("diag.device") }),
      h("p", { class: "section-lead", text: i18n.t("diag.device_lead") }),
      picker,
      deviceNote,
      h(
        "nav",
        { class: "diag-tools", "aria-labelledby": toolsId, "data-testid": "diagnostics-tools" },
        h("div", { class: "diag-tools-head" }, picture.el, toolsHeading),
        h("p", { class: "section-lead", text: i18n.t("diag.tools_hint") }),
        h("div", { class: "tool-grid" }, health, wizard, ...tools),
      ),
      h("span", { class: "badge badge-muted" }, icon("eye"), h("span", { text: i18n.t("diag.read_only") })),
      tableArea,
    ),
  );
  /** @type {import("../types.js").Device[]} */
  let devices = [];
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
            meaning: row.function ? i18n.functionName(row.function) : i18n.t("diag.unknown"),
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
    drawPicker();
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

  /** The device tiles (a radio group: arrows move, Enter or Space choose) and the tools heading. */
  function drawPicker() {
    const current = devices.find((device) => device.id === selected);
    toolsHeading.textContent = current ? i18n.t("diag.tools_for", { name: current.name }) : i18n.t("diag.tools");
    picture.update(current);
    // The tiles are drawn again: keep the focus on the chosen one when it was inside.
    const hadFocus = picker.contains(document.activeElement);
    render(picker, () =>
      devices.map((device, index) => {
        const look = deviceTileLook(device);
        const chosen = device.id === selected;
        const tile = h(
          "button",
          {
            type: "button",
            class: "device-chip",
            role: "radio",
            "aria-checked": chosen ? "true" : "false",
            tabindex: chosen || (!current && index === 0) ? "0" : "-1",
            "data-testid": `diagnostics-device-${device.id}`,
            onclick: () => void choose(device.id),
          },
          h("span", { class: `conn-dot ${look.dot}`, "aria-hidden": "true" }),
          h("span", { class: "device-chip-name", text: device.name }),
          h("span", { class: "device-chip-state", text: i18n.t(look.key) }),
        );
        tile.addEventListener("keydown", (event) => {
          const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
          if (step === 0) {
            return;
          }
          event.preventDefault();
          const next = devices[(index + step + devices.length) % devices.length];
          void choose(next.id);
        });
        return tile;
      }),
    );
    if (hadFocus) {
      /** @type {HTMLElement | null} */ (picker.querySelector('[aria-checked="true"]'))?.focus();
    }
    render(deviceNote, () =>
      current?.diagnostic_only
        ? [
            h(
              "p",
              { class: "notice", "data-testid": "diagnostics-no-profile" },
              icon("info-circle"),
              h("span", { text: i18n.t("diag.no_profile_hint") }),
              h("a", { href: `#/new-device/${encodeURIComponent(current.id)}`, text: i18n.t("diag.continue_wizard") }),
            ),
          ]
        : [],
    );
  }

  return {
    el,
    title: i18n.t("diag.title"),
    update(state) {
      // The picture follows the power, which changes without a new list of devices.
      picture.update(state.devices.find((device) => device.id === selected));
      const signature = state.devices
        .map((device) => `${device.id}:${device.name}:${device.connection_state}:${device.diagnostic_only ? 1 : 0}`)
        .join("|");
      if (signature === devicesSignature) {
        return;
      }
      devicesSignature = signature;
      devices = state.devices;
      if (!state.devices.some((device) => device.id === selected)) {
        selected = state.devices[0]?.id ?? "";
      }
      if (selected && wizard.getAttribute("href") !== `#/diagnostics/${encodeURIComponent(selected)}/capture`) {
        void choose(selected);
      } else {
        drawPicker();
      }
    },
    focusTarget: () => /** @type {HTMLElement} */ (picker.querySelector('[aria-checked="true"]') ?? el.querySelector("h1")),
    destroy() {
      closeRaw?.();
    },
  };
}
