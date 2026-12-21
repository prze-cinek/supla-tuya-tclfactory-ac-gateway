// S3 DeviceDetailScreen (BR4.2-BR4.6, BR5.5): controls only for writable
// functions, read-only values with "niepotwierdzona", hidden ones left out.
// Layout: a main card (room temperature, mode, target temperature, the
// round power button), a card "Ustawienia" with the selectors, a card
// "Funkcje" with the feature switches and the read-only values, and the card
// with the history of temperature and humidity (zoomable chart, CSV export)
// and the card of the SUPLA weekly schedule (read only).

import { createDpChangeNotice } from "../components/dp-change.js";
import { createDevicePicture } from "../components/picture.js";
import {
  accentFor,
  createCommandMessage,
  createCurrentTemperature,
  createReadOnlyValue,
  createSelector,
  createStatusBadge,
  createTemperatureControl,
  createToggleButton,
  MODE_ICONS,
  valueGroup,
  valueLabel,
} from "../components/controls.js";
import { h, icon, timeText, toggleAttr } from "../components/dom.js";
import { createHistoryCard } from "../components/history.js";
import { createScheduleCard } from "../components/schedule.js";
import { configErrorText, lastReadAt } from "../components/tile.js";
import { controlsEnabled, findDevice, shownValue } from "../services/state.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {import("../types.js").Capability} Capability */
/** @typedef {{ el: HTMLElement, update: (state: AppState, device: Device, enabled: boolean) => void }} Part */
/** @typedef {{ iconName?: string, round?: boolean, card?: boolean }} PartLook */

const SELECTOR_FIELDS = Object.freeze([
  { field: "mode", group: "mode", key: "field.mode", iconName: "air-conditioning" },
  { field: "fan_speed", group: "fan", key: "field.fan_speed", iconName: "propeller" },
  { field: "swing", group: "swing", key: "field.swing", iconName: "wind" },
]);

/** The icon of a feature (`features.<name>`); a feature without one gets "dots". */
export const FEATURE_ICONS = Object.freeze({
  eco: "activity",
  turbo: "wind",
  quiet: "moon",
  sleep: "moon",
  display: "eye",
  i_feel: "info-circle",
  fresh: "wind",
  fresh_fan: "propeller",
  humidity_current: "droplet",
  light: "sun",
  beep: "info-circle",
  health: "stethoscope",
  cleaning: "refresh",
  gentle_wind: "wind",
  anti_mould: "droplet",
  uv: "stethoscope",
  air_quality: "wind",
  pm25: "activity",
  eco_temperature: "activity",
  fault_code: "alert-triangle",
  filter_dirty: "alert-triangle",
  fresh_filter_dirty: "alert-triangle",
  outdoor_temperature: "sun",
  outdoor_fan_speed: "propeller",
  compressor_frequency: "activity",
});

/**
 * @param {string} name
 * @returns {string}
 */
export function featureIcon(name) {
  return FEATURE_ICONS[/** @type {keyof typeof FEATURE_ICONS} */ (name)] ?? "dots";
}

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
 * The order of the extras: switches first, then readings, then readings
 * that are not confirmed yet.
 * @param {Capability | undefined} cap
 * @returns {number}
 */
export function featureRank(cap) {
  if (accessOf(cap) === "writable") {
    return 0;
  }
  return cap?.unconfirmed === true ? 2 : 1;
}

/**
 * Whether an extra is a reading (the "Readings" card under the settings): a
 * read-only number or text, or any read-only value that is not confirmed
 * yet. A switch or the read-only state of a function (beep, sleep mode)
 * stays in the "Functions" card.
 * @param {Capability | undefined} cap
 * @returns {boolean}
 */
export function isReading(cap) {
  if (accessOf(cap) !== "read_only") {
    return false;
  }
  return cap?.unconfirmed === true || cap?.type === "integer" || cap?.type === "string";
}

