// DeviceTile of S2 (interaction-spec.md DeviceTile, BR4.2-BR4.6, BR8.6, BR8.7).
// Tab order: power, -, +, "Szczegóły". The round power button sits in the
// head of the tile, the mode is a coloured badge, the target temperature
// has its own panel.

import { controlsEnabled, shownValue } from "../services/state.js";
import {
  accentFor,
  createCommandMessage,
  createCurrentTemperature,
  createStatusBadge,
  createTemperatureControl,
  createToggleButton,
  MODE_ICONS,
} from "./controls.js";
import { h, icon, toggleAttr, uid } from "./dom.js";
import { nextChangeText } from "./schedule.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {import("./schedule.js").Schedule} Schedule */

/**
 * The text of `Device.config_error` (BR8.7).
 * @param {import("../services/i18n.js").I18n} i18n
 * @param {NonNullable<Device["config_error"]>} error
 * @returns {string}
 */
export function configErrorText(i18n, error) {
  if (error.field === "profile") {
    return i18n.t("config_error.unknown_profile", { value: error.value });
  }
  return i18n.t("config_error.text", { field: error.field, value: error.value, expected: error.expected });
}

/**
 * @param {AppState} state
 * @param {string} id
 * @returns {string | null}
 */
export function lastReadAt(state, id) {
  return state.status?.devices?.find((item) => item.device_id === id)?.last_read_at ?? null;
}

/**
 * @param {AppContext} ctx
 * @param {Device} device
 */
export function createDeviceTile(ctx, device) {
  const { i18n, commands } = ctx;
  const id = device.id;
  const headingId = uid("tile-title");
  const badge = createStatusBadge(i18n);
  const current = createCurrentTemperature(i18n);
  const modeIcon = h("span", { class: "mode-icon" });
  const modeText = h("span");
  const modeLine = h("p", { class: "mode-pill", "data-testid": "tile-mode" }, modeIcon, modeText);
  const message = createCommandMessage();
  const nextSwatch = h("span", { class: "swatch", "aria-hidden": "true" });
  const nextText = h("span", { "aria-hidden": "true" });
  const nextFull = h("span", { class: "sr-only" });
  const nextLine = h(
    "p",
    { class: "tile-next", hidden: true, "data-testid": "tile-next" },
    nextSwatch,
    nextText,
    nextFull,
  );
  /** @type {Schedule | null} */
  let schedule = null;
  /** @type {import("../types.js").Unit} */
  let unit = "C";

  function drawNext() {
    const line = nextChangeText(i18n, schedule, unit);
    toggleAttr(nextLine, "hidden", line === null);
    nextText.textContent = line ? line.text : "";
    nextFull.textContent = line ? `${i18n.t("schedule.title")}, ${line.full}` : "";
    nextSwatch.dataset.program = line ? String(line.program) : "0";
  }
  const temperature = createTemperatureControl(i18n, {
    deviceName: device.name,
    showSlider: false,
    testid: "tile",
    onStep: (value) => commands.queue(id, "target_temperature", value),
  });
  const power = createToggleButton(i18n, {
    label: i18n.t("field.power"),
    deviceName: device.name,
    testid: "tile-power",
    iconName: "power",
    round: true,
    onToggle: (pressed) => void commands.sendNow(id, "power", pressed),
  });
  power.el.classList.add("tile-power");
  temperature.el.classList.add("tile-target");
  const configText = h("p");
  const configPanel = h(
    "div",
    { class: "config-error", hidden: true, "data-testid": "tile-config-error" },
    icon("alert-triangle"),
    configText,
    h("a", { href: "#/status", text: i18n.t("config_error.details") }),
  );
  const details = h(
    "a",
    {
      href: `#/device/${encodeURIComponent(id)}`,
      class: "tile-details",
      "data-testid": "tile-details-link",
      onclick: () => ctx.memory.set("lastTile", id),
    },
    h("span", { text: i18n.t("tile.details") }),
    h("span", { class: "sr-only", text: `: ${device.name}` }),
    h("span", { class: "icon-forward" }, icon("chevron-left")),
  );
  const title = h("h2", { id: headingId, class: "tile-title", text: device.name });
  const el = h(
    "article",
    {
      class: "tile",
      tabindex: "-1",
      "aria-labelledby": headingId,
      "data-testid": "device-tile",
      "data-device": id,
    },
    h("div", { class: "tile-head" }, h("div", { class: "tile-heading" }, title, badge.el), power.el),
    h("div", { class: "tile-now" }, current.el, modeLine),
    message.el,
    configPanel,
    temperature.el,
    nextLine,
    details,
  );
  let iconName = "";

  return {
    el,
    /** @param {Schedule | null} next */
    setSchedule(next) {
      schedule = next;
      drawNext();
    },
    /**
     * @param {AppState} state
     * @param {Device} next
     */
    update(state, next) {
      title.textContent = next.name;
      unit = state.prefs.unit;
      drawNext();
      const enabled = controlsEnabled(state, next);
      const caps = next.capabilities ?? {};
      el.dataset.state = next.config_error ? "config-error" : next.connection_state;
      badge.update(next.connection_state, lastReadAt(state, next.id));
      const hasCurrent = caps.current_temperature !== undefined && caps.current_temperature.access !== "hidden";
      current.update(hasCurrent ? shownValue(state, next, "current_temperature").value : null, unit);

      const mode = shownValue(state, next, "mode");
      const hasMode = caps.mode !== undefined && caps.mode.access !== "hidden" && mode.value !== undefined;
      toggleAttr(modeLine, "hidden", !hasMode);
      const modeKey = String(mode.value);
      const nextIcon = modeKey in MODE_ICONS ? MODE_ICONS[/** @type {keyof typeof MODE_ICONS} */ (modeKey)] : "";
      if (nextIcon !== iconName) {
        modeIcon.replaceChildren(...(nextIcon ? [icon(nextIcon)] : []));
        iconName = nextIcon;
      }
      modeText.textContent = hasMode ? i18n.value("mode", mode.value) : "";
      modeLine.dataset.accent = accentFor(mode.value);

      const stored = state.messages[next.id];
      message.update(stored ? i18n.t(stored.key, stored.params) : null);

      toggleAttr(configPanel, "hidden", !next.config_error);
      configText.textContent = next.config_error ? configErrorText(i18n, next.config_error) : "";

      const target = shownValue(state, next, "target_temperature");
      const targetCap = caps.target_temperature;
      toggleAttr(temperature.el, "hidden", !targetCap || targetCap.access === "hidden" || !!next.config_error);
      temperature.update({
        value: target.value,
        pending: target.pending,
        held: target.held,
        range: targetCap ?? {},
        unit,
        disabled: !enabled || targetCap?.access !== "writable",
      });

      const powerCap = caps.power;
      const powerValue = shownValue(state, next, "power");
      toggleAttr(power.el, "hidden", !powerCap || powerCap.access === "hidden" || !!next.config_error);
      el.dataset.power = powerValue.value === true ? "on" : "off";
      el.dataset.accent = accentFor(mode.value);
      power.update({
        pressed: powerValue.value === true,
        pending: powerValue.pending,
        disabled: !enabled || powerCap?.access !== "writable",
        accent: accentFor(mode.value),
      });
    },
  };
}
