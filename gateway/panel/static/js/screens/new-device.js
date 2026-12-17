// S8 NewDeviceScreen: the guided path for an air conditioner without a profile.
//
// `#/new-device` finds devices on the LAN (UDP discovery) and adds one with
// the diagnostic profile (no SUPLA channels yet). `#/new-device/{id}` then
// shows, for that device: the connection, the known profiles that fit its raw
// DPS best (a hint only), the function checklist with links to the capture
// tools, saving a finished session as a profile on the volume, switching the
// device to a profile and an anonymised report to share. Nothing here writes
// a DP: writes stay in the capture wizard and follow the level 1-3 rule.

import { openConfirmDialog } from "../components/dialog.js";
import { h, icon, render, uid } from "../components/dom.js";
import { dataTable } from "../components/table.js";
import { segment } from "../services/api.js";
import { openAddDeviceWizard } from "./add-device.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/**
 * @typedef {{ address: string, protocol_version: string, product_key: string | null, device_id_hash: string, configured_device: string | null }} Found
 * @typedef {{ function: string, dps: string[], result: string, detail: string }} FunctionMatch
 * @typedef {{ profile_id: string, score: number, matched: number, different: number, missing: number, total: number, functions: FunctionMatch[], extra_dps: string[] }} Match
 * @typedef {{ function: string, status: string, confidence?: string, dps?: string[], capture_id?: string }} CheckRow
 * @typedef {{ capture_id: string, mode: string, status: string, complete: boolean }} Finished
 * @typedef {{ device_id: string, profile_id: string, diagnostic_only: boolean, origin: string, connection_state: string | null, protocol_version: string | null, dps: { dp: string, value: unknown }[], matches: Match[], checklist: CheckRow[], captures: Finished[] }} Onboarding
 */

export const DISCOVERY_SECONDS = 6;
export const DIAGNOSTIC_PROFILE = "diagnostic-only";
export const PROFILE_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9-]{1,63}$/;
/** Checklist status -> badge class and icon. */
const STATUS_LOOK = Object.freeze({
  confirmed: ["badge-ok", "circle-check"],
  seen: ["badge-info", "eye"],
  profile: ["badge-info", "info-circle"],
  likely: ["badge-muted", "info-circle"],
  unknown: ["badge-muted", "dots"],
});

/**
 * How far the wizard got: 1 add, 2 connect, 3 recognise, 4 check functions, 5 profile, 6 share.
 * @param {Onboarding | null} data
 * @returns {number}
 */
export function wizardStage(data) {
  if (!data) {
    return 1;
  }
  if (data.connection_state !== "online") {
    return 2;
  }
  if (!data.diagnostic_only) {
    return 6;
  }
  const known = data.checklist.filter((row) => row.status === "confirmed" || row.status === "seen").length;
  if (data.captures.some((item) => item.mode === "discover")) {
    return 5;
  }
  return known > 0 ? 4 : 3;
}

/**
 * A suggested id for the saved profile: lower-case letters, digits and '-'.
 * @param {string} deviceId
 * @returns {string}
 */
export function suggestProfileId(deviceId) {
  const base = deviceId.toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "");
  return `${base || "new"}-model`.slice(0, 64);
}

/**
 * The label of a profile function (`features.x` uses the label of `x`).
 * @param {import("../services/i18n.js").I18n} i18n
 * @param {string} name
 * @returns {string}
 */
export function functionLabel(i18n, name) {
  return i18n.value("function", name.replace(/^features\./, ""));
}

/**
 * @param {AppContext} ctx
 * @param {string[]} params
 * @returns {Screen}
 */
