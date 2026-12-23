// TV mode (`#/tv`): the control tiles of S2, large and readable from the
// sofa, without the shell and without diagnostics. The remote control drives
// it: the arrows (D-pad) move the focus to the nearest control in that
// direction, OK (Enter) presses it, + and - change the target temperature of
// the device that has the focus, Back (Escape, Backspace) leaves TV mode.
// Loaded lazily from `js/app.js` with its own stylesheet (first-load budget).

import {
  accentFor,
  createCommandMessage,
  createCurrentTemperature,
  createStatusBadge,
  createTemperatureControl,
  createToggleButton,
  MODE_ICONS,
  optionText,
} from "../components/controls.js";
import { h, icon, toggleAttr, uid } from "../components/dom.js";
import { lastReadAt } from "../components/tile.js";
import { controlsEnabled, shownValue } from "../services/state.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Device} Device */

/** @typedef {"up" | "down" | "left" | "right"} Direction */
/** @typedef {{ left: number, top: number, right: number, bottom: number }} Box */
/** @typedef {Direction | "plus" | "minus" | "back"} RemoteAction */

/** @type {Readonly<Record<string, RemoteAction>>} */
const REMOTE_KEYS = Object.freeze({
  ArrowUp: "up",
  ArrowDown: "down",
  ArrowLeft: "left",
  ArrowRight: "right",
  "+": "plus",
  "=": "plus",
  Add: "plus",
  ChannelUp: "plus",
  PageUp: "plus",
  "-": "minus",
  _: "minus",
  Subtract: "minus",
  ChannelDown: "minus",
  PageDown: "minus",
  Escape: "back",
  Backspace: "back",
  GoBack: "back",
  BrowserBack: "back",
});

export const TV_STYLES = "/css/tv.css";

/**
 * Add the stylesheet of TV mode once and wait for it, so the screen is never
 * drawn without it. It is not in app.css, to keep the first load light.
 * @param {Document} doc
 * @returns {Promise<void>}
 */
export function loadTvStyles(doc) {
  const known = doc.querySelector(`link[href="${TV_STYLES}"]`);
  if (known) {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    const link = h("link", { rel: "stylesheet", href: TV_STYLES });
    // A failed stylesheet still shows the screen (plain, but usable).
    link.addEventListener("load", () => resolve());
    link.addEventListener("error", () => resolve());
    doc.head.append(link);
  });
}

/**
 * What a key of the remote (or a keyboard) does in TV mode; `null` for a key
 * the browser handles itself (Enter and Space press the focused button).
 * @param {{ key: string, altKey?: boolean, ctrlKey?: boolean, metaKey?: boolean }} event
 * @returns {RemoteAction | null}
 */
export function remoteAction(event) {
  if (event.altKey || event.ctrlKey || event.metaKey) {
    return null;
  }
  return REMOTE_KEYS[event.key] ?? null;
}

/**
 * The gap between two ranges on one axis; 0 when they overlap.
 * @param {number} a1
 * @param {number} a2
 * @param {number} b1
 * @param {number} b2
 * @returns {number}
 */
function gap(a1, a2, b1, b2) {
  return Math.max(0, b1 - a2, a1 - b2);
}

/**
 * Spatial navigation: the index of the box the focus moves to from `from`
 * in `direction`, or -1 when there is none. A box must lie beyond the edge
 * of `from` in that direction; boxes in line with it (overlapping on the
 * other axis) win over boxes off to the side, then the nearest wins.
 * @param {Box} from
 * @param {Box[]} boxes
 * @param {Direction} direction
 * @returns {number}
 */
export function pickTarget(from, boxes, direction) {
  const slack = 2;
  let best = -1;
  let bestScore = Infinity;
  const fromX = (from.left + from.right) / 2;
  const fromY = (from.top + from.bottom) / 2;
  boxes.forEach((box, index) => {
    /** @type {number} */
    let along;
    /** @type {number} */
    let across;
    /** @type {number} */
    let offset;
    if (direction === "right" || direction === "left") {
      along = direction === "right" ? box.left - from.right : from.left - box.right;
      across = gap(from.top, from.bottom, box.top, box.bottom);
      offset = Math.abs((box.top + box.bottom) / 2 - fromY);
    } else {
      along = direction === "down" ? box.top - from.bottom : from.top - box.bottom;
      across = gap(from.left, from.right, box.left, box.right);
      offset = Math.abs((box.left + box.right) / 2 - fromX);
    }
    if (along < -slack) {
      return;
    }
    const score = Math.max(0, along) + across * 10 + offset * 0.1;
    if (score < bestScore) {
      bestScore = score;
      best = index;
    }
  });
  return best;
}

