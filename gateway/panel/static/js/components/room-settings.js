// The "room thermometer" section of the device settings (S7): the channel of a
// thermometer of another SUPLA device, the way it is read, heating or cooling
// two thresholds with − and + over a scale, and whether the gateway controls the
// unit by it or only shows what it would do (room.js).

import { createSelector } from "./controls.js";
import { h, icon, toggleAttr, uid } from "./dom.js";
import { createRoomScale, roomBadge, roomReason, roomText, THRESHOLD_MAX, THRESHOLD_MIN, unitTarget } from "./room.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {import("./room.js").Rule} Rule */

const STEP = 0.5;
/** @type {Readonly<Record<Rule["mode"], Rule>>} */
const DEFAULTS = Object.freeze({
  heat: { mode: "heat", start_at: 19, stop_at: 22 },
  cool: { mode: "cool", start_at: 26, stop_at: 24 },
});

/**
 * One step of a threshold; the other one moves along when they would meet.
 * @param {Rule} rule
 * @param {"start_at" | "stop_at"} name
 * @param {1 | -1} direction
 * @returns {Rule} the same rule at the end of the range
 */
export function moveThreshold(rule, name, direction) {
  const next = { ...rule, [name]: rule[name] + direction * STEP };
  const other = name === "start_at" ? "stop_at" : "start_at";
  const gap = rule.mode === "heat" ? next.stop_at - next.start_at : next.start_at - next.stop_at;
  if (gap < STEP) {
    next[other] += direction * STEP;
  }
  const inside = [next.start_at, next.stop_at].every((value) => value >= THRESHOLD_MIN && value <= THRESHOLD_MAX);
  return inside ? next : rule;
}

/**
 * @param {AppContext} ctx
 * @param {{ base: string, say: (text: string, error?: boolean) => void }} options
 * @returns {{ el: HTMLElement, update: (device: Device) => void }}
 */
