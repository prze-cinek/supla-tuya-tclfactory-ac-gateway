// Shared controls (frontend-components.md section 5): StatusBadge,
// CurrentTemperature, TemperatureControl, Selector (radiogroup),
// ToggleButton, ReadOnlyValue and CommandMessage. Each `create*` builds the
// DOM once and returns `update`, so a live update never replaces the
// element that has the focus or is being dragged.

import { formatTemperature, stepTemperature, temperatureText, unitSymbol } from "../services/units.js";
import { h, icon, timeText, toggleAttr, uid } from "./dom.js";
import { optionPicture } from "./option-picture.js";

/** @typedef {import("../services/i18n.js").I18n} I18n */
/** @typedef {import("../types.js").Unit} Unit */
/** @typedef {import("../types.js").Capability} Capability */

export const MODE_ICONS = Object.freeze({
  cool: "snowflake",
  heat: "sun",
  dry: "droplet",
  fan: "propeller",
  auto: "letter-a",
});
export const MODE_ACCENTS = Object.freeze({
  cool: "cool",
  heat: "heat",
  dry: "dry",
  fan: "fan",
  auto: "auto",
});
const STATUS_ICONS = Object.freeze({
  online: "circle-check",
  offline: "wifi-off",
  connecting: "loader-2",
  config_error: "alert-triangle",
  auth_error: "lock",
  disabled: "x",
});

/**
 * @param {unknown} mode
 * @returns {string}
 */
export function accentFor(mode) {
  return MODE_ACCENTS[/** @type {keyof typeof MODE_ACCENTS} */ (mode)] ?? "cool";
}

/**
 * The text of a profile value: the dictionary entry of the group, or the raw
 * value made readable ("medium_low" -> "Medium low") for a value the panel
 * has no text for yet.
 * @param {I18n} i18n
 * @param {string} group
 * @param {unknown} value
 * @returns {string}
 */