/**
 * The box of `from` nearest to any of `boxes` (to put a lost focus back).
 * @param {Box} from
 * @param {Box[]} boxes
 * @returns {number}
 */
export function nearestBox(from, boxes) {
  let best = -1;
  let bestDistance = Infinity;
  boxes.forEach((box, index) => {
    const distance =
      gap(from.left, from.right, box.left, box.right) + gap(from.top, from.bottom, box.top, box.bottom);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = index;
    }
  });
  return best;
}

/**
 * One large card per device: name, connection, room temperature, mode, and
 * the controls power, -, + and the modes.
 * @param {AppContext} ctx
 * @param {Device} device
 */
function createTvCard(ctx, device) {
  const { i18n, commands } = ctx;
  const id = device.id;
  const headingId = uid("tv-title");
  const modesId = uid("tv-modes");
  const title = h("h2", { id: headingId, class: "tv-card-title", text: device.name });
  const badge = createStatusBadge(i18n);
  const current = createCurrentTemperature(i18n);
  const modeIcon = h("span", { class: "mode-icon" });
  const modeText = h("span");
  const modeLine = h("p", { class: "mode-pill", "data-testid": "tv-mode" }, modeIcon, modeText);
  const message = createCommandMessage();
  const power = createToggleButton(i18n, {
    label: i18n.t("field.power"),
    deviceName: device.name,
    testid: "tv-power",
    iconName: "power",
    wide: true,
    onToggle: (pressed) => void commands.sendNow(id, "power", pressed),
  });
  power.el.classList.add("tv-power");
  const temperature = createTemperatureControl(i18n, {
    deviceName: device.name,
    showSlider: false,
    testid: "tv",
    onStep: (value) => commands.queue(id, "target_temperature", value),
  });
  temperature.el.classList.add("tv-target");
  const modeButtons = h("div", { class: "tv-mode-buttons", role: "group", "aria-labelledby": modesId });
  const modes = h(
    "div",
    { class: "tv-modes", hidden: true },
    h("h3", { id: modesId, class: "tv-modes-title", text: i18n.t("field.mode") }),
    modeButtons,
  );
  /** @type {HTMLButtonElement[]} */
  let buttons = [];
  let signature = "";
  let iconName = "";

  /** @param {string[]} values */
  function buildModes(values) {
    buttons = values.map((value) =>
      h(
        "button",
        {
          type: "button",
          class: "tv-mode",
          "aria-pressed": "false",
          "data-value": value,
          "data-accent": accentFor(value),
          "data-testid": `tv-mode-${value}`,
          onclick: () => void commands.sendNow(id, "mode", value),
        },
        value in MODE_ICONS ? icon(MODE_ICONS[/** @type {keyof typeof MODE_ICONS} */ (value)]) : null,
        h("span", { text: optionText(i18n, "mode", value) }),
      ),
    );
    modeButtons.replaceChildren(...buttons);
    toggleAttr(modeButtons, "data-many", values.length > 5);
  }

  const el = h(
    "article",
    { class: "tv-card", "aria-labelledby": headingId, "data-testid": "tv-card", "data-device": id },
    h("div", { class: "tv-card-head" }, title, badge.el),
    h("div", { class: "tv-now" }, current.el, modeLine),
    message.el,
    h("div", { class: "tv-controls" }, power.el, temperature.el),
    modes,
  );

  return {
    el,
    /** @param {1 | -1} direction */
    step(direction) {
      temperature.step(direction);
    },
    /**
     * @param {AppState} state
     * @param {Device} next
     */
    update(state, next) {
      title.textContent = next.name;
      const unit = state.prefs.unit;
      const enabled = controlsEnabled(state, next);
      const caps = next.capabilities ?? {};
      badge.update(next.connection_state, lastReadAt(state, next.id));
      const hasCurrent = caps.current_temperature !== undefined && caps.current_temperature.access !== "hidden";
      current.update(hasCurrent ? shownValue(state, next, "current_temperature").value : null, unit);

      const mode = shownValue(state, next, "mode");
      const modeCap = caps.mode;
      const hasMode = modeCap !== undefined && modeCap.access !== "hidden" && mode.value !== undefined;
      toggleAttr(modeLine, "hidden", !hasMode);
      const modeKey = String(mode.value);
      const nextIcon = modeKey in MODE_ICONS ? MODE_ICONS[/** @type {keyof typeof MODE_ICONS} */ (modeKey)] : "";
      if (nextIcon !== iconName) {
        modeIcon.replaceChildren(...(nextIcon ? [icon(nextIcon)] : []));
        iconName = nextIcon;
      }
      modeText.textContent = hasMode ? optionText(i18n, "mode", mode.value) : "";
      const accent = accentFor(mode.value);
      el.dataset.accent = accent;

      const stored = state.messages[next.id];
      message.update(stored ? i18n.t(stored.key, stored.params) : null);

      const powerCap = caps.power;
      const powerValue = shownValue(state, next, "power");
      el.dataset.power = powerValue.value === true ? "on" : "off";
      toggleAttr(power.el, "hidden", !powerCap || powerCap.access === "hidden" || !!next.config_error);
      power.update({
        pressed: powerValue.value === true,
        pending: powerValue.pending,
        disabled: !enabled || powerCap?.access !== "writable",
        accent,
      });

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

      // Mode buttons only for a mode the gateway may write; otherwise the
      // mode stays a badge (BR4.2).
      const writable = modeCap?.access === "writable" && !next.config_error;
      const values = writable ? (modeCap?.values ?? []) : [];
      toggleAttr(modes, "hidden", values.length === 0);
      if (values.join("|") !== signature) {
        buildModes(values);
        signature = values.join("|");
      }
      for (const button of buttons) {
        const on = button.dataset.value === modeKey;
        button.setAttribute("aria-pressed", String(on));
        button.classList.toggle("is-pending", on && mode.pending);
        button.disabled = !enabled;
      }
    },
  };
}

