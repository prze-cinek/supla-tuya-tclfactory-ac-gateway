// The thermometer of the room (another SUPLA device, read over SupLAN): the
// card of S3 with its reading, the unit's own sensor, the target the gateway
// sends (or would send) and the thresholds on a scale; what the thermostat does
// now, or that the gateway only shows what it would do.
// The form of S7 (room-settings.js) uses the same scale, badge and sentences.

import { segment } from "../services/api.js";
import { dayTimeText, h, icon, timeText, toggleAttr } from "./dom.js";
import { shownValue } from "../services/state.js";
import { temperatureText } from "../services/units.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../services/i18n.js").I18n} I18n */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Capability} Capability */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {import("../types.js").RoomSensor} RoomSensor */
/** @typedef {import("../types.js").Unit} Unit */
/** @typedef {{ mode: "heat" | "cool", start_at: number, stop_at: number }} Rule */

const SVG_NS = "http://www.w3.org/2000/svg";
export const THRESHOLD_MIN = 5;
export const THRESHOLD_MAX = 35;
/** How far past the stop threshold the unit's target goes: its sensor hangs in warmer air. */
const TARGET_MARGIN = 4;
/** Access states where the reading is only a matter of time; the others need the user. */
const ON_THE_WAY = new Set(["waiting", "provisioning"]);

/**
 * The badge: what the gateway would do, or why it cannot say.
 * @param {RoomSensor} sensor
 * @returns {{ key: string, look: string }}
 */
export function roomBadge(sensor) {
  if (sensor.phase === "running") {
    return { key: `room.badge.running.${sensor.mode}`, look: "badge-info" };
  }
  if (sensor.phase !== null) {
    return { key: `room.badge.${sensor.phase}`, look: sensor.phase === "paused" ? "badge-warn" : "badge-ok" };
  }
  if (sensor.temperature === null) {
    return ON_THE_WAY.has(sensor.access)
      ? { key: "room.badge.waiting", look: "badge-muted" }
      : { key: "room.badge.none", look: "badge-warn" };
  }
  if (sensor.advice === null) {
    return { key: "room.badge.no_advice", look: "badge-muted" };
  }
  return { key: `room.badge.${sensor.advice}`, look: sensor.advice === "wait" ? "badge-ok" : "badge-info" };
}

/**
 * The key of the sentence that explains the badge.
 * @param {RoomSensor} sensor
 * @returns {string}
 */
export function roomReason(sensor) {
  const { phase } = sensor;
  if (phase === "paused") {
    return `room.control.${sensor.paused_by}`;
  }
  if (phase !== null) {
    if (sensor.stale) {
      return `room.control.stale_${phase}`;
    }
    if (sensor.resting) {
      return "room.control.resting";
    }
    return sensor.long_run ? "room.control.long_run" : `room.control.${phase}.${sensor.mode}`;
  }
  const { mode, temperature, start_at: start, stop_at: stop } = sensor;
  if (temperature === null) {
    return `room.access.${sensor.access}`;
  }
  const past = mode === "heat" ? temperature < start : temperature > start;
  const reached = mode === "heat" ? temperature >= stop : temperature <= stop;
  if (sensor.advice === null) {
    return past || reached ? "room.reason.impossible" : "room.reason.first";
  }
  if (past || reached) {
    return `room.reason.${mode}.${past ? "start" : "stop"}`;
  }
  return `room.reason.${mode}.${sensor.advice === "wait" ? "idle" : "running"}`;
}

/**
 * The target the unit would get: past the stop threshold, on the profile's grid.
 * @param {Rule} rule
 * @param {Capability | undefined} range
 * @returns {number}
 */
export function unitTarget(rule, range) {
  const step = range?.step && range.step > 0 ? range.step : 1;
  const wanted =
    rule.mode === "heat"
      ? Math.ceil((rule.stop_at + TARGET_MARGIN) / step) * step
      : Math.floor((rule.stop_at - TARGET_MARGIN) / step) * step;
  return Math.min(range?.maximum ?? 31, Math.max(range?.minimum ?? 16, wanted));
}

