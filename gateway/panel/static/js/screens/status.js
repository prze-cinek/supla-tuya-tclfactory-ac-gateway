// S4 StatusScreen (BR8.5, BR1.2, BR2.6, BR6.6): panel security, SUPLA Cloud,
// devices with notes, recent errors. GET /status on entry and every 30 s.

import { dayTimeText, h, icon, render, timeText } from "../components/dom.js";
import { warningText } from "../components/shell.js";
import { dataTable } from "../components/table.js";
import { segment } from "../services/api.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Status} Status */
/** @typedef {import("../types.js").DeviceStatus} DeviceStatus */

export const STATUS_REFRESH_MS = 30_000;

/**
 * @param {AppContext} ctx
 * @param {AppState} state
 */
function securityCard(ctx, state) {
  const { i18n } = ctx;
  const https = globalThis.location?.protocol === "https:";
  const warnings = state.warnings.map((code) => {
    const hint =
      code === "password_short"
        ? h("a", { href: "#/help/password", text: i18n.t("banner.how_to_password") })
        : code === "tls_fallback_http"
          ? h("span", { text: i18n.t("status.tls_hint") })
          : null;
    return h("li", {}, icon("alert-triangle"), h("span", { text: warningText(i18n, code) }), " ", hint);
  });
  return h(
    "section",
    { class: "card", "data-testid": "panel-security-card", "aria-labelledby": "status-security-title" },
    h("h2", { id: "status-security-title", text: i18n.t("status.security_title") }),
    h("p", { text: i18n.t(`status.mode_${state.mode === "open" ? "open" : "protected"}`) }),
    h("p", { text: i18n.t(https ? "status.encryption_https" : "status.encryption_http") }),
    warnings.length > 0 ? h("ul", { class: "warning-list" }, warnings) : null,
  );
}

/**
 * @param {AppContext} ctx
 * @param {Status} status
 */
function suplaCard(ctx, status) {
  const { i18n } = ctx;
  const supla = status.supla ?? {};
  const connected = supla.cloud_connection === "connected";
  const hint = supla.registration_hint;
  return h(
    "section",
    { class: "card", "data-testid": "supla-status-card", "aria-labelledby": "status-supla-title" },
    h("h2", { id: "status-supla-title", text: i18n.t("status.supla_title") }),
    h(
      "p",
      { class: "status-line", "data-state": connected ? "online" : "offline" },
      icon(connected ? "circle-check" : "wifi-off"),
      h("span", { text: i18n.t(connected ? "status.supla_connected" : "status.supla_disconnected") }),
    ),
    supla.registration ? h("p", { text: i18n.t("status.registration", { value: i18n.value("registration", supla.registration) }) }) : null,
    supla.last_error ? h("p", { text: i18n.t("status.last_error", { value: supla.last_error }) }) : null,
    hint
      ? h(
          "div",
          { class: "banner banner-danger", "data-testid": "registration-banner" },
          icon("alert-triangle"),
          h("p", { text: i18n.value("registration_hint", hint) }),
          h("a", { href: "#/help/supla-reregister", class: "banner-link", text: i18n.t("status.how_to") }),
        )
      : null,
  );
}

/**
 * The version that runs and whether a newer one is published. Information
 * only: the new image is started on the computer of the gateway.
 * @param {AppContext} ctx
 * @param {Status} status
 */
function versionCard(ctx, status) {
  const { i18n } = ctx;
  const update = status.update;
  const available = update?.state === "available";
  const checked = dayTimeText(update?.checked_at, i18n.lang);
  return h(
    "section",
    { class: "card", "data-testid": "version-card", "aria-labelledby": "status-version-title" },
    h("h2", { id: "status-version-title", text: i18n.t("status.version_title") }),
    h("p", { text: i18n.t("status.version", { version: status.version ?? "-" }) }),
    update
      ? h(
          "p",
          { class: "status-line", "data-state": update.state === "up_to_date" ? "online" : null, "data-testid": "update-state" },
          available
            ? h("span", { class: "badge badge-info", text: i18n.t("status.update_available", { version: update.latest ?? "" }) })
            : [
                icon(update.state === "up_to_date" ? "circle-check" : "info-circle"),
                h("span", { text: i18n.t(`status.update_${update.state}`) }),
              ],
        )
      : null,
    available
      ? h(
          "p",
          { class: "update-links" },
          h("a", { href: "#/help/update", text: i18n.t("status.update_how") }),
          h("a", {
            href: update.changelog_url,
            target: "_blank",
            rel: "noopener noreferrer",
            text: i18n.t("status.update_changes"),
          }),
        )
      : null,
    checked ? h("p", { class: "field-hint", text: i18n.t("status.update_checked", { time: checked }) }) : null,
  );
}

/**
 * @param {AppContext} ctx
 * @param {DeviceStatus} item
 * @returns {string}
 */
