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
import { createHeldNotice } from "../components/held.js";
import { createHistoryCard } from "../components/history.js";
import { createRoomCard } from "../components/room.js";
import { createScheduleCard } from "../components/schedule.js";
import { configErrorText, lastReadAt } from "../components/tile.js";
import { localeOf } from "../services/languages.js";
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

/** @typedef {"settings" | "functions" | "readings"} Place */

/**
 * The fixed place of every feature (`features.<name>`) on S3: its card, its
 * order in the card (the order of this table) and its icon. The place belongs
 * to the function, never to how one air conditioner stores it (a bit, a text
 * "0"/"1"), whether it is writable or how well it is confirmed, so the same
 * function is in the same place for every profile. A new feature of a shipped
 * profile gets a line here (tests/panel_js/screens.test.mjs).
 * @type {Readonly<Record<string, { place: Place, icon: string }>>}
 */
export const FEATURES = Object.freeze({
  louver_vertical: { place: "settings", icon: "wind" },
  louver_horizontal: { place: "settings", icon: "wind" },
  fresh_fan: { place: "settings", icon: "propeller" },
  generator_mode: { place: "settings", icon: "activity" },
  energy_limit: { place: "settings", icon: "activity" },
  eco: { place: "functions", icon: "activity" },
  turbo: { place: "functions", icon: "wind" },
  quiet: { place: "functions", icon: "moon" },
  gentle_wind: { place: "functions", icon: "wind" },
  fresh: { place: "functions", icon: "wind" },
  i_feel: { place: "functions", icon: "info-circle" },
  anti_mould: { place: "functions", icon: "droplet" },
  anti_frost: { place: "functions", icon: "snowflake" },
  light: { place: "functions", icon: "sun" },
  display: { place: "functions", icon: "eye" },
  auto_brightness: { place: "functions", icon: "eye" },
  uv: { place: "functions", icon: "stethoscope" },
  health: { place: "functions", icon: "stethoscope" },
  cleaning: { place: "functions", icon: "refresh" },
  sleep: { place: "functions", icon: "moon" },
  beep: { place: "functions", icon: "info-circle" },
  humidity_current: { place: "readings", icon: "droplet" },
  outdoor_temperature: { place: "readings", icon: "sun" },
  eco_temperature: { place: "readings", icon: "activity" },
  air_quality: { place: "readings", icon: "wind" },
  pm25: { place: "readings", icon: "activity" },
  filter_dirty: { place: "readings", icon: "alert-triangle" },
  fresh_filter_dirty: { place: "readings", icon: "alert-triangle" },
  fault_code: { place: "readings", icon: "alert-triangle" },
  compressor_frequency: { place: "readings", icon: "activity" },
  outdoor_fan_speed: { place: "readings", icon: "propeller" },
  fan_auto: { place: "readings", icon: "propeller" },
  heat_cool: { place: "readings", icon: "activity" },
  power_management: { place: "readings", icon: "activity" },
});

const FEATURE_ORDER = Object.keys(FEATURES);

/**
 * @param {string} name
 * @returns {string}
 */
