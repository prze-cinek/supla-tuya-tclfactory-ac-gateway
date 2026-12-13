// S3 DeviceDetailScreen (BR4.2-BR4.6, BR5.5): controls only for writable
// functions, read-only values with "niepotwierdzona", hidden ones left out.

import {
  accentFor,
  createCommandMessage,
  createCurrentTemperature,
  createReadOnlyValue,
  createSelector,
  createStatusBadge,
  createTemperatureControl,
  createToggleButton,
  valueLabel,
} from "../components/controls.js";
import { h, icon, timeText, toggleAttr } from "../components/dom.js";
import { configErrorText, lastReadAt } from "../components/tile.js";
import { controlsEnabled, findDevice, shownValue } from "../services/state.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {import("../types.js").Capability} Capability */
/** @typedef {{ el: HTMLElement, update: (state: AppState, device: Device, enabled: boolean) => void }} Part */

const SELECTOR_FIELDS = Object.freeze([
  { field: "mode", group: "mode", key: "field.mode" },
  { field: "fan_speed", group: "fan", key: "field.fan_speed" },
  { field: "swing", group: "swing", key: "field.swing" },
]);

/**
 * @param {Capability | undefined} cap
 * @returns {"writable" | "read_only" | "hidden"}
 */
export function accessOf(cap) {
  if (!cap || cap.access === "hidden") {
    return "hidden";
  }
  return cap.access === "writable" ? "writable" : "read_only";
}

/**
 * One function of the device: a control, a read-only value or nothing.
 * @param {AppContext} ctx
 * @param {Device} device
 * @param {string} field
 * @param {string} label
 * @param {string} group
 * @returns {Part | null}
 */
function createFieldPart(ctx, device, field, label, group) {
  const { i18n, commands } = ctx;
  const cap = device.capabilities[field];
  const access = accessOf(cap);
  if (access === "hidden") {
    return null;
  }
  const testid = `detail-${field.replace(/[^a-z0-9]+/gi, "-")}`;
  if (access === "read_only") {
    const part = createReadOnlyValue(i18n, label);
    part.el.dataset.testid = testid;
    return {
      el: part.el,
      update: (state, next) =>
        part.update(valueLabel(i18n, field, shownValue(state, next, field).value, { unit: state.prefs.unit })),
    };
  }
  if (cap?.type === "boolean") {
    const toggle = createToggleButton(i18n, {
      label,
      deviceName: device.name,
      testid,
      onToggle: (pressed) => void commands.sendNow(device.id, field, pressed),
    });
    return {
      el: toggle.el,
      update: (state, next, enabled) => {
        const shown = shownValue(state, next, field);
        toggle.update({
          pressed: shown.value === true,
          pending: shown.pending,
          disabled: !enabled,
          accent: accentFor(shownValue(state, next, "mode").value),
        });
      },
    };
  }
  const selector = createSelector(i18n, {
    label,
    group,
    testid,
    onSelect: (value) => void commands.sendNow(device.id, field, value),
  });
  return {
    el: selector.el,
    update: (state, next, enabled) => {
      const shown = shownValue(state, next, field);
      selector.update({
        values: next.capabilities[field]?.values ?? [],
        value: shown.value,
        pending: shown.pending,
        disabled: !enabled,
      });
    },
  };
}

/**
 * @param {AppContext} ctx
 * @param {Device} device
 * @returns {{ parts: Part[], left: HTMLElement[], right: HTMLElement[] }}
 */
function buildParts(ctx, device) {
  const { i18n, commands } = ctx;
  /** @type {Part[]} */
  const parts = [];
  /** @type {HTMLElement[]} */
  const left = [];
  /** @type {HTMLElement[]} */
  const right = [];
  const caps = device.capabilities;
  const targetAccess = accessOf(caps.target_temperature);
  if (targetAccess === "writable") {
    const control = createTemperatureControl(i18n, {
      deviceName: device.name,
      showSlider: true,
      testid: "detail",
      onStep: (value) => commands.queue(device.id, "target_temperature", value),
      onSlide: (value, dragging) =>
        dragging
          ? commands.hold(device.id, "target_temperature", value)
          : commands.queue(device.id, "target_temperature", value),
      onRelease: () => void commands.flush(device.id),
    });
    parts.push({
      el: control.el,
      update: (state, next, enabled) => {
        const shown = shownValue(state, next, "target_temperature");
        control.update({
          value: shown.value,
          pending: shown.pending,
          range: next.capabilities.target_temperature ?? {},
          unit: state.prefs.unit,
          disabled: !enabled,
        });
      },
    });
    left.push(control.el);
  } else {
    const part = createFieldPart(ctx, device, "target_temperature", i18n.t("temp.target"), "value");
    if (part) {
      parts.push(part);
      left.push(part.el);
    }
  }
  for (const item of [
    ...SELECTOR_FIELDS.slice(0, 1),
    { field: "power", group: "value", key: "field.power" },
    ...SELECTOR_FIELDS.slice(1),
  ]) {
    const part = createFieldPart(ctx, device, item.field, i18n.t(item.key), item.group);
    if (part) {
      parts.push(part);
      right.push(part.el);
    }
  }
  const features = Object.keys(caps).filter((name) => name.startsWith("features.")).sort();
  for (const field of features) {
    const name = field.slice("features.".length);
    const part = createFieldPart(ctx, device, field, i18n.value("feature", name), "value");
    if (part) {
      parts.push(part);
      right.push(part.el);
    }
  }
  return { parts, left, right };
}