export function createNewDeviceScreen(ctx, params = []) {
  const { i18n } = ctx;
  const deviceId = params[0] ?? "";
  const area = h("div", { class: "new-device-body" });
  const heading = h("h1", { text: i18n.t("newdev.title") });
  const el = h(
    "section",
    { class: "screen new-device-screen", "data-testid": "new-device-screen" },
    h("a", { class: "back-link", href: "#/diagnostics" }, icon("chevron-left"), h("span", { text: i18n.t("newdev.back") })),
    heading,
    h("p", { class: "section-lead", text: i18n.t("newdev.lead") }),
    area,
  );
  /** @type {Found[] | null} */
  let found = null;
  let scanning = false;
  /** @type {string | null} */
  let message = null;
  /** @type {Onboarding | null} */
  let data = null;
  let loading = false;
  let profileId = suggestProfileId(deviceId);
  /** @type {AppState["devices"]} */
  let devices = [];
  let alive = true;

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
   * One numbered step card.
   * @param {number} n
   * @param {string} key
   * @param {number} stage
   * @param {(HTMLElement | null)[]} children
   */
  function card(n, key, stage, children) {
    const titleId = uid("newdev-step");
    const state = n < stage ? "done" : n === stage ? "current" : "next";
    return h(
      "section",
      { class: "card newdev-step", "data-state": state, "aria-labelledby": titleId, "data-testid": `newdev-step-${n}` },
      h(
        "h2",
        { id: titleId, class: "newdev-step-title" },
        h("span", { class: "newdev-step-number", "aria-hidden": "true", text: String(n) }),
        h("span", { text: i18n.t(`newdev.step.${key}`) }),
        n < stage ? h("span", { class: "sr-only", text: i18n.t("newdev.done") }) : null,
        n < stage ? icon("circle-check") : null,
      ),
      ...children,
    );
  }

  /** @param {{ address?: string, protocol_version?: string }} [prefill] */
  async function openAdd(prefill) {
    const [profiles, reserved] = await Promise.all([ctx.api.get("/profiles"), ctx.api.get("/channel-reservations")]);
    /** @type {{ profile_id: string, diagnostic_only?: boolean }[]} */
    const list = profiles.ok && Array.isArray(profiles.data) ? profiles.data : [];
    /** @type {{ device_id: string, active?: boolean }[]} */
    const reservations = reserved.ok && Array.isArray(reserved.data) ? reserved.data : [];
    const ids = list.map((item) => item.profile_id);
    openAddDeviceWizard(ctx, {
      profiles: [DIAGNOSTIC_PROFILE, ...ids.filter((id) => id !== DIAGNOSTIC_PROFILE)],
      activeIds: devices.map((device) => device.id),
      reservedIds: reservations.filter((item) => !item.active).map((item) => item.device_id),
      prefill: { ...prefill, profile_id: DIAGNOSTIC_PROFILE },
      onSaved: (id) => ctx.navigate(`#/new-device/${encodeURIComponent(id)}`),
    });
  }

  async function scan() {
    scanning = true;
    message = null;
    draw();
    ctx.announce(i18n.t("newdev.scanning", { s: DISCOVERY_SECONDS }));
    const result = await ctx.api.post("/discovery", { timeout_s: DISCOVERY_SECONDS });
    if (!alive) {
      return;
    }
    scanning = false;
    /** @type {Found[]} */
    const list = result.ok && Array.isArray(result.data?.devices) ? result.data.devices : [];
    found = list;
    message = result.ok ? null : i18n.error(result.code);
    draw();
    ctx.announce(result.ok ? i18n.t("newdev.found", { n: list.length }) : String(message));
  }

  async function load() {
    loading = true;
    draw();
    const result = await ctx.api.get(`/diagnostics/${segment(deviceId)}/onboarding`);
    if (!alive) {
      return;
    }
    loading = false;
    data = result.ok ? result.data : null;
    message = result.ok ? null : i18n.error(result.code);
    draw();
  }

  /** @param {string} target */
  function switchTo(target) {
    openConfirmDialog(i18n, {
      title: i18n.t("newdev.switch_title", { profile: target }),
      body: [i18n.t("newdev.switch_body")],
      confirmLabel: i18n.t("newdev.switch"),
      testid: "newdev-switch-dialog",
      onConfirm: async () => {
        const result = await ctx.api.post(`/devices/${segment(deviceId)}/profile`, { profile_id: target });
        if (!result.ok) {
          return i18n.error(result.code);
        }
        ctx.announce(i18n.t("newdev.switched", { profile: target }));
        void load();
        return null;
      },
    });
  }

  /** @param {string} captureId */
  async function saveProfile(captureId) {
    if (!PROFILE_ID_PATTERN.test(profileId)) {
      message = i18n.t("newdev.profile_id_invalid");
      draw();
      return;
    }
    const result = await ctx.api.post(`/diagnostics/capture/${segment(captureId)}/profile`, { profile_id: profileId });
    if (result.ok) {
      ctx.announce(i18n.t("newdev.profile_saved", { profile: profileId }));
      if (data?.origin === "panel") {
        switchTo(profileId);
      } else {
        message = i18n.t("newdev.profile_saved_yaml", { profile: profileId });
        draw();
      }
      return;
    }
    message =
      result.code === "conflict_active_id"
        ? i18n.t("newdev.profile_exists", { profile: profileId })
        : result.code === "validation_error"
          ? i18n.t("newdev.profile_rejected")
          : i18n.error(result.code);
    draw();
  }

  /** The step "find and add": discovery results and manual add. */
  function findCard() {
    const rows = (found ?? []).map((item) => {
      const known = item.configured_device;
      return {
        address: item.address,
        protocol: item.protocol_version,
        state: known ? i18n.t("newdev.configured", { id: known }) : i18n.t("newdev.not_configured"),
        action: known
          ? h("a", { class: "btn btn-small", href: `#/new-device/${encodeURIComponent(known)}`, text: i18n.t("newdev.open") })
          : button(i18n.t("newdev.add_this"), () => void openAdd({ address: item.address, protocol_version: item.protocol_version }), {
              testid: `newdev-add-${item.address}`,
              iconName: "plus",
            }),
      };
    });
    return card(1, "find", 1, [
      h("p", { text: i18n.t("newdev.find_hint") }),
      h(
        "div",
        { class: "toolbar" },
        button(i18n.t(scanning ? "newdev.scanning_short" : "newdev.scan", { s: DISCOVERY_SECONDS }), () => void scan(), {
          testid: "newdev-scan",
          primary: true,
          disabled: scanning,
          iconName: scanning ? "loader-2" : "refresh",
        }),
        button(i18n.t("newdev.add_manual"), () => void openAdd(), { testid: "newdev-add-manual", iconName: "plus" }),
      ),
      found === null
        ? null
        : dataTable({
            caption: i18n.t("newdev.found_caption"),
            testid: "newdev-found",
            emptyText: i18n.t("newdev.none_found"),
            columns: [
              { key: "address", label: i18n.t("newdev.col_address") },
              { key: "protocol", label: i18n.t("newdev.col_protocol") },
              { key: "state", label: i18n.t("newdev.col_state") },
              { key: "action", label: i18n.t("newdev.col_action") },
            ],
            rows,
          }),
    ]);
  }

  /** The list of devices that still run the diagnostic profile (to continue). */
  function pendingCard() {
    const pending = devices.filter((device) => device.diagnostic_only);
    if (pending.length === 0) {
      return null;
    }
    return h(
      "section",
      { class: "card", "data-testid": "newdev-pending" },
      h("h2", { text: i18n.t("newdev.pending") }),
      h(
        "ul",
        { class: "plain-list" },
        ...pending.map((device) =>
          h("li", {}, h("a", { href: `#/new-device/${encodeURIComponent(device.id)}`, text: device.name })),
        ),
      ),
    );
  }

  /**
   * @param {Onboarding} info
   * @param {number} stage
   */
  function connectionCard(info, stage) {
    const online = info.connection_state === "online";
    return card(2, "connect", stage, [
      h(
        "p",
        { class: online ? "notice notice-ok" : "notice", role: "status", "data-testid": "newdev-connection" },
        icon(online ? "circle-check" : "alert-triangle"),
        h("span", {
          text: online
            ? i18n.t("newdev.online", { version: info.protocol_version ?? "-", count: info.dps.length })
            : i18n.t("newdev.offline", { state: i18n.value("conn", info.connection_state ?? "-") }),
        }),
      ),
      online ? null : h("p", { class: "field-hint", text: i18n.t("newdev.offline_hint") }),
      online ? null : button(i18n.t("newdev.refresh"), () => void load(), { testid: "newdev-refresh", iconName: "refresh" }),
    ]);
  }

  /**
   * @param {Onboarding} info
   * @param {number} stage
   */
  function matchCard(info, stage) {
    const items = info.matches.filter((item) => item.total > 0);
    return card(3, "recognise", stage, [
      h("p", { text: i18n.t("newdev.match_hint") }),
      items.length === 0
        ? h("p", { class: "field-hint", text: i18n.t("newdev.no_match") })
        : h(
            "ul",
            { class: "match-list", "data-testid": "newdev-matches" },
            ...items.map((item) => {
              const percent = Math.round(item.score * 100);
              const off = item.functions.filter((fn) => fn.result !== "match");
              return h(
                "li",
                { class: "match-item" },
                h(
                  "div",
                  { class: "match-head" },
                  h("strong", { text: item.profile_id }),
                  h("span", { text: i18n.t("newdev.match_score", { matched: item.matched, total: item.total, percent }) }),
                ),
                h("progress", { max: String(item.total), value: String(item.matched), "aria-label": i18n.t("newdev.match_bar", { profile: item.profile_id }) }),
                off.length > 0
                  ? h(
                      "p",
                      { class: "field-hint" },
                      i18n.t("newdev.match_off", {
                        list: off.map((fn) => `${functionLabel(i18n, fn.function)} (DP ${fn.dps.join("+")}: ${i18n.t(`newdev.result.${fn.result}`)})`).join(", "),
                      }),
                    )
                  : null,
                item.extra_dps.length > 0
                  ? h("p", { class: "field-hint", text: i18n.t("newdev.match_extra", { list: item.extra_dps.join(", ") }) })
                  : null,
                info.diagnostic_only && info.origin === "panel" && item.matched > 0
                  ? button(i18n.t("newdev.use_profile", { profile: item.profile_id }), () => switchTo(item.profile_id), {
                      testid: `newdev-use-${item.profile_id}`,
                    })
                  : null,
              );
            }),
          ),
      info.diagnostic_only && info.origin !== "panel"
        ? h("p", { class: "field-hint", "data-testid": "newdev-yaml-hint", text: i18n.t("newdev.yaml_hint") })
        : null,
      h("p", { class: "notice" }, icon("info-circle"), h("span", { text: i18n.t("newdev.match_warning") })),
    ]);
  }

  /**
   * @param {Onboarding} info
   * @param {number} stage
   */
  function checklistCard(info, stage) {
    const base = `#/diagnostics/${encodeURIComponent(info.device_id)}/capture`;
    return card(4, "functions", stage, [
      h("p", { text: i18n.t("newdev.functions_hint") }),
      h(
        "ul",
        { class: "check-list", "data-testid": "newdev-checklist" },
        ...info.checklist.map((row) => {
          const [badge, iconName] = STATUS_LOOK[/** @type {keyof typeof STATUS_LOOK} */ (row.status)] ?? STATUS_LOOK.unknown;
          return h(
            "li",
            { class: "check-item", "data-status": row.status },
            h("span", { class: "check-name", text: functionLabel(i18n, row.function) }),
            h("span", { class: `badge ${badge}` }, icon(iconName), h("span", { text: i18n.t(`newdev.status.${row.status}`) })),
            h("span", { class: "check-dps", text: row.dps?.length ? `DP ${row.dps.join("+")}` : "" }),
          );
        }),
      ),
      h(
        "div",
        { class: "toolbar" },
        h("a", { class: "btn btn-primary", href: base, "data-testid": "newdev-discover" }, icon("stethoscope"), h("span", { text: i18n.t("newdev.run_discover") })),
        info.diagnostic_only
          ? null
          : h("a", { class: "btn", href: `${base}/verify_write`, "data-testid": "newdev-verify-write" }, icon("refresh"), h("span", { text: i18n.t("newdev.run_verify_write") })),
      ),
    ]);
  }

  /**
   * @param {Onboarding} info
   * @param {number} stage
   */
  function profileCard(info, stage) {
    const sessions = info.captures.filter((item) => item.mode === "discover");
    const inputId = uid("newdev-profile-id");
    const input = h("input", {
      id: inputId,
      class: "input",
      value: profileId,
      spellcheck: "false",
      autocomplete: "off",
      "data-testid": "newdev-profile-id",
    });
    input.addEventListener("input", () => {
      profileId = input.value.trim();
    });
    const latest = sessions[0];
    return card(5, "profile", stage, [
      h("p", { text: i18n.t(info.diagnostic_only ? "newdev.profile_hint" : "newdev.profile_active", { profile: info.profile_id }) }),
      info.diagnostic_only && latest
        ? h(
            "div",
            { class: "form-field" },
            h("label", { for: inputId, class: "field-label", text: i18n.t("newdev.profile_id") }),
            input,
            h("p", { class: "field-hint", text: i18n.t("newdev.profile_id_hint") }),
          )
        : null,
      info.diagnostic_only && latest
        ? h(
            "div",
            { class: "toolbar" },
            h(
              "a",
              { class: "btn", href: `/api/v1/diagnostics/capture/${segment(latest.capture_id)}/proposal?format=yaml`, download: true, "data-testid": "newdev-proposal" },
              icon("download"),
              h("span", { text: i18n.t("newdev.proposal") }),
            ),
            button(i18n.t("newdev.save_profile"), () => void saveProfile(latest.capture_id), { testid: "newdev-save-profile", primary: true }),
          )
        : null,
      info.diagnostic_only && !latest ? h("p", { class: "field-hint", text: i18n.t("newdev.profile_needs_capture") }) : null,
    ]);
  }

  /**
   * @param {Onboarding} info
   * @param {number} stage
   */
  function shareCard(info, stage) {
    return card(6, "share", stage, [
      h("p", { text: i18n.t("newdev.share_hint") }),
      h(
        "a",
        { class: "btn", href: `/api/v1/diagnostics/${segment(info.device_id)}/report`, download: true, "data-testid": "newdev-report" },
        icon("download"),
        h("span", { text: i18n.t("newdev.report") }),
      ),
    ]);
  }

  /** @param {Onboarding} info */
  function dpsDetails(info) {
    return h(
      "details",
      { class: "card" },
      h("summary", { text: i18n.t("newdev.raw", { n: info.dps.length }) }),
      dataTable({
        caption: i18n.t("diag.caption"),
        testid: "newdev-dps",
        emptyText: i18n.t("diag.empty"),
        columns: [
          { key: "dp", label: "DP" },
          { key: "value", label: i18n.t("diag.col_value") },
        ],
        rows: info.dps.map((row) => ({ dp: row.dp, value: JSON.stringify(row.value) })),
      }),
    );
  }

  function draw() {
    render(area, () => {
      const note = message ? h("p", { class: "cmd-message", role: "alert", text: message }) : null;
      if (!deviceId) {
        return [note, findCard(), pendingCard()];
      }
      if (!data) {
        return [note, loading ? h("p", { class: "loading" }, icon("loader-2"), h("span", { text: i18n.t("newdev.loading") })) : null];
      }
      const stage = wizardStage(data);
      return [
        note,
        h("p", { class: "step-counter", "data-testid": "newdev-stage", text: i18n.t("newdev.stage", { n: stage }) }),
        card(1, "find", stage, [h("p", { text: i18n.t("newdev.added", { id: data.device_id, profile: data.profile_id }) })]),
        connectionCard(data, stage),
        matchCard(data, stage),
        checklistCard(data, stage),
        profileCard(data, stage),
        shareCard(data, stage),
        dpsDetails(data),
      ];
    });
  }

  if (deviceId) {
    heading.textContent = i18n.t("newdev.title_device", { id: deviceId });
    void load();
  } else {
    draw();
  }

  return {
    el,
    title: i18n.t("newdev.title"),
    update(state) {
      devices = state.devices;
      if (!deviceId) {
        draw();
      }
    },
    focusTarget: () => heading,
    destroy() {
      alive = false;
    },
  };
}