export function featureIcon(name) {
  return FEATURES[name]?.icon ?? "dots";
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
 * Whether a function is a plain on/off, however the device stores it: a
 * boolean or a choice of exactly "off" and "on". It is always a switch.
 * @param {Capability | undefined} cap
 * @returns {boolean}
 */
export function isSwitch(cap) {
  const values = cap?.values ?? [];
  return cap?.type === "boolean" || (values.length === 2 && values.includes("off") && values.includes("on"));
}

/**
 * The card of a feature. Only a name that is not in `FEATURES` (a profile the
 * user made) is placed by its kind: on/off in "Functions", another choice in
 * "Settings", a number or a text in "Readings".
 * @param {string} name
 * @param {Capability | undefined} cap
 * @returns {Place}
 */
export function featurePlace(name, cap) {
  const known = FEATURES[name]?.place;
  if (known) {
    return known;
  }
  if (isSwitch(cap)) {
    return "functions";
  }
  return cap?.values?.length ? "settings" : "readings";
}

/**
 * Compare two feature names: the order of `FEATURES`, then the unknown ones
 * by name.
 * @param {string} a
 * @param {string} b
 * @returns {number}
 */
export function compareFeatures(a, b) {
  const rank = (/** @type {string} */ name) => {
    const index = FEATURE_ORDER.indexOf(name);
    return index === -1 ? FEATURE_ORDER.length : index;
  };
  return rank(a) - rank(b) || a.localeCompare(b);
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
  if (isSwitch(cap)) {
    const asBoolean = cap?.type === "boolean";
    const toggle = createToggleButton(i18n, {
      label,
      deviceName: device.name,
      testid,
      iconName: look.iconName,
      round: look.round,
      card: look.card,
      onToggle: (pressed) => void commands.sendNow(device.id, field, asBoolean ? pressed : pressed ? "on" : "off"),
    });
    return {
      el: toggle.el,
      update: (state, next, enabled) => {
        const shown = shownValue(state, next, field);
        toggle.update({
          pressed: shown.value === (asBoolean ? true : "on"),
          pending: shown.pending,
          held: shown.held,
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
        held: shown.held,
        disabled: !enabled,
      });
    },
  };
}

/**
 * An energy sum in kWh, two decimals (the unit is in the tile's label).
 * @param {import("../services/i18n.js").I18n} i18n
 * @param {number | null | undefined} kwh
 * @returns {string}
 */
export function energyText(i18n, kwh) {
  if (kwh === null || kwh === undefined) {
    return "–";
  }
  return kwh.toLocaleString(localeOf(i18n.lang), { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/**
 * Under the sums: since when they are counted, while that is less than 30 days.
 * @param {import("../services/i18n.js").I18n} i18n
 * @param {string | null} since ISO day; null before the first measurement
 * @param {number} now ms
 * @returns {string}
 */
export function energyNote(i18n, since, now) {
  if (since === null) {
    return i18n.t("energy.waiting");
  }
  if (now - new Date(`${since}T00:00:00`).getTime() >= 29 * 86_400_000) {
    return "";
  }
  const day = new Date(`${since}T12:00:00`).toLocaleDateString(localeOf(i18n.lang), { day: "numeric", month: "long" });
  return i18n.t("energy.since", { day });
}

/**
 * The energy use in "Readings": one tile over the whole row with three sums.
 * @param {AppContext} ctx
 * @param {Device} device
 * @returns {Part | null}
 */
function createEnergyPart(ctx, device) {
  const { i18n } = ctx;
  if (!device.energy) {
    return null;
  }
  const sums = /** @type {const} */ (["today", "yesterday", "last_30_days"]).map((kind) => {
    const value = h("dd", { class: "readonly-value", "data-testid": `detail-energy-${kind.replace(/_/g, "-")}` });
    return { kind, value, el: h("div", {}, h("dt", { text: i18n.t(`energy.${kind}`) }), value) };
  });
  const note = h("span", { class: "energy-note", "data-testid": "detail-energy-note" });
  const el = h(
    "div",
    { class: "readonly energy-tile", "data-testid": "detail-energy" },
    h("span", { class: "readonly-icon" }, icon("bolt")),
    h("span", { class: "readonly-label", text: i18n.t("energy.title") }),
    h("dl", { class: "energy-sums" }, ...sums.map((sum) => sum.el)),
    h(
      "span",
      { class: "energy-foot" },
      device.energy.unconfirmed ? h("span", { class: "badge badge-muted", text: i18n.t("value.unconfirmed") }) : null,
      note,
    ),
  );
  return {
    el,
    update: (_state, next) => {
      for (const { kind, value } of sums) {
        value.textContent = energyText(i18n, next.energy?.[`${kind}_kwh`]);
      }
      note.textContent = energyNote(i18n, next.energy?.since ?? null, Date.now());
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
          held: shown.held,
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
    add(createFieldPart(ctx, device, item.field, i18n.t(item.key), item.group, { iconName: item.iconName }), settings);
  }
  const cards = { settings, functions: extras, readings };
  const features = Object.keys(caps)
    .filter((field) => field.startsWith("features."))
    .map((field) => field.slice("features.".length))
    .sort(compareFeatures);
  for (const name of features) {
    const field = `features.${name}`;
    add(
      createFieldPart(ctx, device, field, i18n.value("feature", name), valueGroup(field), {
        iconName: featureIcon(name),
        card: true,
      }),
      cards[featurePlace(name, caps[field])],
    );
  }
  add(createEnergyPart(ctx, device), readings);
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
  const held = createHeldNotice(ctx, deviceId);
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
  const room = createRoomCard(ctx);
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
    held.el,
    top,
    h("div", { class: "detail-grid" }, settings, h("div", { class: "detail-side" }, extras, readings)),
    room.el,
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
      const signature = JSON.stringify([device.capabilities, device.energy?.unconfirmed]);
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
      held.update(device);
      const enabled = controlsEnabled(state, device);
      for (const part of parts) {
        part.update(state, device, enabled);
      }
      lastChange.textContent = lastChangeText(device);
      room.update(state, device);
      schedule.update(state);
      history.update(state, device);
    },
    focusTarget: () => back,
    destroy: () => {
      schedule.destroy();
      history.destroy();
    },
  };
}