/**
 * @param {Element} element
 * @returns {Box}
 */
function boxOf(element) {
  const rect = element.getBoundingClientRect();
  return { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom };
}

/**
 * @param {AppContext} ctx
 * @returns {Screen}
 */
export function createTvScreen(ctx) {
  const { i18n } = ctx;
  const heading = h("h1", { class: "tv-title", tabindex: "-1", text: i18n.t("tiles.title") });
  const exit = h(
    "a",
    { href: "#/", class: "btn tv-exit", "data-testid": "tv-exit" },
    icon("chevron-left"),
    h("span", { text: i18n.t("tv.exit") }),
  );
  const notice = h(
    "p",
    { class: "notice tv-notice", role: "status", hidden: true, "data-testid": "tv-offline" },
    icon("wifi-off"),
    h("span", { text: i18n.t("tv.offline") }),
  );
  const loading = h("p", { class: "loading", text: i18n.t("tiles.loading") });
  const empty = h("p", { class: "tv-empty", hidden: true, text: i18n.t("tiles.empty") });
  const grid = h("div", { class: "tv-grid", "data-testid": "tv-grid" });
  const hint = h("p", { class: "tv-hint", text: i18n.t("tv.hint") });
  const el = h(
    "main",
    { id: "main", class: "tv-screen", tabindex: "-1", "data-testid": "tv-screen" },
    h("div", { class: "tv-head" }, heading, exit),
    notice,
    loading,
    empty,
    grid,
    hint,
  );
  /** @type {Map<string, ReturnType<typeof createTvCard>>} */
  const cards = new Map();
  /** @type {Box | null} */
  let lastBox = null;

  /** @returns {HTMLElement[]} */
  function focusable() {
    return Array.from(el.querySelectorAll("a[href], button:not(:disabled)")).filter(
      /** @returns {item is HTMLElement} */
      (item) => item instanceof HTMLElement && item.getClientRects().length > 0,
    );
  }

  /** @param {HTMLElement} target */
  function moveFocus(target) {
    target.focus();
    target.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    lastBox = boxOf(target);
  }

  /** @returns {HTMLElement | null} */
  function focusedControl() {
    const active = document.activeElement;
    if (!(active instanceof HTMLElement) || !el.contains(active) || active === el || active === heading) {
      return null;
    }
    if (active instanceof HTMLButtonElement && active.disabled) {
      return null;
    }
    return active;
  }

  /**
   * The focus is nowhere useful: on the page, the heading or a button that
   * became disabled (the temperature reached its limit, the device went
   * offline). TV mode has no pointer, so it must always sit on a control.
   * @returns {boolean}
   */
  function focusLost() {
    const active = document.activeElement;
    return (
      active === null ||
      active === document.body ||
      active === el ||
      active === heading ||
      (active instanceof HTMLButtonElement && active.disabled && el.contains(active))
    );
  }

  /** Put the focus on the control nearest to where it was (or the first one). */
  function rescueFocus() {
    const items = focusable().filter((item) => grid.contains(item));
    if (items.length === 0) {
      return;
    }
    const index = lastBox ? nearestBox(lastBox, items.map(boxOf)) : 0;
    moveFocus(items[Math.max(0, index)]);
  }

  /** @returns {ReturnType<typeof createTvCard> | null} */
  function focusedCard() {
    const active = document.activeElement;
    const article = active instanceof Element ? active.closest("[data-device]") : null;
    const id = article instanceof HTMLElement ? article.dataset.device : undefined;
    if (id !== undefined) {
      return cards.get(id) ?? null;
    }
    return cards.size === 1 ? cards.values().next().value ?? null : null;
  }

  /** @param {KeyboardEvent} event */
  function onKey(event) {
    const action = remoteAction(event);
    if (action === null || event.defaultPrevented) {
      return;
    }
    event.preventDefault();
    if (action === "back") {
      ctx.navigate("#/");
      return;
    }
    if (action === "plus" || action === "minus") {
      focusedCard()?.step(action === "plus" ? 1 : -1);
      return;
    }
    const from = focusedControl();
    if (from === null || focusLost()) {
      rescueFocus();
      return;
    }
    const items = focusable().filter((item) => item !== from);
    const index = pickTarget(boxOf(from), items.map(boxOf), action);
    if (index >= 0) {
      moveFocus(items[index]);
    }
  }

  /** @param {FocusEvent} event */
  function onFocus(event) {
    if (event.target instanceof HTMLElement && el.contains(event.target) && event.target !== el) {
      lastBox = boxOf(event.target);
    }
  }

  document.addEventListener("keydown", onKey);
  el.addEventListener("focusin", onFocus);

  /** @param {AppState} state */
  function update(state) {
    toggleAttr(loading, "hidden", state.devicesLoaded);
    toggleAttr(empty, "hidden", !(state.devicesLoaded && state.devices.length === 0));
    toggleAttr(notice, "hidden", state.stream === "Live" || state.stream === "Stopped");
    const seen = new Set();
    state.devices.forEach((device, index) => {
      seen.add(device.id);
      let card = cards.get(device.id);
      if (!card) {
        card = createTvCard(ctx, device);
        cards.set(device.id, card);
      }
      if (grid.children[index] !== card.el) {
        grid.insertBefore(card.el, grid.children[index] ?? null);
      }
      card.update(state, device);
    });
    for (const [id, card] of cards) {
      if (!seen.has(id)) {
        card.el.remove();
        cards.delete(id);
      }
    }
    if (el.isConnected && focusLost()) {
      rescueFocus();
    }
  }

  return {
    el,
    title: i18n.t("tv.title"),
    update,
    focusTarget() {
      const first = /** @type {HTMLElement | null} */ (grid.querySelector("button:not(:disabled)"));
      return first ?? heading;
    },
    destroy() {
      document.removeEventListener("keydown", onKey);
    },
  };
}