export function optionText(i18n, group, value) {
  const raw = String(value);
  if (i18n.has(`${group}.${raw}`)) {
    return i18n.value(group, raw);
  }
  const words = raw.replace(/[_-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : raw;
}

/**
 * The dictionary group of the values of a field.
 * @param {string} field
 * @returns {string}
 */
export function valueGroup(field) {
  if (field === "mode") {
    return "mode";
  }
  if (field === "swing") {
    return "swing";
  }
  if (field === "fan_speed" || field.endsWith("_fan")) {
    return "fan";
  }
  if (field.startsWith("features.louver_")) {
    return "louver";
  }
  return "value";
}

/**
 * The line under a control: the unit has not confirmed yet, or it is off and
 * the setting waits until it is turned on.
 * @param {I18n} i18n
 */
function waitingNote(i18n) {
  const el = h("p", { class: "pending-note", hidden: true });
  return {
    el,
    /**
     * @param {boolean} pending
     * @param {boolean} held
     */
    update(pending, held) {
      toggleAttr(el, "hidden", !pending && !held);
      el.classList.toggle("is-held", held && !pending);
      el.textContent = pending ? i18n.t("cmd.waiting") : held ? i18n.t("held.note") : "";
    },
  };
}

/** @returns {HTMLSpanElement} */
function pendingMark() {
  return h("span", { class: "pending-mark", hidden: true }, icon("loader-2"));
}

/**
 * Online, offline (with the last contact), connecting and the error states, always icon and text.
 * @param {I18n} i18n
 */
export function createStatusBadge(i18n) {
  const text = h("span", { class: "badge-text" });
  const holder = h("span", { class: "badge-icon" });
  const el = h("span", { class: "status-badge" }, holder, text);
  let shown = "";
  return {
    el,
    /**
     * @param {string} connectionState
     * @param {string | null} [lastReadAt]
     */
    update(connectionState, lastReadAt) {
      const name = STATUS_ICONS[/** @type {keyof typeof STATUS_ICONS} */ (connectionState)]
        ? connectionState
        : "offline";
      let label = i18n.value("conn", name);
      const since = timeText(lastReadAt, i18n.lang);
      if (name === "offline" && since) {
        label = i18n.t("conn.offline_since", { time: since });
      }
      el.dataset.state = name;
      text.textContent = label;
      if (shown !== name) {
        holder.replaceChildren(icon(STATUS_ICONS[/** @type {keyof typeof STATUS_ICONS} */ (name)]));
        shown = name;
      }
    },
  };
}

/**
 * The room temperature (`font-display`); `null` shows "--.- niedostępna".
 * @param {I18n} i18n
 */
export function createCurrentTemperature(i18n) {
  const number = h("span", { class: "current-number" });
  const caption = h("span", { class: "current-caption" });
  const el = h("p", { class: "current-temp" }, number, " ", caption);
  return {
    el,
    /**
     * @param {unknown} value
     * @param {Unit} unit
     */
    update(value, unit) {
      const text = formatTemperature(value, { unit, kind: "current", lang: i18n.lang });
      number.textContent = `${text ?? "--.-"} ${unitSymbol(unit)}`;
      caption.textContent = i18n.t(text === null ? "temp.unavailable" : "temp.in_room");
    },
  };
}

/**
 * +/- (56x56 px) and, in S3, a range slider; values stay in C on the profile grid.
 * @param {I18n} i18n
 * @param {{
 *   deviceName: string,
 *   showSlider: boolean,
 *   testid: string,
 *   onStep: (value: number) => void,
 *   onSlide?: (value: number, dragging: boolean) => void,
 *   onRelease?: () => void
 * }} options
 */
export function createTemperatureControl(i18n, options) {
  /** @type {{ value: number | null, range: Capability, disabled: boolean }} */
  const current = { value: null, range: {}, disabled: true };
  const down = h(
    "button",
    {
      type: "button",
      class: "btn-round",
      "data-testid": `${options.testid}-temp-down`,
      onclick: () => step(-1),
    },
    icon("minus"),
    h("span", { class: "sr-only", text: i18n.t("temp.decrease", { name: options.deviceName }) }),
  );
  const up = h(
    "button",
    {
      type: "button",
      class: "btn-round",
      "data-testid": `${options.testid}-temp-up`,
      onclick: () => step(1),
    },
    icon("plus"),
    h("span", { class: "sr-only", text: i18n.t("temp.increase", { name: options.deviceName }) }),
  );
  const valueText = h("span", { class: "target-value", "data-testid": `${options.testid}-target` });
  const mark = pendingMark();
  const label = h("span", { class: "target-label", text: i18n.t("temp.target") });
  const note = waitingNote(i18n);
  const row = h("div", { class: "temp-row" }, down, h("p", { class: "target" }, label, valueText, mark), up);
  const el = h("div", { class: "temp-control" }, row);
  /** @type {HTMLInputElement | null} */
  let slider = null;
  let dragging = false;
  if (options.showSlider) {
    const sliderId = uid("temp-slider");
    slider = h("input", {
      id: sliderId,
      type: "range",
      class: "temp-slider",
      "data-testid": `${options.testid}-temp-slider`,
    });
    const sliderLabel = h("label", { for: sliderId, class: "sr-only", text: i18n.t("temp.target") });
    const input = slider;
    input.addEventListener("pointerdown", () => {
      dragging = true;
    });
    input.addEventListener("input", () => options.onSlide?.(Number(input.value), dragging));
    const release = () => {
      if (dragging) {
        dragging = false;
        options.onRelease?.();
      }
    };
    input.addEventListener("pointerup", release);
    input.addEventListener("pointercancel", release);
    input.addEventListener("change", release);
    el.append(sliderLabel, input);
  }
  el.append(note.el);

  /** @param {1 | -1} direction */
  function step(direction) {
    if (current.disabled || current.value === null) {
      return;
    }
    const next = stepTemperature(current.value, direction, current.range);
    if (next !== current.value) {
      options.onStep(next);
    }
  }

  return {
    el,
    step,
    /**
     * @param {{ value: unknown, pending: boolean, held?: boolean, range: Capability, unit: Unit, disabled: boolean }} props
     */
    update(props) {
      const value = typeof props.value === "number" ? props.value : null;
      current.value = value;
      current.range = props.range;
      current.disabled = props.disabled || value === null;
      const formatOptions = {
        unit: props.unit,
        kind: /** @type {const} */ ("target"),
        step: props.range.step,
        lang: i18n.lang,
      };
      valueText.textContent = temperatureText(value, formatOptions);
      toggleAttr(mark, "hidden", !props.pending);
      note.update(props.pending, props.held === true);
      el.classList.toggle("is-pending", props.pending);
      down.disabled = current.disabled || (value !== null && value <= (props.range.minimum ?? -Infinity));
      up.disabled = current.disabled || (value !== null && value >= (props.range.maximum ?? Infinity));
      if (slider !== null) {
        slider.min = String(props.range.minimum ?? 16);
        slider.max = String(props.range.maximum ?? 31);
        slider.step = String(props.range.step ?? 1);
        if (!dragging && value !== null) {
          slider.value = String(value);
        }
        slider.disabled = current.disabled;
        slider.setAttribute("aria-valuetext", temperatureText(Number(slider.value), formatOptions));
      }
    },
  };
}

/**
 * A radiogroup of large buttons (mode, fan speed, swing as enum). Arrows move
 * the focus, Enter and Space choose and send at once (BR4.3).
 * @param {I18n} i18n
 * @param {{ label: string, group: string, testid: string, iconName?: string, onSelect: (value: string) => void }} options
 */
export function createSelector(i18n, options) {
  const labelId = uid("selector");
  const caption = h(
    "span",
    { id: labelId, class: "field-label selector-caption" },
    options.iconName ? h("span", { class: "caption-icon" }, icon(options.iconName)) : null,
    h("span", { text: options.label }),
  );
  const group = h("div", {
    role: "radiogroup",
    "aria-labelledby": labelId,
    class: "selector",
    "data-testid": options.testid,
  });
  const unknown = h("p", { class: "unknown-value", hidden: true });
  const note = waitingNote(i18n);
  const el = h("div", { class: "selector-field" }, caption, group, unknown, note.el);
  /** @type {HTMLButtonElement[]} */
  let buttons = [];
  let signature = "";
  let disabled = true;

  /**
   * @param {KeyboardEvent} event
   * @param {number} index
   */
  function onKey(event, index) {
    const moves = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
    let target = -1;
    if (event.key in moves) {
      target = (index + moves[/** @type {keyof typeof moves} */ (event.key)] + buttons.length) % buttons.length;
    } else if (event.key === "Home") {
      target = 0;
    } else if (event.key === "End") {
      target = buttons.length - 1;
    }
    if (target >= 0) {
      event.preventDefault();
      buttons.forEach((button, i) => {
        button.tabIndex = i === target ? 0 : -1;
      });
      buttons[target].focus();
    }
  }

  /** @param {string[]} values */
  function build(values) {
    buttons = values.map((value, index) =>
      h(
        "button",
        {
          type: "button",
          role: "radio",
          class: "option",
          "data-value": value,
          "data-key": `${options.testid}-${value}`,
          "data-accent": options.group === "mode" ? accentFor(value) : "cool",
          "aria-checked": "false",
          onclick: () => {
            if (!disabled) {
              options.onSelect(value);
            }
          },
          onkeydown: (/** @type {KeyboardEvent} */ event) => onKey(event, index),
        },
        options.group === "mode" && value in MODE_ICONS
          ? icon(MODE_ICONS[/** @type {keyof typeof MODE_ICONS} */ (value)])
          : null,
        optionPicture(options.group, options.testid, value, values),
        h("span", { class: "option-text", text: optionText(i18n, options.group, value) }),
        h("span", { class: "check" }, icon("circle-check")),
      ),
    );
    group.dataset.count = String(values.length);
    group.replaceChildren(...buttons);
  }

  return {
    el,
    /** @param {{ values: string[], value: unknown, pending: boolean, held?: boolean, disabled: boolean }} props */
    update(props) {
      const nextSignature = props.values.join("|");
      if (nextSignature !== signature) {
        build(props.values);
        signature = nextSignature;
      }
      disabled = props.disabled;
      const selected = typeof props.value === "string" ? props.value : String(props.value);
      let focusable = false;
      for (const button of buttons) {
        const isOn = button.dataset.value === selected;
        button.setAttribute("aria-checked", String(isOn));
        button.classList.toggle("is-pending", isOn && (props.pending || props.held === true));
        if (props.disabled) {
          button.setAttribute("aria-disabled", "true");
        } else {
          button.removeAttribute("aria-disabled");
        }
        if (document.activeElement !== button) {
          button.tabIndex = isOn ? 0 : -1;
        }
        focusable = focusable || isOn;
      }
      if (!focusable && buttons.length > 0 && !buttons.some((b) => b.tabIndex === 0)) {
        buttons[0].tabIndex = 0;
      }
      const isUnknown = props.value !== undefined && props.value !== null && !props.values.includes(selected);
      toggleAttr(unknown, "hidden", !isUnknown);
      unknown.textContent = isUnknown ? i18n.t("value.unknown", { value: selected }) : "";
      note.update(props.pending, props.held === true);
    },
  };
}

/**
 * A button with `aria-pressed` and the state as text ("włączone"/"wyłączone").
 * `round` is the round power button of a tile and of the device page: the
 * label stays for screen readers and the state is shown under the button.
 * `card` is a feature switch: an icon, the name and a switch track.
 * @param {I18n} i18n
 * @param {{ label: string, deviceName?: string, testid: string, iconName?: string, wide?: boolean, round?: boolean, card?: boolean, onToggle: (pressed: boolean) => void }} options
 */
export function createToggleButton(i18n, options) {
  const stateText = h("span", { class: options.round ? "toggle-state sr-only" : "toggle-state" });
  const caption = options.round ? h("span", { class: "toggle-caption", "aria-hidden": "true" }) : null;
  const variant = options.round ? " toggle-round" : options.card ? " toggle-card" : options.wide ? " toggle-wide" : "";
  const mark = pendingMark();
  const button = h(
    "button",
    {
      type: "button",
      class: `toggle${variant}`,
      "aria-pressed": "false",
      "data-testid": options.testid,
      onclick: () => {
        if (!button.disabled) {
          options.onToggle(button.getAttribute("aria-pressed") !== "true");
        }
      },
    },
    options.iconName ? h("span", { class: "toggle-icon" }, icon(options.iconName)) : null,
    h("span", { class: options.round ? "toggle-label sr-only" : "toggle-label", text: options.label }),
    options.deviceName ? h("span", { class: "sr-only", text: `: ${options.deviceName}` }) : null,
    stateText,
    options.card ? h("span", { class: "switch-track", "aria-hidden": "true" }, h("span", { class: "switch-thumb" })) : null,
    mark,
  );
  const note = waitingNote(i18n);
  const el = h("div", { class: options.round ? "toggle-field toggle-field-round" : "toggle-field" }, button, caption, note.el);
  return {
    el,
    button,
    /** @param {{ pressed: boolean, pending: boolean, held?: boolean, disabled: boolean, accent?: string }} props */
    update(props) {
      button.setAttribute("aria-pressed", String(props.pressed));
      stateText.textContent = i18n.t(props.pressed ? "toggle.on" : "toggle.off");
      if (caption) {
        caption.textContent = stateText.textContent;
        caption.dataset.on = String(props.pressed);
      }
      button.dataset.accent = props.accent ?? "cool";
      button.disabled = props.disabled;
      button.classList.toggle("is-pending", props.pending);
      toggleAttr(mark, "hidden", !props.pending);
      note.update(props.pending, props.held === true);
    },
  };
}

/**
 * A read-only value; "niepotwierdzona" (BR4.2) only for a function without evidence 1-3.
 * @param {I18n} i18n
 * @param {string} label
 * @param {string} [iconName]
 * @param {boolean} [unconfirmed]
 */
export function createReadOnlyValue(i18n, label, iconName, unconfirmed = false) {
  const value = h("span", { class: "readonly-value" });
  const el = h(
    "p",
    { class: "readonly" },
    iconName ? h("span", { class: "readonly-icon" }, icon(iconName)) : null,
    h("span", { class: "readonly-label", text: label }),
    value,
    unconfirmed ? h("span", { class: "badge badge-muted", text: i18n.t("value.unconfirmed") }) : null,
  );
  return {
    el,
    /** @param {string} text */
    update(text) {
      value.textContent = text;
    },
  };
}

/**
 * The result message of a command (8 s or until the next interaction).
 */
export function createCommandMessage() {
  const text = h("span");
  const el = h("p", { class: "cmd-message", hidden: true }, icon("alert-triangle"), text);
  return {
    el,
    /** @param {string | null} message */
    update(message) {
      toggleAttr(el, "hidden", !message);
      text.textContent = message ?? "";
    },
  };
}

/**
 * The text of a profile value for a read-only display.
 * @param {I18n} i18n
 * @param {string} field
 * @param {unknown} value
 * @param {{ unit: Unit, step?: number }} options
 * @returns {string}
 */
export function valueLabel(i18n, field, value, options) {
  if (value === undefined || value === null) {
    return i18n.t("value.none");
  }
  if (typeof value === "boolean" && field.endsWith("_dirty")) {
    return i18n.t(value ? "value.yes" : "value.no");
  }
  if (typeof value === "boolean") {
    return i18n.t(value ? "toggle.on" : "toggle.off");
  }
  if (field.endsWith("temperature") && typeof value === "number") {
    return temperatureText(value, { unit: options.unit, kind: "current", lang: i18n.lang });
  }
  if (field.includes("humidity") && typeof value === "number") {
    return `${value} %`;
  }
  if (field.endsWith("pm25") && typeof value === "number") {
    return `${value} µg/m³`;
  }
  if (field.endsWith("frequency") && typeof value === "number") {
    return `${value} Hz`;
  }
  return optionText(i18n, valueGroup(field), value);
}
