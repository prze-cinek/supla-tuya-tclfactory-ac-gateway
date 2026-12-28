// S9 DeviceHealthScreen: why something did not work on a configured device.
//
// `#/diagnostics/{id}/health` has four parts: the connection (call times,
// failures, reconnections, an availability bar of the chosen hours, a timed
// check and, for a panel device, a new local_key or address); the comparison
// of the device, the gateway and SUPLA (fields and channels side by side); and
// the journal of DP changes, state changes, commands and connection changes
// (filter, range, CSV). Nothing here writes a DP.

import { openConfirmDialog } from "../components/dialog.js";
import { h, icon, render, uid } from "../components/dom.js";
import { dataTable } from "../components/table.js";
import { segment } from "../services/api.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/**
 * @typedef {{ calls: number, connects: number, failures: Record<string, number>, last_ms: number | null, median_ms: number | null, max_ms: number | null, samples: number }} CallStats
 * @typedef {{ connection_state: string, protocol_version: string | null, last_read_at: string | null, error_kind: string | null, hint: string | null, calls: CallStats, hours: number, from: number, to: number, availability: [number, number, string][] | null, online_share: number | null, disconnects: number | null }} Quality
 * @typedef {{ field: string, device: unknown, desired: unknown, pending: unknown, published: unknown, status: string }} FieldRow
 * @typedef {{ number: number, role: string, status: string }} ChannelRow
 * @typedef {{ device: { connection_state: string, last_read_at: string | null, raw_read_at: string | null, dps: Record<string, unknown> | null }, fields: FieldRow[], supla: { cloud_connection: string | null, registration: string | null, bridge_connected: boolean, diagnostic_only: boolean, bridge_excluded: boolean, channels: ChannelRow[] } }} Comparison
 * @typedef {{ ts: number, kind: string, data: Record<string, any> }} JournalEvent
 */

export const QUALITY_HOURS = [1, 6, 24, 72, 168];
export const JOURNAL_HOURS = [1, 6, 24, 168];
export const JOURNAL_KINDS = ["command", "state", "dp", "connection", "room"];
const SVG_NS = "http://www.w3.org/2000/svg";
const BAR_WIDTH = 1000;
/** Status -> badge class and icon (comparison rows and channels). */
const LOOK = Object.freeze({
  ok: ["badge-ok", "circle-check"],
  pending: ["badge-info", "loader-2"],
  held: ["badge-info", "info-circle"],
  not_published: ["badge-warn", "alert-triangle"],
  differs: ["badge-warn", "alert-triangle"],
  missing: ["badge-danger", "alert-triangle"],
  conflict: ["badge-danger", "alert-triangle"],
  unknown: ["badge-muted", "dots"],
});

/**
 * A value for a table cell: `-` for none, JSON for everything else but text.
 * @param {unknown} value
 * @returns {string}
 */
export function shown(value) {
  if (value === null || value === undefined) {
    return "-";
  }
  return typeof value === "string" ? value : JSON.stringify(value);
}

/**
 * One line that says what a journal entry is about.
 * @param {import("../services/i18n.js").I18n} i18n
 * @param {JournalEvent} event
 * @returns {string}
 */
export function journalText(i18n, event) {
  const data = event.data ?? {};
  const pairs = (/** @type {Record<string, unknown>} */ values) =>
    Object.entries(values ?? {})
      .map(([name, value]) => `${name}=${shown(value)}`)
      .join(", ");
  if (event.kind === "command") {
    const status = i18n.value("health.command_status", data.status);
    return i18n.t("health.journal_command", {
      source: i18n.value("source", data.source),
      changes: pairs(data.changes),
      status,
      s: ((data.duration_ms ?? 0) / 1000).toFixed(1),
    });
  }
  if (event.kind === "state") {
    return i18n.t("health.journal_state", { source: i18n.value("source", data.source), changes: pairs(data.changed) });
  }
  if (event.kind === "dp") {
    return i18n.t("health.journal_dp", { changes: pairs(data.changed) });
  }
  if (event.kind === "room" && data.advice === "paused") {
    return i18n.t(`health.journal_room_paused_${data.reason}`);
  }
  if (event.kind === "room") {
    return i18n.t(`health.journal_room_${["heat", "cool"].includes(data.advice) ? data.advice : "wait"}`, {
      room: shown(data.temperature),
      unit: shown(data.unit_temperature),
      power: shown(data.power),
    });
  }
  const state = i18n.value("conn", data.state);
  return data.error_kind ? i18n.t("health.journal_connection_error", { state, kind: data.error_kind }) : state;
}