/**
 * @param {I18n} i18n
 * @param {Unit} unit
 * @returns {(celsius: unknown) => string}
 */
export function roomText(i18n, unit) {
  return (celsius) =>
    typeof celsius === "number" ? temperatureText(celsius, { unit, kind: "current", lang: i18n.lang }) : "–";
}

/**
 * The thresholds and the reading on a bar from 5 to 35 °C.
 * @param {I18n} i18n
 * @returns {{ el: HTMLElement, update: (rule: Rule, now: number | null, unit: Unit) => void }}
 */
export function createRoomScale(i18n) {
  const shape = (/** @type {string} */ tag, /** @type {string} */ name) => {
    const node = document.createElementNS(SVG_NS, tag);
    node.setAttribute("class", name);
    return node;
  };
  const place = (/** @type {number} */ celsius) =>
    10 * (Math.min(THRESHOLD_MAX, Math.max(THRESHOLD_MIN, celsius)) - THRESHOLD_MIN);
  const bar = (/** @type {Element} */ node, /** @type {number} */ from, /** @type {number} */ to) => {
    node.setAttribute("x", String(place(from)));
    node.setAttribute("width", String(place(to) - place(from)));
    node.setAttribute("y", "10");
    node.setAttribute("height", "8");
  };
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 300 20");
  svg.setAttribute("aria-hidden", "true");
  const base = shape("rect", "scale-base");
  const run = shape("rect", "scale-run");
  const keep = shape("rect", "scale-keep");
  const pointer = shape("path", "scale-now");
  svg.append(base, run, keep, pointer);
  bar(base, THRESHOLD_MIN, THRESHOLD_MAX);
  const low = h("span");
  const high = h("span");
  const el = h("div", { class: "room-scale", role: "img" }, h("div", { class: "scale-ends", "aria-hidden": "true" }, low, high));
  el.prepend(svg);
  return {
    el,
    update(rule, now, unit) {
      const text = roomText(i18n, unit);
      const { mode, start_at: start, stop_at: stop } = rule;
      el.dataset.mode = mode;
      if (mode === "heat") {
        bar(run, THRESHOLD_MIN, start);
        bar(keep, start, stop);
      } else {
        bar(run, start, THRESHOLD_MAX);
        bar(keep, stop, start);
      }
      pointer.setAttribute("visibility", now === null ? "hidden" : "visible");
      const x = Math.min(294, Math.max(6, place(now ?? THRESHOLD_MIN)));
      pointer.setAttribute("d", `M${x - 6} 1h12l-6 10z`);
      low.textContent = text(THRESHOLD_MIN);
      high.textContent = text(THRESHOLD_MAX);
      const parts = [i18n.t(`room.scale.${mode}`, { start: text(start), stop: text(stop) })];
      if (now !== null) {
        parts.push(i18n.t("room.scale.now", { now: text(now) }));
      }
      el.setAttribute("aria-label", parts.join(" "));
    },
  };
}

/**
 * The time of a reading; with the date when it is not from today.
 * @param {string | null} at
 * @param {string} lang
 * @returns {string}
 */
function readingTime(at, lang) {
  const today = at !== null && new Date(at).toDateString() === new Date().toDateString();
  return (today ? timeText(at, lang) : dayTimeText(at, lang)) ?? "";
}

/**
 * @param {AppContext} ctx
 * @returns {{ el: HTMLElement, update: (state: AppState, device: Device) => void }}
 */