/**
 * One function of the device: a control, a read-only value or nothing.
 * @param {AppContext} ctx
 * @param {Device} device
 * @param {string} field
 * @param {string} label
 * @param {string} group
 * @param {PartLook} [look]
 * @returns {Part | null}
 */
function createFieldPart(ctx, device, field, label, group, look = {}) {
  const { i18n, commands } = ctx;
  const cap = device.capabilities[field];
  const access = accessOf(cap);
  if (access === "hidden") {
    return null;
  }
  const testid = `detail-${field.replace(/[^a-z0-9]+/gi, "-")}`;
  if (access === "read_only") {
    const part = createReadOnlyValue(i18n, label, look.iconName, cap?.unconfirmed === true);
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
      iconName: look.iconName,
      round: look.round,
      card: look.card,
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
    iconName: look.iconName,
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
 * @returns {{ parts: Part[], left: HTMLElement[], power: HTMLElement[], settings: HTMLElement[], extras: HTMLElement[], readings: HTMLElement[] }}
 */
function buildParts(ctx, device) {
  const { i18n, commands } = ctx;
  /** @type {Part[]} */
  const parts = [];
  /** @type {HTMLElement[]} */
  const left = [];
  /** @type {HTMLElement[]} */
  const power = [];
  /** @type {HTMLElement[]} */
  const settings = [];
  /** @type {HTMLElement[]} */
  const extras = [];
  /** @type {HTMLElement[]} */
  const readings = [];
  /**
   * @param {Part | null} part
   * @param {HTMLElement[]} into
   */
  const add = (part, into) => {
    if (part) {
      parts.push(part);
      into.push(part.el);
    }
  };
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
    add(createFieldPart(ctx, device, "target_temperature", i18n.t("temp.target"), "value"), left);
  }
  add(
    createFieldPart(ctx, device, "power", i18n.t("field.power"), "value", { iconName: "power", round: true }),
    power,
  );
  for (const item of SELECTOR_FIELDS) {
    const into = accessOf(caps[item.field]) === "writable" ? settings : extras;
    add(createFieldPart(ctx, device, item.field, i18n.t(item.key), item.group, { iconName: item.iconName }), into);
  }
  const features = Object.keys(caps)
    .filter((name) => name.startsWith("features."))
    .sort((a, b) => featureRank(caps[a]) - featureRank(caps[b]) || a.localeCompare(b));
  for (const field of features) {
    const name = field.slice("features.".length);
    const cap = caps[field];
    const access = accessOf(cap);
    const isChoice = access === "writable" && cap?.type !== "boolean";
    add(
      createFieldPart(ctx, device, field, i18n.value("feature", name), valueGroup(field), {
        iconName: featureIcon(name),
        card: !isChoice,
      }),
      isChoice ? settings : isReading(cap) ? readings : extras,
    );
  }
  return { parts, left, power, settings, extras, readings };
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
  const picture = createDevicePicture({ className: "detail-picture", testid: "detail-picture" });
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
  const dpChange = createDpChangeNotice(ctx, deviceId);
  const modeIcon = h("span", { class: "mode-icon" });
  const modeText = h("span");
  const modePill = h("p", { class: "mode-pill", "data-testid": "detail-mode-pill" }, modeIcon, modeText);
  const now = h("div", { class: "hero-now" }, current.el, modePill);
  const target = h("div", { class: "hero-target" });
  const powerSlot = h("div", { class: "hero-power" });
  const hero = h("div", { class: "detail-hero", "data-testid": "detail-hero" }, now, target, powerSlot);
  // The picture is a card left of the main card; without one the main card is the whole row.
  const top = h("div", { class: "detail-top" }, picture.el, hero);
  const settingsTitle = h("h2", { class: "card-title", text: i18n.t("detail.settings") });
  const settings = h("div", { class: "detail-card detail-settings" }, settingsTitle);
  const extrasTitle = h("h2", { class: "card-title", text: i18n.t("detail.features") });
  const extrasList = h("div", { class: "feature-grid" });
  const extras = h("div", { class: "detail-card detail-extras" }, extrasTitle, extrasList);
  const readingsTitle = h("h2", { class: "card-title", text: i18n.t("detail.readings") });
  const readingsList = h("div", { class: "reading-grid" });
  const readings = h(
    "div",
    { class: "detail-card detail-readings", "data-testid": "detail-readings" },
    readingsTitle,
    readingsList,
  );
  const schedule = createScheduleCard(ctx, deviceId);
  const history = createHistoryCard(ctx, deviceId);
  const lastChange = h("span", { "data-testid": "detail-last-change" });
  const lastLine = h("p", { class: "last-change" }, icon("info-circle"), lastChange);
  const body = h(
    "div",
    { class: "detail-body", hidden: true },
    message.el,
    configPanel,
    dpChange.el,
    top,
    h("div", { class: "detail-grid" }, settings, extras),
    readings,
    history.el,
    schedule.el,
    lastLine,
  );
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
  let modeIconName = "";

  /** @param {Device} device */
  function build(device) {
    const result = buildParts(ctx, device);
    parts = result.parts;
    target.replaceChildren(...result.left);
    powerSlot.replaceChildren(...result.power);
    settings.replaceChildren(settingsTitle, ...result.settings);
    extrasList.replaceChildren(...result.extras);
    readingsList.replaceChildren(...result.readings);
    toggleAttr(readings, "hidden", result.readings.length === 0);
    toggleAttr(settings, "hidden", result.settings.length === 0);
    toggleAttr(extras, "hidden", result.extras.length === 0);
    toggleAttr(target, "hidden", result.left.length === 0);
    toggleAttr(powerSlot, "hidden", result.power.length === 0);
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
      picture.update(device);
      top.classList.toggle("has-picture", !picture.el.hidden);
      document.title = `${device.name} - ${i18n.t("app.name")}`;
      const signature = JSON.stringify(device.capabilities);
      if (signature !== built) {
        build(device);
        built = signature;
      }
      badge.update(device.connection_state, lastReadAt(state, device.id));
      const hasCurrent = accessOf(device.capabilities.current_temperature) !== "hidden";
      current.update(hasCurrent ? shownValue(state, device, "current_temperature").value : null, state.prefs.unit);
      const mode = shownValue(state, device, "mode");
      const hasMode = accessOf(device.capabilities.mode) !== "hidden" && mode.value !== undefined && mode.value !== null;
      toggleAttr(modePill, "hidden", !hasMode);
      const modeKey = String(mode.value);
      const nextIcon = modeKey in MODE_ICONS ? MODE_ICONS[/** @type {keyof typeof MODE_ICONS} */ (modeKey)] : "";
      if (nextIcon !== modeIconName) {
        modeIcon.replaceChildren(...(nextIcon ? [icon(nextIcon)] : []));
        modeIconName = nextIcon;
      }
      modeText.textContent = hasMode ? i18n.value("mode", mode.value) : "";
      const powered = shownValue(state, device, "power").value === true;
      modePill.dataset.accent = accentFor(mode.value);
      hero.dataset.accent = accentFor(mode.value);
      hero.dataset.power = powered ? "on" : "off";
      const stored = state.messages[device.id];
      message.update(stored ? i18n.t(stored.key, stored.params) : null);
      toggleAttr(configPanel, "hidden", !device.config_error);
      configText.textContent = device.config_error ? configErrorText(i18n, device.config_error) : "";
      dpChange.update(device);
      const enabled = controlsEnabled(state, device);
      for (const part of parts) {
        part.update(state, device, enabled);
      }
      lastChange.textContent = lastChangeText(device);
      schedule.update(state);
      history.update(state);
    },
    focusTarget: () => back,
    destroy: () => {
      schedule.destroy();
      history.destroy();
    },
  };
}