function notes(ctx, item) {
  const { i18n } = ctx;
  const parts = [];
  const retry = timeText(item.next_retry_at, i18n.lang, true);
  if (retry) {
    parts.push(i18n.t("status.retry_at", { time: retry }));
  }
  if (item.hint) {
    const known = item.hint.startsWith("transport hung")
      ? "hint.hung"
      : item.error_kind === "auth" || item.connection_state === "auth_error"
        ? "hint.auth"
        : null;
    parts.push(known ? i18n.t(known) : item.hint);
  }
  if (item.validation_error) {
    parts.push(item.validation_error);
  }
  return parts.join("; ");
}

/**
 * @param {AppContext} ctx
 * @param {AppState} state
 * @param {Status} status
 * @param {(text: string) => void} report
 */
function deviceTable(ctx, state, status, report) {
  const { i18n } = ctx;
  const devices = status.devices ?? [];
  const canReset = state.mode === "protected" && state.loggedIn;
  return dataTable({
    caption: i18n.t("status.devices_caption"),
    testid: "device-status-table",
    emptyText: i18n.t("tiles.empty"),
    columns: [
      { key: "name", label: i18n.t("status.col_device") },
      { key: "state", label: i18n.t("status.col_state") },
      { key: "protocol", label: i18n.t("status.col_protocol") },
      { key: "read", label: i18n.t("status.col_last_read") },
      { key: "notes", label: i18n.t("status.col_notes") },
    ],
    rowKey: (index) => devices[index].device_id,
    rows: devices.map((item) => ({
      name: item.name,
      state: i18n.value("conn", item.connection_state),
      protocol: item.protocol_version ?? "-",
      read: timeText(item.last_read_at, i18n.lang, true) ?? "-",
      notes: [
        notes(ctx, item),
        canReset
          ? h(
              "button",
              {
                type: "button",
                class: "btn btn-small",
                "data-key": `reset-${item.device_id}`,
                "data-testid": "status-reset-button",
                onclick: async () => {
                  const result = await ctx.api.post(`/devices/${segment(item.device_id)}/reset`);
                  report(
                    result.ok
                      ? i18n.t("status.reset_done", { name: item.name })
                      : `${item.name}: ${i18n.error(result.code)}`,
                  );
                },
              },
              icon("refresh"),
              h("span", { text: i18n.t("status.reset") }),
              h("span", { class: "sr-only", text: `: ${item.name}` }),
            )
          : null,
      ],
    })),
  });
}

/**
 * @param {AppContext} ctx
 * @param {Status} status
 */
function recentErrors(ctx, status) {
  const { i18n } = ctx;
  const errors = status.recent_errors ?? [];
  const names = new Map((status.devices ?? []).map((item) => [item.device_id, item.name]));
  return h(
    "section",
    { class: "card", "aria-labelledby": "status-errors-title", "data-testid": "recent-errors" },
    h("h2", { id: "status-errors-title", text: i18n.t("status.errors_title") }),
    errors.length === 0
      ? h("p", { text: i18n.t("status.no_errors") })
      : h(
          "ul",
          { class: "error-list" },
          errors
            .slice()
            .reverse()
            .map((error) =>
              h(
                "li",
                {},
                h("span", { class: "error-time", text: timeText(error.at, i18n.lang, true) ?? "" }),
                " ",
                h("span", { text: `${names.get(error.scope) ?? error.scope}: ${error.message}` }),
              ),
            ),
        ),
  );
}

/**
 * @param {AppContext} ctx
 * @returns {Screen}
 */
export function createStatusScreen(ctx) {
  const { i18n } = ctx;
  const heading = h("h1", { tabindex: "-1", text: i18n.t("status.title") });
  const result = h("p", { class: "cmd-message", hidden: true, "data-testid": "status-result" });
  const content = h("div", { class: "status-content" });
  const el = h("section", { class: "screen status-screen" }, heading, result, content);
  let signature = "";

  /** @param {string} text */
  function report(text) {
    result.textContent = text;
    result.hidden = false;
    ctx.announce(text);
  }

  let timer = ctx.timers.setTimeout(tick, 0);
  function tick() {
    void ctx.refreshStatus();
    timer = ctx.timers.setTimeout(tick, STATUS_REFRESH_MS);
  }

  return {
    el,
    title: i18n.t("status.title"),
    update(state) {
      const status = state.status;
      const next = JSON.stringify([status, state.warnings, state.mode, state.loggedIn]);
      if (next === signature) {
        return;
      }
      signature = next;
      render(content, () => [
        securityCard(ctx, state),
        status ? suplaCard(ctx, status) : null,
        status ? versionCard(ctx, status) : null,
        status
          ? h(
              "section",
              { class: "card", "aria-labelledby": "status-devices-title" },
              h("h2", { id: "status-devices-title", text: i18n.t("status.devices_title") }),
              deviceTable(ctx, state, status, report),
            )
          : h("p", { class: "loading", text: i18n.t("tiles.loading") }),
        status ? recentErrors(ctx, status) : null,
      ]);
    },
    focusTarget() {
      const row = content.querySelector("tbody th");
      if (row instanceof HTMLElement) {
        row.tabIndex = -1;
        return row;
      }
      return heading;
    },
    destroy() {
      ctx.timers.clearTimeout(timer);
    },
  };
}