export function createRoomCard(ctx) {
  const { i18n } = ctx;
  const badge = h("span", { class: "badge", "data-testid": "room-badge" });
  const reason = h("p", { class: "room-reason", "data-testid": "room-reason" });
  const tile = (/** @type {string} */ name) => {
    const value = h("dd", { class: "readonly-value", "data-testid": `room-${name}` });
    const note = h("dd", { class: "room-note" });
    return { value, note, el: h("div", { class: "room-value" }, h("dt", { text: i18n.t(`room.${name}`) }), value, note) };
  };
  const room = tile("temperature");
  const unit = tile("unit");
  const target = tile("set");
  const scale = createRoomScale(i18n);
  const lead = h("p", { class: "section-lead" });
  const problem = h("p", { class: "form-error", role: "status", hidden: true });
  /** @type {Device | null} */
  let shown = null;
  const resume = /** @type {HTMLButtonElement} */ (
    h("button", {
      type: "button",
      class: "btn btn-small room-resume",
      hidden: true,
      "data-testid": "room-resume",
      text: i18n.t("room.resume"),
      onclick: () => void startAgain(),
    })
  );

  /** Saving the same setting starts a paused thermostat again. */
  async function startAgain() {
    const sensor = shown?.room_sensor;
    if (!shown || !sensor) {
      return;
    }
    const { channel_id, via, mode, start_at, stop_at, control } = sensor;
    resume.disabled = true;
    const result = await ctx.api.post(`/devices/${segment(shown.id)}/room-sensor`, {
      sensor: { channel_id, via, mode, start_at, stop_at, control },
    });
    resume.disabled = false;
    problem.textContent = result.ok ? "" : i18n.error(result.code);
    toggleAttr(problem, "hidden", result.ok);
    if (result.ok) {
      ctx.announce(i18n.t("room.resumed"));
    }
  }

  const title = h(
    "h2",
    { class: "card-title selector-caption" },
    h("span", { class: "caption-icon" }, icon("activity")),
    h("span", { text: i18n.t("room.title") }),
  );
  const el = h(
    "div",
    { class: "detail-card room-card", hidden: true, "data-testid": "room-card" },
    h("div", { class: "schedule-head" }, title, badge),
    lead,
    h("dl", { class: "room-values" }, room.el, unit.el, target.el),
    scale.el,
    reason,
    resume,
    problem,
  );

  return {
    el,
    update(state, device) {
      const sensor = device.room_sensor ?? null;
      toggleAttr(el, "hidden", sensor === null);
      if (sensor === null) {
        return;
      }
      shown = device;
      lead.textContent = i18n.t(sensor.control ? "room.lead_control" : "room.lead");
      toggleAttr(resume, "hidden", sensor.phase !== "paused" || state.mode !== "protected" || !state.loggedIn);
      const text = roomText(i18n, state.prefs.unit);
      const { key, look } = roomBadge(sensor);
      badge.className = `badge ${look}`;
      badge.textContent = i18n.t(key);
      room.value.textContent = text(sensor.temperature);
      const time = readingTime(sensor.at, i18n.lang);
      room.note.textContent = time ? i18n.t(`room.read_${sensor.via}`, { time }) : i18n.t(`room.via_${sensor.via}`);
      unit.value.textContent = text(shownValue(state, device, "current_temperature").value);
      unit.note.textContent = i18n.t("room.unit_note");
      const wanted = sensor.advice === "heat" || sensor.advice === "cool";
      const planned = wanted ? unitTarget(sensor, device.capabilities.target_temperature) : null;
      const own = shownValue(state, device, "target_temperature").value;
      const celsius = sensor.control ? (sensor.sent_target ?? own) : planned;
      const off = sensor.control ? sensor.phase === "idle" : sensor.advice === "wait";
      target.value.textContent = off ? i18n.t("room.set_off") : text(celsius);
      target.note.textContent = sensor.control
        ? sensor.sent_target === null
          ? ""
          : i18n.t("room.set_sent")
        : i18n.t("room.set_note");
      scale.update(sensor, sensor.temperature, state.prefs.unit);
      reason.textContent = i18n.t(roomReason(sensor), { start: text(sensor.start_at), stop: text(sensor.stop_at), set: text(sensor.sent_target) });
    },
  };
}