/**
 * @param {AppContext} ctx
 * @param {string[]} params
 * @returns {Screen}
 */
export function createDeviceScreen(ctx, params) {
  const { i18n } = ctx;
  const deviceId = params[0] ?? "";
  const back = h(
    "a",
    {
      href: "#/",
      class: "back-link",
      "data-testid": "detail-back",
      onclick: () => ctx.memory.set("lastTile", deviceId),
    },
    icon("chevron-left"),
    h("span", { text: i18n.t("detail.back") }),
  );
  const title = h("h1", { tabindex: "-1", text: i18n.t("detail.title") });
  const badge = createStatusBadge(i18n);
  const missing = h(
    "div",
    { class: "empty-state", hidden: true, "data-testid": "detail-missing" },
    h("p", { text: i18n.t("detail.missing") }),
    h("a", { href: "#/", class: "btn", text: i18n.t("detail.back") }),
  );
  const current = createCurrentTemperature(i18n);
  const message = createCommandMessage();
  const configText = h("p");
  const configPanel = h("div", { class: "config-error", hidden: true }, icon("alert-triangle"), configText);
  const left = h("div", { class: "detail-col" }, current.el);
  const right = h("div", { class: "detail-col" });
  const lastChange = h("p", { class: "last-change", "data-testid": "detail-last-change" });
  const body = h("div", { class: "detail-body", hidden: true }, message.el, configPanel, h("div", { class: "detail-grid" }, left, right), lastChange);
  const el = h(
    "section",
    { class: "screen detail-screen", "data-testid": "device-detail" },
    back,
    h("div", { class: "detail-head" }, title, badge.el),
    missing,
    body,
  );
  /** @type {Part[]} */
  let parts = [];
  let built = "";

  /** @param {Device} device */
  function build(device) {
    const result = buildParts(ctx, device);
    parts = result.parts;
    left.replaceChildren(current.el, ...result.left);
    right.replaceChildren(...result.right);
  }

  /**
   * @param {Device} device
   * @returns {string}
   */
  function lastChangeText(device) {
    const time = timeText(device.last_change_at, i18n.lang, true);
    const source = i18n.value("source", device.last_change_source ?? "unknown");
    return time
      ? i18n.t("detail.last_change", { source, time })
      : i18n.t("detail.last_change_none");
  }

  return {
    el,
    title: i18n.t("detail.title"),
    update(state) {
      const device = findDevice(state, deviceId);
      toggleAttr(missing, "hidden", !(state.devicesLoaded && !device));
      toggleAttr(body, "hidden", !device);
      if (!device) {
        return;
      }
      title.textContent = device.name;
      document.title = `${device.name} - ${i18n.t("app.name")}`;
      const signature = JSON.stringify(device.capabilities);
      if (signature !== built) {
        build(device);
        built = signature;
      }
      badge.update(device.connection_state, lastReadAt(state, device.id));
      const hasCurrent = accessOf(device.capabilities.current_temperature) !== "hidden";
      current.update(hasCurrent ? shownValue(state, device, "current_temperature").value : null, state.prefs.unit);
      const stored = state.messages[device.id];
      message.update(stored ? i18n.t(stored.key, stored.params) : null);
      toggleAttr(configPanel, "hidden", !device.config_error);
      configText.textContent = device.config_error ? configErrorText(i18n, device.config_error) : "";
      const enabled = controlsEnabled(state, device);
      for (const part of parts) {
        part.update(state, device, enabled);
      }
      lastChange.textContent = lastChangeText(device);
    },
    focusTarget: () => back,
  };
}