/**
 * Milliseconds as "420 ms" or "1.25 s" (or "-").
 * @param {number | null | undefined} ms
 * @returns {string}
 */
export function seconds(ms) {
  if (typeof ms !== "number") {
    return "-";
  }
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms < 10000 ? 2 : 1)} s`;
}

/**
 * @param {AppContext} ctx
 * @param {string[]} params
 * @returns {Screen}
 */
export function createDeviceHealthScreen(ctx, params = []) {
  const { i18n } = ctx;
  const deviceId = params[0] ?? "";
  const heading = h("h1", { text: i18n.t("health.title", { id: deviceId }) });
  const qualityArea = h("div", { "data-testid": "health-quality" });
  const comparisonArea = h("div", { "data-testid": "health-comparison" });
  const journalArea = h("div", { "data-testid": "health-journal" });
  const el = h(
    "section",
    { class: "screen device-health-screen", "data-testid": "device-health-screen" },
    h("a", { class: "back-link", href: "#/diagnostics" }, icon("chevron-left"), h("span", { text: i18n.t("newdev.back") })),
    heading,
    h("p", { class: "section-lead", text: i18n.t("health.lead") }),
    qualityArea,
    comparisonArea,
    journalArea,
  );
  let alive = true;
  let hours = 24;
  /** @type {Quality | null} */
  let quality = null;
  /** @type {Record<string, unknown> | null} */
  let check = null;
  let checking = false;
  /** @type {Comparison | null} */
  let comparison = null;
  let journalHours = 24;
  /** @type {Set<string>} */
  const kinds = new Set(JOURNAL_KINDS);
  /** @type {JournalEvent[] | null} */
  let events = null;
  let journalEnabled = true;
  let truncated = false;
  /** @type {Record<string, string | null>} */
  const messages = { quality: null, comparison: null, journal: null };
  let origin = "";

  /**
   * @param {string} text
   * @param {() => void} onClick
   * @param {{ testid: string, primary?: boolean, disabled?: boolean, iconName?: string }} options
   */
  const button = (text, onClick, options) =>
    h(
      "button",
      {
        type: "button",
        class: options.primary ? "btn btn-primary" : "btn",
        "data-testid": options.testid,
        disabled: options.disabled ?? false,
        onclick: onClick,
      },
      options.iconName ? icon(options.iconName) : null,
      h("span", { text }),
    );

  /**
   * A card with a heading.
   * @param {string} key
   * @param {(Node | null)[]} children
   */
  function card(key, children) {
    const titleId = uid("health");
    return h("section", { class: "card", "aria-labelledby": titleId }, h("h2", { id: titleId, text: i18n.t(key) }), ...children);
  }

  /** @param {string | null} text */
  const note = (text) => (text ? h("p", { class: "cmd-message", role: "alert", text }) : null);

  /** @param {string} status */
  function badge(status) {
    const [klass, iconName] = LOOK[/** @type {keyof typeof LOOK} */ (status)] ?? LOOK.unknown;
    return h("span", { class: `badge ${klass}` }, icon(iconName), h("span", { text: i18n.value("health.status", status) }));
  }

  /**
   * @param {string} key
   * @param {string} value
   */
  const stat = (key, value) => h("div", { class: "history-stat" }, h("span", { text: i18n.t(key) }), h("strong", { text: value }));

  // --- connection quality ------------------------------------------------------------------

  async function loadQuality() {
    const result = await ctx.api.get(`/devices/${segment(deviceId)}/quality?hours=${hours}`);
    if (!alive) {
      return;
    }
    quality = result.ok ? result.data : null;
    messages.quality = result.ok ? null : i18n.error(result.code);
    drawQuality();
  }

  async function runCheck() {
    checking = true;
    check = null;
    drawQuality();
    ctx.announce(i18n.t("health.checking"));
    const result = await ctx.api.post(`/devices/${segment(deviceId)}/check-connection`, {});
    if (!alive) {
      return;
    }
    checking = false;
    check = result.ok ? result.data : null;
    messages.quality = result.ok ? null : i18n.error(result.code);
    const text = check ? checkText(check) : String(messages.quality);
    ctx.announce(text);
    await loadQuality();
  }

  /** @param {Record<string, any>} data */
  function checkText(data) {
    const params = { s: seconds(data.duration_ms), n: data.dps_count ?? 0, kind: data.error_kind ?? "-" };
    return i18n.t(`health.check.${data.outcome}`, params);
  }

  function openUpdate() {
    /** @type {Record<string, string>} */
    const values = { local_key: "", device_id: "", address: "" };
    const inputs = Object.keys(values).map((name) => {
      const inputId = uid("health-field");
      const input = h("input", {
        id: inputId,
        class: "input",
        type: name === "local_key" ? "password" : "text",
        autocomplete: name === "local_key" ? "new-password" : "off",
        spellcheck: "false",
        "data-testid": `health-${name}`,
      });
      input.addEventListener("input", () => {
        values[name] = /** @type {HTMLInputElement} */ (input).value;
      });
      return h(
        "div",
        { class: "form-field" },
        h("label", { for: inputId, class: "field-label", text: i18n.t(`health.field.${name}`) }),
        input,
      );
    });
    openConfirmDialog(i18n, {
      title: i18n.t("health.update_title"),
      body: [i18n.t("health.update_body")],
      fields: inputs,
      primary: true,
      confirmLabel: i18n.t("health.update_save"),
      testid: "health-update-dialog",
      onConfirm: async () => {
        /** @type {Record<string, string>} */
        const body = {};
        for (const [name, value] of Object.entries(values)) {
          if (value.trim()) {
            body[name] = name === "local_key" ? value : value.trim();
          }
        }
        if (Object.keys(body).length === 0) {
          return i18n.t("health.update_empty");
        }
        const result = await ctx.api.post(`/devices/${segment(deviceId)}/connection`, body);
        if (!result.ok) {
          return i18n.error(result.code);
        }
        if (!result.data?.saved) {
          return i18n.t("health.update_probe_failed", { kind: result.data?.probe?.error_kind ?? "-" });
        }
        ctx.announce(i18n.t("health.updated"));
        void loadQuality();
        return null;
      },
    });
  }

  /** @param {Quality} data */
  function availabilityBar(data) {
    const stretches = data.availability ?? [];
    const span = Math.max(1, data.to - data.from);
    const svg = /** @type {SVGSVGElement} */ (document.createElementNS(SVG_NS, "svg"));
    svg.setAttribute("viewBox", `0 0 ${BAR_WIDTH} 24`);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("class", "availability-bar");
    svg.setAttribute("role", "img");
    const share = data.online_share === null ? "-" : `${Math.round(data.online_share * 1000) / 10}%`;
    svg.setAttribute("aria-label", i18n.t("health.availability_label", { share, h: data.hours }));
    svg.setAttribute("data-testid", "health-availability");
    const back = document.createElementNS(SVG_NS, "rect");
    for (const [name, value] of Object.entries({ x: 0, y: 0, width: BAR_WIDTH, height: 24, class: "avail-unknown" })) {
      back.setAttribute(name, String(value));
    }
    svg.append(back);
    for (const [start, end, state] of stretches) {
      const rect = document.createElementNS(SVG_NS, "rect");
      const x = ((start - data.from) / span) * BAR_WIDTH;
      const width = Math.max(1, ((end - start) / span) * BAR_WIDTH);
      const look = state === "online" ? "avail-online" : state === "offline" || state === "auth_error" ? "avail-offline" : "avail-other";
      for (const [name, value] of Object.entries({ x, y: 0, width, height: 24, class: look })) {
        rect.setAttribute(name, String(value));
      }
      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = `${i18n.value("conn", state)}: ${new Date(start).toLocaleString(i18n.lang)} - ${new Date(end).toLocaleString(i18n.lang)}`;
      rect.append(title);
      svg.append(rect);
    }
    return svg;
  }

  function drawQuality() {
    render(qualityArea, () => {
      const data = quality;
      const calls = data?.calls;
      const failures = calls ? Object.entries(calls.failures).map(([kind, n]) => `${kind}: ${n}`).join(", ") : "";
      const hoursId = uid("health-hours");
      const select = h(
        "select",
        { id: hoursId, class: "input", "data-testid": "health-hours" },
        ...QUALITY_HOURS.map((value) => h("option", { value: String(value), text: i18n.t("health.hours", { h: value }) })),
      );
      /** @type {HTMLSelectElement} */ (select).value = String(hours);
      select.addEventListener("change", () => {
        hours = Number(/** @type {HTMLSelectElement} */ (select).value);
        void loadQuality();
      });
      return [card("health.quality", [
        note(messages.quality),
        data
          ? h(
              "div",
              { class: "history-stats" },
              stat("health.state", i18n.value("conn", data.connection_state)),
              stat("health.protocol", data.protocol_version ?? "-"),
              stat("health.median", seconds(calls?.median_ms)),
              stat("health.max", seconds(calls?.max_ms)),
              stat("health.calls", String(calls?.calls ?? 0)),
              stat("health.connects", String(calls?.connects ?? 0)),
              stat("health.failures", failures || "0"),
              stat(
                "health.online_share",
                data.online_share === null ? "-" : `${Math.round(data.online_share * 1000) / 10}%`,
              ),
            )
          : null,
        data?.hint ? h("p", { class: "notice" }, icon("info-circle"), h("span", { text: data.hint })) : null,
        h(
          "div",
          { class: "toolbar" },
          h("label", { for: hoursId, class: "field-label", text: i18n.t("health.window") }),
          select,
        ),
        data && data.availability !== null ? availabilityBar(data) : h("p", { class: "field-hint", text: i18n.t("health.no_history") }),
        data && data.disconnects !== null
          ? h("p", { class: "field-hint", text: i18n.t("health.disconnects", { n: data.disconnects, h: data.hours }) })
          : null,
        h(
          "div",
          { class: "toolbar" },
          button(i18n.t(checking ? "health.checking" : "health.check"), () => void runCheck(), {
            testid: "health-check",
            primary: true,
            disabled: checking,
            iconName: checking ? "loader-2" : "stethoscope",
          }),
          origin === "panel"
            ? button(i18n.t("health.update"), openUpdate, { testid: "health-update", iconName: "lock" })
            : h("p", { class: "field-hint", text: i18n.t("health.update_yaml") }),
        ),
        check
          ? h(
              "p",
              { class: check.ok ? "notice notice-ok" : "notice notice-danger", role: "status", "data-testid": "health-check-result" },
              icon(check.ok ? "circle-check" : "alert-triangle"),
              h("span", { text: checkText(check) }),
            )
          : null,
      ])];
    });
  }

  // --- comparison ----------------------------------------------------------------------------

  async function loadComparison() {
    const result = await ctx.api.get(`/devices/${segment(deviceId)}/comparison`);
    if (!alive) {
      return;
    }
    comparison = result.ok ? result.data : null;
    messages.comparison = result.ok ? null : i18n.error(result.code);
    drawComparison();
  }

  function drawComparison() {
    render(comparisonArea, () => {
      const data = comparison;
      const supla = data?.supla;
      const problems = (data?.fields ?? []).filter((row) => row.status !== "ok").length +
        (supla?.channels ?? []).filter((row) => row.status !== "ok").length;
      return [card("health.comparison", [
        h("p", { class: "section-lead", text: i18n.t("health.comparison_lead") }),
        note(messages.comparison),
        data
          ? h(
              "p",
              { class: problems ? "notice" : "notice notice-ok", role: "status", "data-testid": "health-comparison-summary" },
              icon(problems ? "alert-triangle" : "circle-check"),
              h("span", { text: problems ? i18n.t("health.differences", { n: problems }) : i18n.t("health.no_differences") }),
            )
          : null,
        data
          ? dataTable({
              caption: i18n.t("health.fields_caption"),
              testid: "health-fields",
              emptyText: i18n.t("health.no_fields"),
              columns: [
                { key: "field", label: i18n.t("health.col_field") },
                { key: "device", label: i18n.t("health.col_device") },
                { key: "wanted", label: i18n.t("health.col_wanted") },
                { key: "supla", label: i18n.t("health.col_supla") },
                { key: "status", label: i18n.t("health.col_status") },
              ],
              rows: data.fields.map((row) => ({
                field: i18n.functionName(row.field),
                device: shown(row.device),
                wanted: shown(row.pending ?? row.desired),
                supla: shown(row.published),
                status: badge(row.status),
              })),
            })
          : null,
        supla
          ? h(
              "div",
              { class: "history-stats" },
              stat("health.cloud", i18n.value("health.cloud_state", supla.cloud_connection ?? "unknown")),
              stat("health.registration", i18n.value("registration", supla.registration ?? "pending")),
              stat("health.bridge", i18n.t(supla.bridge_connected ? "health.yes" : "health.no")),
            )
          : null,
        supla && (supla.diagnostic_only || supla.bridge_excluded)
          ? h("p", { class: "notice" }, icon("info-circle"), h("span", { text: i18n.t(supla.diagnostic_only ? "health.no_channels_diagnostic" : "health.no_channels_budget") }))
          : null,
        supla && supla.channels.length > 0
          ? dataTable({
              caption: i18n.t("health.channels_caption"),
              testid: "health-channels",
              emptyText: "",
              columns: [
                { key: "number", label: i18n.t("health.col_channel") },
                { key: "role", label: i18n.t("health.col_role") },
                { key: "status", label: i18n.t("health.col_status") },
              ],
              rows: supla.channels.map((row) => ({
                number: String(row.number),
                role: ["hvac", "thermometer"].includes(row.role)
                  ? i18n.t(`health.role.${row.role}`)
                  : i18n.functionName(row.role),
                status: badge(row.status),
              })),
            })
          : null,
        supla && supla.channels.some((row) => row.status === "missing")
          ? h("p", { class: "field-hint", text: i18n.t("health.missing_hint") })
          : null,
        h("div", { class: "toolbar" }, button(i18n.t("health.refresh"), () => void loadComparison(), { testid: "health-comparison-refresh", iconName: "refresh" })),
      ])];
    });
  }

  // --- journal -------------------------------------------------------------------------------

  function journalQuery() {
    const to = Math.floor(ctx.timers.now() / 1000);
    const from = to - journalHours * 3600;
    return `from=${from}&to=${to}&kinds=${[...kinds].join(",")}`;
  }

  async function loadJournal() {
    if (kinds.size === 0) {
      events = [];
      drawJournal();
      return;
    }
    const result = await ctx.api.get(`/devices/${segment(deviceId)}/journal?${journalQuery()}`);
    if (!alive) {
      return;
    }
    events = result.ok && Array.isArray(result.data?.events) ? result.data.events : [];
    journalEnabled = result.ok ? Boolean(result.data?.enabled) : true;
    truncated = result.ok && Boolean(result.data?.truncated);
    messages.journal = result.ok ? null : i18n.error(result.code);
    drawJournal();
  }

  function drawJournal() {
    render(journalArea, () => {
      const rangeId = uid("health-range");
      const range = h(
        "select",
        { id: rangeId, class: "input", "data-testid": "health-journal-range" },
        ...JOURNAL_HOURS.map((value) => h("option", { value: String(value), text: i18n.t("health.hours", { h: value }) })),
      );
      /** @type {HTMLSelectElement} */ (range).value = String(journalHours);
      range.addEventListener("change", () => {
        journalHours = Number(/** @type {HTMLSelectElement} */ (range).value);
        void loadJournal();
      });
      const filters = JOURNAL_KINDS.map((kind) => {
        const box = h("input", { type: "checkbox", checked: kinds.has(kind), "data-testid": `health-kind-${kind}` });
        box.addEventListener("change", () => {
          if (/** @type {HTMLInputElement} */ (box).checked) {
            kinds.add(kind);
          } else {
            kinds.delete(kind);
          }
          void loadJournal();
        });
        return h("label", { class: "checkbox" }, box, h("span", { text: i18n.t(`health.kind.${kind}`) }));
      });
      return [card("health.journal", [
        h("p", { class: "section-lead", text: i18n.t("health.journal_lead") }),
        note(messages.journal),
        journalEnabled ? null : h("p", { class: "notice" }, icon("info-circle"), h("span", { text: i18n.t("health.no_history") })),
        h(
          "div",
          { class: "toolbar" },
          h("label", { for: rangeId, class: "field-label", text: i18n.t("health.window") }),
          range,
          button(i18n.t("health.refresh"), () => void loadJournal(), { testid: "health-journal-refresh", iconName: "refresh" }),
          h(
            "a",
            { class: "btn", href: `/api/v1/devices/${segment(deviceId)}/journal/export?${journalQuery()}`, download: true, "data-testid": "health-journal-export" },
            icon("download"),
            h("span", { text: i18n.t("health.export") }),
          ),
        ),
        h("fieldset", { class: "journal-filters" }, h("legend", { text: i18n.t("health.kinds") }), ...filters),
        truncated ? h("p", { class: "field-hint", text: i18n.t("health.truncated") }) : null,
        events === null
          ? h("p", { class: "loading" }, icon("loader-2"), h("span", { text: i18n.t("newdev.loading") }))
          : dataTable({
              caption: i18n.t("health.journal_caption"),
              testid: "health-journal-table",
              emptyText: i18n.t("health.journal_empty"),
              columns: [
                { key: "time", label: i18n.t("health.col_time") },
                { key: "kind", label: i18n.t("health.col_kind") },
                { key: "what", label: i18n.t("health.col_what") },
              ],
              rows: events.map((event) => ({
                time: new Date(event.ts).toLocaleString(i18n.lang, { dateStyle: "short", timeStyle: "medium" }),
                kind: i18n.t(`health.kind.${event.kind}`),
                what: journalText(i18n, event),
              })),
            }),
      ])];
    });
  }

  drawQuality();
  drawComparison();
  drawJournal();
  void loadQuality();
  void loadComparison();
  void loadJournal();

  return {
    el,
    title: i18n.t("health.title", { id: deviceId }),
    update(state) {
      const device = state.devices.find((item) => item.id === deviceId);
      const next = device?.origin ?? "";
      if (next !== origin) {
        origin = next;
        drawQuality();
      }
    },
    focusTarget: () => heading,
    destroy() {
      alive = false;
    },
  };
}