export function createRoomSettings(ctx, { base, say }) {
  const { i18n } = ctx;
  let dirty = false;
  let via = "server";
  /** The thresholds of each mode, so that switching there and back loses nothing. */
  let rules = { ...DEFAULTS };
  /** @type {Rule["mode"]} */
  let mode = "heat";
  /** @type {Device | null} */
  let device = null;

  const channelId = uid("room-channel");
  const channel = /** @type {HTMLInputElement} */ (
    h("input", {
      id: channelId,
      class: "input",
      type: "text",
      inputmode: "numeric",
      maxlength: "10",
      autocomplete: "off",
      "aria-describedby": `${channelId}-hint`,
      "data-testid": "settings-room-channel",
    })
  );
  channel.addEventListener("input", () => {
    dirty = true;
  });
  const viaSelector = createSelector(i18n, {
    label: i18n.t("room.form.via"),
    group: "room_via",
    testid: "settings-room-via",
    onSelect: (value) => {
      via = value;
      changed();
    },
  });
  const modeSelector = createSelector(i18n, {
    label: i18n.t("room.form.mode"),
    group: "mode",
    testid: "settings-room-mode",
    onSelect: (value) => {
      mode = value === "cool" ? "cool" : "heat";
      changed();
    },
  });

  const threshold = (/** @type {"start_at" | "stop_at"} */ name) => {
    const button = (/** @type {1 | -1} */ direction) => {
      const text = h("span", { class: "sr-only" });
      const el = /** @type {HTMLButtonElement} */ (
        h(
          "button",
          {
            type: "button",
            class: "btn-round",
            "data-testid": `settings-room-${name.replace("_at", "")}-${direction > 0 ? "up" : "down"}`,
            onclick: () => {
              rules = { ...rules, [mode]: moveThreshold(rules[mode], name, direction) };
              changed();
            },
          },
          icon(direction > 0 ? "plus" : "minus"),
          text,
        )
      );
      return { el, text, direction };
    };
    const [down, up] = [button(-1), button(1)];
    const caption = h("span", { class: "target-label" });
    const value = h("span", { class: "target-value", "aria-live": "polite", "data-testid": `settings-room-${name.replace("_at", "")}` });
    return {
      el: h("div", { class: "room-threshold" }, down.el, h("p", { class: "target" }, caption, value), up.el),
      draw(/** @type {(celsius: unknown) => string} */ text) {
        const label = i18n.t(`room.form.${mode}.${name.replace("_at", "")}`);
        caption.textContent = label;
        value.textContent = text(rules[mode][name]);
        for (const { el, text: hidden, direction } of [down, up]) {
          hidden.textContent = i18n.t(direction > 0 ? "room.form.raise" : "room.form.lower", { name: label });
          el.disabled = moveThreshold(rules[mode], name, direction) === rules[mode];
        }
      },
    };
  };
  const controlHint = uid("room-control");
  const control = /** @type {HTMLInputElement} */ (
    h("input", { type: "checkbox", "aria-describedby": controlHint, "data-testid": "settings-room-control" })
  );
  control.addEventListener("change", changed);
  const start = threshold("start_at");
  const stop = threshold("stop_at");
  const scale = createRoomScale(i18n);
  const summary = h("p", { class: "field-hint", "data-testid": "settings-room-summary" });
  const badge = h("span", { class: "badge" });
  const reason = h("span");
  const stateLine = h("p", { class: "room-state", hidden: true, "data-testid": "settings-room-state" }, badge, reason);
  const save = /** @type {HTMLButtonElement} */ (
    h("button", { type: "submit", class: "btn btn-small", "data-testid": "settings-room-save", text: i18n.t("room.form.save") })
  );
  const remove = /** @type {HTMLButtonElement} */ (
    h("button", {
      type: "button",
      class: "btn btn-small",
      hidden: true,
      "data-testid": "settings-room-remove",
      text: i18n.t("room.form.remove"),
      onclick: () => void send(null),
    })
  );
  const hintId = uid("settings-room");
  const el = h(
    "form",
    { class: "settings-section settings-room room-form", novalidate: true, "aria-describedby": hintId, "data-testid": "settings-room" },
    h("span", { class: "settings-section-title", text: i18n.t("room.form.title") }),
    h("p", { class: "field-hint", id: hintId, text: i18n.t("room.form.hint") }),
    stateLine,
    h(
      "div",
      { class: "room-field" },
      h("label", { class: "field-label", for: channelId, text: i18n.t("room.form.channel") }),
      channel,
      h("p", { class: "field-hint", id: `${channelId}-hint`, text: i18n.t("room.form.channel_hint") }),
    ),
    viaSelector.el,
    modeSelector.el,
    h("div", { class: "room-thresholds" }, start.el, stop.el),
    scale.el,
    summary,
    h(
      "div",
      { class: "room-field" },
      h(
        "label",
        { class: "checkbox settings-channel room-control" },
        control,
        h("span", { class: "settings-channel-name", text: i18n.t("room.form.control") }),
      ),
      h("p", { class: "field-hint", id: controlHint, text: i18n.t("room.form.control_hint") }),
    ),
    h("div", { class: "settings-row" }, save, remove),
  );
  el.addEventListener("submit", (event) => {
    event.preventDefault();
    const typed = channel.value.trim();
    void send({ channel_id: /^\d+$/.test(typed) ? Number(typed) : null, via, ...rules[mode], control: control.checked });
  });

  function changed() {
    dirty = true;
    draw();
  }

  function draw() {
    const { unit } = ctx.store.get().prefs;
    const text = roomText(i18n, unit);
    const rule = rules[mode];
    viaSelector.update({ values: ["server", "lan"], value: via, pending: false, disabled: false });
    modeSelector.update({ values: ["heat", "cool"], value: mode, pending: false, disabled: false });
    start.draw(text);
    stop.draw(text);
    const sensor = device?.room_sensor ?? null;
    scale.update(rule, sensor?.temperature ?? null, unit);
    const target = unitTarget(rule, device?.capabilities.target_temperature);
    const past = mode === "heat" ? target > rule.stop_at : target < rule.stop_at;
    summary.textContent = i18n.t(past ? `room.form.summary.${mode}` : "room.form.summary.limit", {
      set: text(target),
      stop: text(rule.stop_at),
    });
    toggleAttr(remove, "hidden", sensor === null);
    // The sentence is about the saved thresholds, not the ones being set.
    toggleAttr(stateLine, "hidden", sensor === null || dirty);
    if (sensor !== null) {
      const { key, look } = roomBadge(sensor);
      badge.className = `badge ${look}`;
      badge.textContent = sensor.temperature === null ? i18n.t(key) : text(sensor.temperature);
      reason.textContent = i18n.t(roomReason(sensor), { start: text(sensor.start_at), stop: text(sensor.stop_at), set: text(sensor.sent_target) });
    }
  }

  /** @param {Record<string, unknown> | null} sensor */
  async function send(sensor) {
    channel.removeAttribute("aria-invalid");
    save.disabled = remove.disabled = true;
    const before = device?.room_sensor ?? null;
    const result = await ctx.api.post(`${base}/room-sensor`, { sensor });
    save.disabled = remove.disabled = false;
    if (!result.ok) {
      const wrong = result.field === "channel_id";
      if (wrong) {
        channel.setAttribute("aria-invalid", "true");
        channel.focus();
      }
      say(wrong ? i18n.t("room.form.channel_wrong") : i18n.error(result.code), true);
      return;
    }
    dirty = false;
    const same = sensor && before && before.channel_id === sensor.channel_id && before.via === sensor.via;
    const text = i18n.t(sensor === null ? "room.form.removed" : same ? "room.form.saved" : "room.form.saved_restart");
    say(text);
    ctx.announce(text);
    update(result.data);
  }

  /** @param {Device} next */
  function update(next) {
    device = next;
    const sensor = next.room_sensor ?? null;
    if (sensor !== null && !dirty) {
      ({ mode, via } = sensor);
      channel.value = String(sensor.channel_id);
      control.checked = sensor.control;
      rules = { ...rules, [mode]: { mode, start_at: sensor.start_at, stop_at: sensor.stop_at } };
    }
    draw();
  }

  return { el, update };
}
