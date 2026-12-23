// S3 "Historia": the room temperature (line with its min-max band), the
// target (dashed steps) and the periods of work (bands in the colour of the
// mode) on one chart, the humidity on a second, smaller chart below; both
// share the time axis. One y axis per chart, never two.
//
// A unit with an energy meter also has the view "Energia" (a switch in the
// header): the mean power (steps over the measuring windows) above, the use
// per hour or per day (bars) below, on the same time axis.
//
// Zoom and pan like a chart library: the wheel or a pinch zooms around the
// pointer, dragging pans, Shift+drag (or a drag with the "Zaznacz" tool)
// zooms into the marked stretch, a double click goes back to the chosen
// range; buttons +, -, "Cały zakres" and the keys +, -, arrows and 0 do the
// same. After every change the data of the visible window is fetched again,
// so a zoomed-in chart shows finer points (the server averages any window to
// about 300 points). Everything is SVG built with createElementNS and
// setAttribute; colours come from CSS classes (no inline styles, CSP).

import { segment } from "../services/api.js";
import { localeOf } from "../services/languages.js";
import { temperatureText } from "../services/units.js";
import { h, icon, render, uid } from "./dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Unit} Unit */
/** @typedef {import("../services/i18n.js").I18n} I18n */
/**
 * [time, room, room min, room max, target, humidity]; seconds since 1970, °C, %.
 * @typedef {[number, number | null, number | null, number | null, number | null, number | null]} Point
 * @typedef {[number, number, string | null]} Period
 * @typedef {{
 *   enabled: boolean, from: number, to: number, step_s?: number, retention_days?: number,
 *   first?: number | null, points?: Point[], periods?: Period[], energy?: EnergyHistory | null
 * }} History
 * @typedef {[number, number, number]} PowerPoint [start, mean W, Wh]
 * @typedef {[number, number, number]} EnergyBar [start, end, Wh]
 * @typedef {{ step_s: number, power: PowerPoint[], bars: EnergyBar[] }} EnergyHistory
 * @typedef {{ start: number, end: number }} View
 * @typedef {{ min: number, max: number, minSpan: number }} Limits
 */

const SVG_NS = "http://www.w3.org/2000/svg";
const HOUR = 3600;
const DAY = 86400;
export const PRESETS = /** @type {const} */ ([
  ["24h", DAY],
  ["7d", 7 * DAY],
  ["30d", 30 * DAY],
  ["90d", 90 * DAY],
]);
export const MIN_SPAN = HOUR;
export const HISTORY_REFRESH_MS = 60_000;
const FETCH_DELAY_MS = 250;
const ZOOM_STEP = 1.5;
const MARGIN = { left: 46, right: 14, top: 12, bottom: 28 };
const TEMP_HEIGHT = 260;
const HUMIDITY_HEIGHT = 130;
const TIP_WIDTH = 210;

// --- pure helpers (tested) -----------------------------------------------------------

/**
 * The view inside the limits: never longer than the limits, never shorter
 * than `minSpan`, moved (not cut) when it sticks out.
 * @param {View} view
 * @param {Limits} limits
 * @returns {View}
 */
export function clampView(view, limits) {
  const full = limits.max - limits.min;
  let span = Math.min(Math.max(view.end - view.start, limits.minSpan), full);
  let start = view.start;
  if (span <= 0) {
    span = limits.minSpan;
  }
  start = Math.min(Math.max(start, limits.min), limits.max - span);
  return { start: Math.round(start), end: Math.round(start + span) };
}

/**
 * Zoom by `factor` (< 1: in) keeping `anchor` (a time) at the same place.
 * @param {View} view
 * @param {number} factor
 * @param {number} anchor
 * @param {Limits} limits
 * @returns {View}
 */
export function zoomView(view, factor, anchor, limits) {
  const span = view.end - view.start;
  const share = span > 0 ? (anchor - view.start) / span : 0.5;
  const next = span * factor;
  const start = anchor - share * next;
  return clampView({ start, end: start + next }, limits);
}

/**
 * Move by `delta` seconds.
 * @param {View} view
 * @param {number} delta
 * @param {Limits} limits
 * @returns {View}
 */
export function panView(view, delta, limits) {
  return clampView({ start: view.start + delta, end: view.end + delta }, limits);
}

/**
 * About `count` round ticks covering min..max.
 * @param {number} min
 * @param {number} max
 * @param {number} [count]
 * @returns {{ min: number, max: number, ticks: number[] }}
 */
export function niceTicks(min, max, count = 5) {
  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    return { min: 0, max: 1, ticks: [0, 1] };
  }
  if (max - min < 1e-9) {
    min -= 1;
    max += 1;
  }
  const raw = (max - min) / Math.max(1, count - 1);
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((value) => value >= raw) ?? raw;
  const low = Math.floor(min / step) * step;
  const high = Math.ceil(max / step) * step;
  const ticks = [];
  for (let value = low; value <= high + step / 2; value += step) {
    ticks.push(Math.round(value * 1000) / 1000);
  }
  return { min: low, max: high, ticks };
}

/**
 * Time ticks in the local time of the browser, at round hours or days.
 * @param {number} start
 * @param {number} end
 * @param {number} count wanted number of ticks
 * @returns {{ ts: number, day: boolean }[]}
 */
export function timeTicks(start, end, count) {
  const span = Math.max(1, end - start);
  const hours = [1, 2, 3, 6, 12].find((value) => span / (value * HOUR) <= count);
  const ticks = [];
  const date = new Date(start * 1000);
  if (hours !== undefined) {
    date.setMinutes(0, 0, 0);
    while (date.getHours() % hours !== 0 || date.getTime() / 1000 < start) {
      date.setHours(date.getHours() + 1);
    }
    while (date.getTime() / 1000 <= end) {
      ticks.push({ ts: date.getTime() / 1000, day: date.getHours() === 0 });
      date.setHours(date.getHours() + hours);
    }
    return ticks;
  }
  const days = [1, 2, 7, 14, 30].find((value) => span / (value * DAY) <= count) ?? 30;
  date.setHours(0, 0, 0, 0);
  if (date.getTime() / 1000 < start) {
    date.setDate(date.getDate() + 1);
  }
  while (date.getTime() / 1000 <= end) {
    ticks.push({ ts: date.getTime() / 1000, day: true });
    date.setDate(date.getDate() + days);
  }
  return ticks;
}

/**
 * Runs of points with a value at `index`, broken where a value is missing or
 * two points are further apart than two steps (a gap in the data).
 * @param {Point[]} points
 * @param {number} index
 * @param {number} step
 * @returns {Point[][]}
 */
export function runs(points, index, step) {
  /** @type {Point[][]} */
  const result = [];
  /** @type {Point[]} */
  let run = [];
  let last = -Infinity;
  for (const point of points) {
    const value = point[index];
    if (value === null || point[0] - last > 2 * step) {
      if (run.length) {
        result.push(run);
      }
      run = [];
    }
    if (value !== null) {
      run.push(point);
    }
    last = point[0];
  }
  if (run.length) {
    result.push(run);
  }
  return result;
}

/**
 * Min, max and mean of the room temperature, the time on, and how long it
 * took last time to get within half a degree of the target after switching on.
 * @param {History} data
 * @param {View} view
 * @returns {{ min: number | null, max: number | null, mean: number | null, onSeconds: number, reach: number | null }}
 */
export function summarize(data, view) {
  const points = (data.points ?? []).filter((point) => point[0] >= view.start && point[0] <= view.end);
  const rooms = points.map((point) => point[1]).filter((value) => value !== null);
  const lows = points.map((point) => point[2]).filter((value) => value !== null);
  const highs = points.map((point) => point[3]).filter((value) => value !== null);
  let onSeconds = 0;
  let reach = null;
  for (const [start, end] of data.periods ?? []) {
    onSeconds += Math.max(0, Math.min(end, view.end) - Math.max(start, view.start));
  }
  // Only a real switch-on counts (not a change of mode while running), and
  // only when the room was more than half a degree away from the target.
  const step = data.step_s ?? 60;
  const all = data.periods ?? [];
  const periods = all.filter(
    ([start], index) =>
      start >= view.start && start <= view.end && (index === 0 || all[index - 1][1] < start - 2 * step),
  );
  for (const [start] of periods.slice().reverse()) {
    // The whole stretch of work: the following periods that touch it (a
    // change of mode while running) belong to it.
    let index = all.findIndex((period) => period[0] === start);
    let end = all[index][1];
    while (index + 1 < all.length && all[index + 1][0] <= end + 2 * step) {
      index += 1;
      end = all[index][1];
    }
    const first = points.find((point) => point[0] >= start && point[1] !== null && point[4] !== null);
    if (!first || Math.abs(/** @type {number} */ (first[1]) - /** @type {number} */ (first[4])) <= 0.5) {
      continue;
    }
    const hit = points.find(
      (point) =>
        point[0] >= start &&
        point[0] <= end &&
        point[1] !== null &&
        point[4] !== null &&
        Math.abs(point[1] - point[4]) <= 0.5,
    );
    if (hit) {
      reach = Math.max(0, hit[0] - start);
      break;
    }
  }
  return {
    min: lows.length ? Math.min(.../** @type {number[]} */ (lows)) : null,
    max: highs.length ? Math.max(.../** @type {number[]} */ (highs)) : null,
    mean: rooms.length ? /** @type {number[]} */ (rooms).reduce((a, b) => a + b, 0) / rooms.length : null,
    onSeconds,
    reach,
  };
}

/**
 * The mean and the highest power and the use in the window.
 * @param {EnergyHistory | null | undefined} energy
 * @param {View} view
 * @returns {{ mean: number | null, max: number | null, kwh: number | null }}
 */
export function summarizeEnergy(energy, view) {
  const power = (energy?.power ?? []).filter(([start]) => start >= view.start && start <= view.end);
  if (!power.length) {
    return { mean: null, max: null, kwh: null };
  }
  const watts = power.map((point) => point[1]);
  return {
    mean: Math.round(watts.reduce((a, b) => a + b, 0) / watts.length),
    max: Math.max(...watts),
    kwh: power.reduce((sum, point) => sum + point[2], 0) / 1000,
  };
}

/**
 * "1 h 25 min", "18 min", "2 d 3 h".
 * @param {I18n} i18n
 * @param {number} seconds
 */
export function durationText(i18n, seconds) {
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) {
    return i18n.t("history.minutes", { n: minutes });
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 48) {
    const rest = minutes % 60;
    return rest ? i18n.t("history.hours_minutes", { h: hours, m: rest }) : i18n.t("history.hours", { n: hours });
  }
  return i18n.t("history.days_hours", { d: Math.floor(hours / 24), h: hours % 24 });
}

// --- SVG ------------------------------------------------------------------------------

/**
 * @param {string} tag
 * @param {Record<string, string | number | undefined>} [attrs]
 * @param {...(Element | null | undefined)} children
 * @returns {SVGElement}
 */
function s(tag, attrs, ...children) {
  const element = /** @type {SVGElement} */ (document.createElementNS(SVG_NS, tag));
  for (const [name, value] of Object.entries(attrs ?? {})) {
    if (value !== undefined) {
      element.setAttribute(name, String(value));
    }
  }
  for (const child of children) {
    if (child) {
      element.append(child);
    }
  }
  return element;
}

/**
 * @param {string} text
 * @param {Record<string, string | number | undefined>} attrs
 */
function label(text, attrs) {
  const element = s("text", attrs);
  element.textContent = text;
  return element;
}

/** @param {number} value */
function fixed(value) {
  return Math.round(value * 10) / 10;
}

// --- the card -------------------------------------------------------------------------

/**
 * @param {AppContext} ctx
 * @param {string} deviceId
 */
export function createHistoryCard(ctx, deviceId) {
  const { i18n } = ctx;
  const titleId = uid("history-title");
  const helpId = uid("history-help");
  const locale = localeOf(i18n.lang);
  const axisFormat = new Intl.NumberFormat(locale, { useGrouping: false });
  const hourFormat = new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit" });
  const dayFormat = new Intl.DateTimeFormat(locale, { day: "numeric", month: "short" });
  const fullFormat = new Intl.DateTimeFormat(locale, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

  /** @type {History | null} */
  let data = null;
  /** @type {Unit} */
  let unit = "C";
  let preset = /** @type {number} */ (PRESETS[0][1]);
  /** @type {View} */
  let view = { start: 0, end: 0 };
  let follow = true;
  let width = 0;
  let sequence = 0;
  let stopped = false;
  let selecting = false;
  /** @type {number | null} */
  let hover = null;
  /** @type {unknown} */
  let fetchTimer = null;
  let energyView = false;
  /** @type {number | null} */
  let powerNow = null;
  const kwhFormat = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  const viewButtons = [false, true].map((energy) =>
    h("button", {
      type: "button",
      class: "pref-option",
      "aria-pressed": String(energy === energyView),
      "data-testid": `history-view-${energy ? "energy" : "temperature"}`,
      text: i18n.t(energy ? "history.view.energy" : "history.view.temperature"),
      onclick: () => {
        energyView = energy;
        hover = null;
        viewButtons.forEach((button, index) => button.setAttribute("aria-pressed", String(Boolean(index) === energy)));
        draw();
      },
    }),
  );
  const viewSwitch = h(
    "div",
    { class: "pref-switch", role: "group", hidden: true, "aria-label": i18n.t("history.view_label") },
    ...viewButtons,
  );
  const presetButtons = PRESETS.map(([key, seconds]) =>
    h("button", {
      type: "button",
      class: "pref-option",
      "aria-pressed": seconds === preset ? "true" : "false",
      "data-testid": `history-range-${key}`,
      text: i18n.t(`history.range.${key}`),
      onclick: () => choosePreset(seconds),
    }),
  );
  const zoomIn = h(
    "button",
    { type: "button", class: "btn-icon", "data-testid": "history-zoom-in", onclick: () => zoomCentre(1 / ZOOM_STEP) },
    icon("plus", i18n.t("history.zoom_in")),
  );
  const zoomOut = h(
    "button",
    { type: "button", class: "btn-icon", "data-testid": "history-zoom-out", onclick: () => zoomCentre(ZOOM_STEP) },
    icon("minus", i18n.t("history.zoom_out")),
  );
  const selectTool = h(
    "button",
    {
      type: "button",
      class: "btn-icon",
      "aria-pressed": "false",
      "data-testid": "history-select",
      onclick: () => {
        selecting = !selecting;
        selectTool.setAttribute("aria-pressed", String(selecting));
        plots.classList.toggle("is-selecting", selecting);
      },
    },
    icon("layout-grid", i18n.t("history.select")),
  );
  const reset = h(
    "button",
    { type: "button", class: "btn btn-small", "data-testid": "history-reset", onclick: () => choosePreset(preset) },
    icon("refresh"),
    h("span", { text: i18n.t("history.reset") }),
  );
  const exportLink = h(
    "a",
    { class: "btn btn-small", "data-testid": "history-export", download: "" },
    icon("download"),
    h("span", { text: i18n.t("history.export") }),
  );
  const rangeLine = h("p", { class: "history-range", "aria-live": "polite", "data-testid": "history-window" });
  const stats = h("div", { class: "history-stats", "data-testid": "history-stats" });
  const tempSvg = /** @type {SVGSVGElement} */ (
    s("svg", { class: "history-svg", role: "img", "data-testid": "history-chart" })
  );
  const humiditySvg = /** @type {SVGSVGElement} */ (s("svg", { class: "history-svg", role: "img" }));
  const humidityTitle = h("h3", { class: "history-subtitle", text: i18n.t("history.humidity") });
  const humidityBlock = h("div", { class: "history-humidity", hidden: true }, humidityTitle, humiditySvg);
  const plots = h(
    "div",
    {
      class: "history-plots",
      tabindex: "0",
      "aria-describedby": helpId,
      "data-testid": "history-plots",
    },
    tempSvg,
    humidityBlock,
  );
  const legend = h("ul", { class: "chart-legend", "aria-label": i18n.t("history.legend") });
  const tableBody = h("tbody");
  const tableHead = h("tr");
  const table = h(
    "details",
    { class: "history-table" },
    h("summary", { text: i18n.t("history.table") }),
    h(
      "div",
      { class: "table-wrap" },
      h(
        "table",
        { class: "data-table" },
        h("thead", {}, tableHead),
        tableBody,
      ),
    ),
  );
  const title = h("span", { text: i18n.t("history.title") });
  const empty = h("p", { class: "section-lead", hidden: true, "data-testid": "history-empty" });
  const body = h(
    "div",
    { class: "history-body" },
    h(
      "div",
      { class: "history-toolbar" },
      h(
        "div",
        { class: "pref-switch", role: "group", "aria-label": i18n.t("history.range_label") },
        ...presetButtons,
      ),
      h("div", { class: "history-tools" }, zoomOut, zoomIn, selectTool, reset, exportLink),
    ),
    rangeLine,
    stats,
    legend,
    plots,
    h("p", { id: helpId, class: "fine-print", text: i18n.t("history.help") }),
    table,
  );
  const el = h(
    "section",
    { class: "detail-card history-card", "aria-labelledby": titleId, "data-testid": "detail-history", hidden: true },
    h(
      "div",
      { class: "history-head" },
      h(
        "h2",
        { id: titleId, class: "card-title selector-caption" },
        h("span", { class: "caption-icon" }, icon("activity")),
        title,
      ),
      viewSwitch,
    ),
    empty,
    body,
  );

  // --- data ---------------------------------------------------------------------------

  function nowTs() {
    return Math.floor(ctx.timers.now() / 1000);
  }

  /** @returns {Limits} */
  function limits() {
    const now = nowTs();
    const days = data?.retention_days ?? 90;
    return { min: now - days * DAY, max: now, minSpan: MIN_SPAN };
  }

  /** @param {number} seconds */
  function choosePreset(seconds) {
    preset = seconds;
    presetButtons.forEach((button, index) =>
      button.setAttribute("aria-pressed", String(PRESETS[index][1] === seconds)),
    );
    const now = nowTs();
    follow = true;
    view = clampView({ start: now - seconds, end: now }, limits());
    draw();
    void load();
  }

  /** @param {View} next */
  function setView(next) {
    view = next;
    follow = next.end >= nowTs() - 120;
    draw();
    if (fetchTimer !== null) {
      ctx.timers.clearTimeout(fetchTimer);
    }
    fetchTimer = ctx.timers.setTimeout(() => {
      fetchTimer = null;
      void load();
    }, FETCH_DELAY_MS);
  }

  async function load() {
    const mine = ++sequence;
    const span = view.end - view.start;
    const from = Math.max(0, Math.floor(view.start - span * 0.1));
    const result = await ctx.api.get(`/devices/${segment(deviceId)}/history?from=${from}&to=${view.end}`);
    if (stopped || mine !== sequence) {
      return;
    }
    if (result.ok) {
      data = /** @type {History} */ (result.data);
    }
    el.hidden = !result.ok;
    draw();
  }

  /** @param {number} factor */
  function zoomCentre(factor) {
    setView(zoomView(view, factor, (view.start + view.end) / 2, limits()));
  }

  // --- geometry -----------------------------------------------------------------------

  function plotWidth() {
    return Math.max(120, width - MARGIN.left - MARGIN.right);
  }

  /** @param {number} ts */
  function xOf(ts) {
    return MARGIN.left + ((ts - view.start) / Math.max(1, view.end - view.start)) * plotWidth();
  }

  /** @param {number} x */
  function tsOf(x) {
    return view.start + ((x - MARGIN.left) / plotWidth()) * (view.end - view.start);
  }

  /** @param {number} celsius */
  function shown(celsius) {
    return unit === "F" ? (celsius * 9) / 5 + 32 : celsius;
  }

  /** @param {number | null} celsius */
  function tempText(celsius) {
    return celsius === null ? "–" : temperatureText(celsius, { unit, kind: "current", lang: i18n.lang });
  }

  // --- drawing ------------------------------------------------------------------------

  function draw() {
    if (!data) {
      return;
    }
    const range = `from=${Math.floor(view.start)}&to=${Math.floor(view.end)}`;
    const href = `/api/v1/devices/${segment(deviceId)}/history/export?${range}${energyView ? "&kind=energy" : ""}`;
    title.textContent = i18n.t(energyView ? "history.title_energy" : "history.title");
    humidityTitle.textContent = i18n.t(energyView ? "history.use" : "history.humidity");
    exportLink.setAttribute("href", href);
    rangeLine.textContent = i18n.t("history.window", {
      from: fullFormat.format(view.start * 1000),
      to: fullFormat.format(view.end * 1000),
    });
    if (!data.enabled) {
      empty.hidden = false;
      empty.textContent = i18n.t("history.off");
      body.hidden = true;
      return;
    }
    if (energyView) {
      drawEnergy();
      return;
    }
    const points = data.points ?? [];
    const visible = points.filter((point) => point[0] >= view.start && point[0] <= view.end);
    empty.hidden = visible.length > 0;
    empty.textContent = i18n.t("history.none");
    body.hidden = false;
    width = plots.clientWidth || width || 720;
    drawStats();
    drawLegend(visible);
    humidityBlock.hidden = !visible.some((point) => point[5] !== null);
    drawTemperature(points, visible);
    drawHumidity(points, visible);
    drawTable(visible);
    drawHover();
  }

  /**
   * @param {string} key
   * @param {string} value
   */
  function stat(key, value) {
    return h("div", { class: "history-stat" }, h("span", { text: i18n.t(key) }), h("strong", { text: value }));
  }

  /**
   * @param {string} mark
   * @param {string} text
   * @param {string} [mode]
   */
  function legendItem(mark, text, mode) {
    return h(
      "li",
      { class: "legend-item" },
      h("span", { class: `chart-key chart-key-${mark}`, "data-mode": mode, "aria-hidden": "true" }),
      h("span", { text }),
    );
  }

  /** The modes the unit worked in during the window, for the legend of the bands. */
  function bandItems() {
    const modes = new Set(
      (data?.periods ?? [])
        .filter(([start, end]) => end >= view.start && start <= view.end)
        .map(([, , mode]) => mode ?? "auto"),
    );
    return [...modes].map((mode) =>
      legendItem("band", i18n.t("history.series.on", { mode: i18n.value("mode", mode) }), mode),
    );
  }

  function drawStats() {
    const summary = summarize(/** @type {History} */ (data), view);
    render(stats, () => [
      stat("history.stat.min", tempText(summary.min)),
      stat("history.stat.mean", tempText(summary.mean === null ? null : fixed(summary.mean))),
      stat("history.stat.max", tempText(summary.max)),
      stat("history.stat.on", durationText(i18n, summary.onSeconds)),
      stat("history.stat.reach", summary.reach === null ? "–" : durationText(i18n, summary.reach)),
    ]);
  }

  /** @param {Point[]} visible */
  function drawLegend(visible) {
    render(legend, () => [
      legendItem("room", i18n.t("history.series.room")),
      legendItem("range", i18n.t("history.series.range")),
      legendItem("target", i18n.t("history.series.target")),
      ...bandItems(),
      visible.some((point) => point[5] !== null) ? legendItem("humidity", i18n.t("history.series.humidity")) : null,
    ]);
  }

  /**
   * The grid, the y labels and the x labels of one chart; the plot clip.
   * @param {SVGSVGElement} svg
   * @param {number} height
   * @param {{ min: number, max: number, ticks: number[] }} scale
   * @param {(value: number) => string} format
   * @param {boolean} xLabels
   */
  function frame(svg, height, scale, format, xLabels) {
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("width", String(width));
    svg.setAttribute("height", String(height));
    svg.replaceChildren();
    const bottom = height - MARGIN.bottom;
    const yOf = (/** @type {number} */ value) =>
      bottom - ((value - scale.min) / (scale.max - scale.min || 1)) * (bottom - MARGIN.top);
    const clipId = uid("clip");
    svg.append(
      s(
        "defs",
        {},
        s(
          "clipPath",
          { id: clipId },
          s("rect", { x: MARGIN.left, y: MARGIN.top - 4, width: plotWidth(), height: bottom - MARGIN.top + 8 }),
        ),
      ),
    );
    const grid = s("g", { class: "chart-grid", "aria-hidden": "true" });
    for (const tick of scale.ticks) {
      const y = yOf(tick);
      grid.append(s("line", { x1: MARGIN.left, x2: width - MARGIN.right, y1: y, y2: y }));
      grid.append(label(format(tick), { x: MARGIN.left - 8, y: y + 4, class: "chart-axis", "text-anchor": "end" }));
    }
    const ticks = timeTicks(view.start, view.end, Math.max(2, Math.floor(plotWidth() / 96)));
    for (const tick of ticks) {
      const x = xOf(tick.ts);
      grid.append(s("line", { x1: x, x2: x, y1: MARGIN.top, y2: bottom, class: tick.day ? "is-day" : undefined }));
      if (xLabels) {
        const text = tick.day ? dayFormat.format(tick.ts * 1000) : hourFormat.format(tick.ts * 1000);
        grid.append(label(text, { x, y: height - 8, class: "chart-axis", "text-anchor": "middle" }));
      }
    }
    svg.append(grid);
    const plot = s("g", { "clip-path": `url(#${clipId})` });
    svg.append(plot);
    return { yOf, plot, bottom };
  }

  /**
   * @param {Point[]} run
   * @param {number} index
   * @param {(value: number) => number} yOf
   * @param {boolean} [steps]
   */
  function pathOf(run, index, yOf, steps = false) {
    let d = "";
    let previousY = 0;
    run.forEach((point, at) => {
      const x = fixed(xOf(point[0]));
      const y = fixed(yOf(shown(/** @type {number} */ (point[index]))));
      if (at === 0) {
        d += `M${x},${y}`;
      } else if (steps) {
        d += `H${x}V${y}`;
      } else {
        d += `L${x},${y}`;
      }
      previousY = y;
    });
    if (steps && run.length) {
      d += `H${fixed(xOf(run[run.length - 1][0] + (data?.step_s ?? 60)))}V${previousY}`;
    }
    return d;
  }

  /**
   * The stretches of work, in the colour of the mode.
   * @param {SVGElement} plot
   * @param {number} bottom
   */
  function drawBands(plot, bottom) {
    for (const [start, end, mode] of data?.periods ?? []) {
      if (end < view.start || start > view.end) {
        continue;
      }
      const x1 = xOf(Math.max(start, view.start));
      const x2 = xOf(Math.min(end, view.end));
      plot.append(
        s("rect", {
          class: "chart-band",
          "data-mode": mode ?? "auto",
          x: fixed(x1),
          y: MARGIN.top,
          width: fixed(Math.max(1, x2 - x1)),
          height: bottom - MARGIN.top,
        }),
      );
    }
  }

  // --- the view "Energia" ---------------------------------------------------------------

  /** @param {number | null} watts */
  function wattText(watts) {
    return watts === null ? "–" : `${axisFormat.format(watts)} W`;
  }

  /** @param {number | null} kwh */
  function kwhText(kwh) {
    return kwh === null ? "–" : `${kwhFormat.format(kwh)} kWh`;
  }

  function drawEnergy() {
    const energy = data?.energy ?? null;
    const power = energy?.power ?? [];
    const step = energy?.step_s ?? 600;
    const visible = power.filter(([start]) => start + step >= view.start && start <= view.end);
    const bars = (energy?.bars ?? []).filter(([start, end]) => end > view.start && start < view.end);
    empty.hidden = visible.length > 0;
    empty.textContent = i18n.t("history.none_energy");
    body.hidden = false;
    humidityBlock.hidden = false;
    width = plots.clientWidth || width || 720;
    const summary = summarizeEnergy(energy, view);
    const onSeconds = summarize(/** @type {History} */ (data), view).onSeconds;
    render(stats, () => [
      stat("history.stat.power_now", wattText(powerNow)),
      stat("history.stat.power_mean", wattText(summary.mean)),
      stat("history.stat.power_max", wattText(summary.max)),
      stat("history.stat.use", kwhText(summary.kwh)),
      stat("history.stat.on", durationText(i18n, onSeconds)),
    ]);
    render(legend, () => [legendItem("power", i18n.t("history.series.power")), ...bandItems()]);

    const scale = niceTicks(0, Math.max(100, ...visible.map((point) => point[1])), 5);
    const top = frame(tempSvg, TEMP_HEIGHT, scale, (value) => axisFormat.format(value), false);
    drawBands(top.plot, top.bottom);
    const base = fixed(top.yOf(0));
    for (const run of runs(/** @type {any} */ (power), 1, step)) {
      let line = "";
      for (const [start, watts] of /** @type {any} */ (run)) {
        const y = fixed(top.yOf(watts));
        line += `${line ? "L" : "M"}${fixed(xOf(start))},${y}H${fixed(xOf(start + step))}`;
      }
      const from = fixed(xOf(run[0][0]));
      const to = fixed(xOf(run[run.length - 1][0] + step));
      top.plot.append(s("path", { class: "chart-power-area", d: `${line}L${to},${base}H${from}Z` }));
      top.plot.append(s("path", { class: "chart-power", d: line }));
    }
    tempSvg.setAttribute(
      "aria-label",
      i18n.t("history.power_label", {
        from: fullFormat.format(view.start * 1000),
        to: fullFormat.format(view.end * 1000),
        mean: wattText(summary.mean),
        max: wattText(summary.max),
        use: kwhText(summary.kwh),
      }),
    );
    cursor.temp = { yOf: top.yOf, svg: tempSvg, height: TEMP_HEIGHT, bottom: top.bottom };

    const useScale = niceTicks(0, Math.max(0.1, ...bars.map((bar) => bar[2] / 1000)), 3);
    const low = frame(humiditySvg, HUMIDITY_HEIGHT, useScale, (value) => axisFormat.format(value), true);
    for (const [start, end, wh] of bars) {
      const x1 = xOf(start) + 1;
      const wide = Math.max(1, xOf(end) - xOf(start) - 2);
      const y = low.yOf(wh / 1000);
      const tall = low.bottom - y;
      const r = Math.min(4, wide / 2, tall);
      low.plot.append(
        s("path", {
          class: "chart-use",
          d:
            `M${fixed(x1)},${fixed(low.bottom)}v${-fixed(tall - r)}q0,${-fixed(r)} ${fixed(r)},${-fixed(r)}` +
            `h${fixed(wide - 2 * r)}q${fixed(r)},0 ${fixed(r)},${fixed(r)}v${fixed(tall - r)}Z`,
        }),
      );
    }
    humiditySvg.setAttribute("aria-label", i18n.t("history.use_label", { count: bars.length, use: kwhText(summary.kwh) }));
    cursor.humidity = { yOf: low.yOf, svg: humiditySvg, height: HUMIDITY_HEIGHT, bottom: low.bottom };

    drawTableHead(["time", "power", "use"]);
    if (/** @type {HTMLDetailsElement} */ (table).open) {
      render(tableBody, () =>
        visible
          .slice()
          .reverse()
          .map(([start, watts, wh]) =>
            h(
              "tr",
              {},
              h("th", { scope: "row", text: fullFormat.format(start * 1000) }),
              h("td", { text: wattText(watts) }),
              h("td", { text: kwhText(wh / 1000) }),
            ),
          ),
      );
    } else {
      tableBody.replaceChildren();
    }
    drawHover();
  }

  /** @param {string[]} keys */
  function drawTableHead(keys) {
    render(tableHead, () => keys.map((key) => h("th", { scope: "col", text: i18n.t(`history.col.${key}`) })));
  }

  function drawEnergyHover() {
    const energy = data?.energy;
    const at = hover;
    if (!energy || at === null || !cursor.temp || !cursor.humidity) {
      return;
    }
    const point = energy.power.find(([start]) => at >= start && at < start + energy.step_s);
    const bar = energy.bars.find(([start, end]) => at >= start && at < end);
    if (at < view.start || at > view.end || (!point && !bar)) {
      return;
    }
    const x = fixed(xOf(point ? point[0] + energy.step_s / 2 : at));
    for (const chart of [cursor.temp, cursor.humidity]) {
      const group = s("g", { class: "chart-cursor", "aria-hidden": "true" });
      group.append(s("line", { x1: x, x2: x, y1: MARGIN.top, y2: chart.bottom }));
      if (point && chart === cursor.temp) {
        group.append(s("circle", { cx: x, cy: fixed(chart.yOf(point[1])), r: 4.5, class: "dot-power" }));
      }
      chart.svg.append(group);
    }
    const daily = bar && bar[1] - bar[0] > HOUR;
    drawTip(
      x,
      [
        fullFormat.format((point ? point[0] : at) * 1000),
        point ? `${i18n.t("history.col.power")}: ${wattText(point[1])}` : "",
        bar ? `${i18n.t(daily ? "history.use_day" : "history.use_hour")}: ${kwhText(bar[2] / 1000)}` : "",
        `${i18n.t("history.state")}: ${modeAt(at)}`,
      ].filter(Boolean),
    );
  }

  // --- the view "Temperatura" -----------------------------------------------------------

  /**
   * @param {Point[]} points
   * @param {Point[]} visible
   */
  function drawTemperature(points, visible) {
    const values = visible.flatMap((point) => [point[2], point[3], point[4]]).filter((value) => value !== null);
    const numbers = /** @type {number[]} */ (values).map(shown);
    const scale = niceTicks(Math.min(...numbers) - 0.5, Math.max(...numbers) + 0.5, 5);
    const step = data?.step_s ?? 60;
    const { yOf, plot, bottom } = frame(
      tempSvg,
      TEMP_HEIGHT,
      scale,
      (value) => `${axisFormat.format(value)}°`,
      humidityBlock.hidden,
    );
    drawBands(plot, bottom);
    for (const run of runs(points, 2, step)) {
      const upper = pathOf(run, 3, yOf);
      const lower = pathOf(run.slice().reverse(), 2, yOf).replace(/^M/, "L");
      plot.append(s("path", { class: "chart-range", d: `${upper}${lower}Z` }));
    }
    for (const run of runs(points, 4, step)) {
      plot.append(s("path", { class: "chart-target", d: pathOf(run, 4, yOf, true) }));
    }
    for (const run of runs(points, 1, step)) {
      plot.append(s("path", { class: "chart-room", d: pathOf(run, 1, yOf) }));
    }
    tempSvg.setAttribute("aria-label", chartLabel(visible));
    tempSvg.dataset.yMin = String(scale.min);
    tempSvg.dataset.yMax = String(scale.max);
    cursor.temp = { yOf, svg: tempSvg, height: TEMP_HEIGHT, bottom };
  }

  /**
   * @param {Point[]} points
   * @param {Point[]} visible
   */
  function drawHumidity(points, visible) {
    const values = /** @type {number[]} */ (visible.map((point) => point[5]).filter((value) => value !== null));
    humidityBlock.hidden = values.length === 0;
    if (humidityBlock.hidden) {
      cursor.humidity = null;
      return;
    }
    const scale = niceTicks(Math.max(0, Math.min(...values) - 3), Math.min(100, Math.max(...values) + 3), 3);
    const { yOf, plot, bottom } = frame(humiditySvg, HUMIDITY_HEIGHT, scale, (value) => `${value}%`, true);
    for (const run of runs(points, 5, data?.step_s ?? 60)) {
      plot.append(
        s("path", {
          class: "chart-humidity",
          d: run
            .map(
              (point, at) =>
                `${at ? "L" : "M"}${fixed(xOf(point[0]))},${fixed(yOf(/** @type {number} */ (point[5])))}`,
            )
            .join(""),
        }),
      );
    }
    const mean = values.reduce((a, b) => a + b, 0) / values.length;
    humiditySvg.setAttribute(
      "aria-label",
      i18n.t("history.humidity_label", { min: Math.min(...values), max: Math.max(...values), mean: Math.round(mean) }),
    );
    cursor.humidity = { yOf, svg: humiditySvg, height: HUMIDITY_HEIGHT, bottom };
  }

  /** @param {Point[]} visible */
  function chartLabel(visible) {
    const summary = summarize(/** @type {History} */ (data), view);
    return i18n.t("history.chart_label", {
      from: fullFormat.format(view.start * 1000),
      to: fullFormat.format(view.end * 1000),
      min: tempText(summary.min),
      max: tempText(summary.max),
      count: visible.length,
    });
  }

  /** @param {Point[]} visible */
  function drawTable(visible) {
    drawTableHead(["time", "room", "target", "humidity"]);
    if (!(/** @type {HTMLDetailsElement} */ (table).open)) {
      tableBody.replaceChildren();
      return;
    }
    render(tableBody, () =>
      visible
        .slice()
        .reverse()
        .map((point) =>
          h(
            "tr",
            {},
            h("th", { scope: "row", text: fullFormat.format(point[0] * 1000) }),
            h("td", { text: tempText(point[1]) }),
            h("td", { text: tempText(point[4]) }),
            h("td", { text: point[5] === null ? "–" : `${Math.round(point[5])} %` }),
          ),
        ),
    );
  }
  table.addEventListener("toggle", () => draw());

  // --- crosshair and tooltip ------------------------------------------------------------

  /** @type {{ temp: { yOf: (v: number) => number, svg: SVGSVGElement, height: number, bottom: number } | null, humidity: { yOf: (v: number) => number, svg: SVGSVGElement, height: number, bottom: number } | null }} */
  const cursor = { temp: null, humidity: null };

  /** @param {number} ts */
  function nearest(ts) {
    const points = (data?.points ?? []).filter((point) => point[0] >= view.start && point[0] <= view.end);
    let best = null;
    let distance = Infinity;
    for (const point of points) {
      const gap = Math.abs(point[0] - ts);
      if (gap < distance) {
        best = point;
        distance = gap;
      }
    }
    return best && distance <= 2 * (data?.step_s ?? 60) ? best : null;
  }

  /** @param {number} ts */
  function modeAt(ts) {
    const period = (data?.periods ?? []).find(([start, end]) => ts >= start && ts <= end);
    return period ? i18n.value("mode", period[2] ?? "auto") : i18n.t("history.off_state");
  }

  function drawHover() {
    for (const chart of [cursor.temp, cursor.humidity]) {
      chart?.svg.querySelector(".chart-cursor")?.remove();
    }
    if (energyView) {
      drawEnergyHover();
      return;
    }
    const point = hover === null ? null : nearest(hover);
    if (!point || !cursor.temp) {
      return;
    }
    const x = fixed(xOf(point[0]));
    for (const chart of [cursor.temp, cursor.humidity]) {
      if (!chart) {
        continue;
      }
      const group = s("g", { class: "chart-cursor", "aria-hidden": "true" });
      group.append(s("line", { x1: x, x2: x, y1: MARGIN.top, y2: chart.bottom }));
      const index = chart === cursor.temp ? [1, 4] : [5];
      for (const at of index) {
        const value = point[at];
        if (value !== null) {
          group.append(
            s("circle", {
              cx: x,
              cy: fixed(chart.yOf(at === 5 ? value : shown(value))),
              r: 4.5,
              class: at === 1 ? "dot-room" : at === 4 ? "dot-target" : "dot-humidity",
            }),
          );
        }
      }
      chart.svg.append(group);
    }
    drawTip(x, [
      fullFormat.format(point[0] * 1000),
      `${i18n.t("history.col.room")}: ${tempText(point[1])}`,
      `${i18n.t("history.col.target")}: ${tempText(point[4])}`,
      point[5] === null ? "" : `${i18n.t("history.col.humidity")}: ${Math.round(point[5])} %`,
      `${i18n.t("history.state")}: ${modeAt(point[0])}`,
    ].filter(Boolean));
  }

  /**
   * The box with the values beside the crosshair of the upper chart.
   * @param {number} x
   * @param {string[]} lines
   */
  function drawTip(x, lines) {
    const tipHeight = 14 + lines.length * 18;
    const left = x + 12 + TIP_WIDTH > width - MARGIN.right ? x - 12 - TIP_WIDTH : x + 12;
    const tip = s("g", { class: "chart-tip", transform: `translate(${fixed(left)},${MARGIN.top + 4})` });
    tip.append(s("rect", { width: TIP_WIDTH, height: tipHeight, rx: 8 }));
    lines.forEach((text, at) =>
      tip.append(label(text, { x: 10, y: 22 + at * 18, class: at === 0 ? "chart-tip-title" : undefined })),
    );
    cursor.temp?.svg.querySelector(".chart-cursor")?.append(tip);
  }

  // --- pointer, wheel, keys -------------------------------------------------------------

  /** @type {Map<number, number>} */
  const pointers = new Map();
  /** @type {{ x: number, view: View } | null} */
  let drag = null;
  /** @type {{ distance: number, view: View, centre: number } | null} */
  let pinch = null;
  /** @type {{ from: number, mark: SVGElement } | null} */
  let brush = null;

  /** @param {PointerEvent} event */
  function localX(event) {
    const box = plots.getBoundingClientRect();
    return event.clientX - box.left;
  }

  plots.addEventListener("pointerdown", (event) => {
    if (!data?.enabled) {
      return;
    }
    plots.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, localX(event));
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinch = { distance: Math.abs(a - b) || 1, view, centre: tsOf((a + b) / 2) };
      drag = null;
      return;
    }
    if (event.shiftKey || selecting) {
      const mark = s("rect", { class: "chart-brush", y: MARGIN.top, height: TEMP_HEIGHT - MARGIN.top - MARGIN.bottom });
      tempSvg.append(mark);
      brush = { from: localX(event), mark };
      return;
    }
    drag = { x: localX(event), view };
  });

  plots.addEventListener("pointermove", (event) => {
    const x = localX(event);
    if (pointers.has(event.pointerId)) {
      pointers.set(event.pointerId, x);
    }
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      const factor = pinch.distance / (Math.abs(a - b) || 1);
      setView(zoomView(pinch.view, factor, pinch.centre, limits()));
      return;
    }
    if (brush) {
      const from = Math.min(brush.from, x);
      brush.mark.setAttribute("x", String(fixed(from)));
      brush.mark.setAttribute("width", String(fixed(Math.abs(x - brush.from))));
      return;
    }
    if (drag) {
      const delta = ((drag.x - x) / plotWidth()) * (drag.view.end - drag.view.start);
      setView(panView(drag.view, delta, limits()));
      return;
    }
    hover = tsOf(x);
    drawHover();
  });

  /** @param {PointerEvent} event */
  function release(event) {
    pointers.delete(event.pointerId);
    if (brush) {
      const a = tsOf(Math.min(brush.from, localX(event)));
      const b = tsOf(Math.max(brush.from, localX(event)));
      brush.mark.remove();
      brush = null;
      if (b - a >= 60) {
        setView(clampView({ start: a, end: b }, limits()));
      }
    }
    if (pointers.size < 2) {
      pinch = null;
    }
    drag = null;
  }
  plots.addEventListener("pointerup", release);
  plots.addEventListener("pointercancel", release);
  plots.addEventListener("pointerleave", () => {
    hover = null;
    drawHover();
  });
  plots.addEventListener("dblclick", () => choosePreset(preset));
  plots.addEventListener(
    "wheel",
    (event) => {
      if (!data?.enabled) {
        return;
      }
      event.preventDefault();
      const factor = event.deltaY > 0 ? ZOOM_STEP : 1 / ZOOM_STEP;
      setView(zoomView(view, factor, tsOf(localX(/** @type {any} */ (event))), limits()));
    },
    { passive: false },
  );
  plots.addEventListener("keydown", (event) => {
    const span = view.end - view.start;
    const actions = /** @type {Record<string, () => void>} */ ({
      "+": () => zoomCentre(1 / ZOOM_STEP),
      "=": () => zoomCentre(1 / ZOOM_STEP),
      "-": () => zoomCentre(ZOOM_STEP),
      ArrowLeft: () => setView(panView(view, -span * 0.2, limits())),
      ArrowRight: () => setView(panView(view, span * 0.2, limits())),
      0: () => choosePreset(preset),
      Home: () => choosePreset(preset),
    });
    const action = actions[event.key];
    if (action) {
      event.preventDefault();
      action();
    }
  });

  const resize = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
    if (plots.clientWidth && plots.clientWidth !== width) {
      draw();
    }
  }) : null;
  resize?.observe(plots);

  // --- start --------------------------------------------------------------------------

  const start = nowTs();
  view = { start: start - preset, end: start };
  void load();
  let timer = ctx.timers.setTimeout(tick, HISTORY_REFRESH_MS);
  function tick() {
    if (follow) {
      const now = nowTs();
      const span = view.end - view.start;
      view = clampView({ start: now - span, end: now }, limits());
      void load();
    }
    timer = ctx.timers.setTimeout(tick, HISTORY_REFRESH_MS);
  }

  return {
    el,
    /**
     * @param {AppState} state
     * @param {import("../types.js").Device} [device]
     */
    update(state, device) {
      viewSwitch.hidden = !device?.energy;
      const watts = device?.energy?.power_w ?? null;
      if (watts !== powerNow) {
        powerNow = watts;
        if (energyView) {
          draw();
        }
      }
      if (state.prefs.unit !== unit) {
        unit = state.prefs.unit;
        draw();
      }
    },
    destroy() {
      stopped = true;
      resize?.disconnect();
      ctx.timers.clearTimeout(timer);
      if (fetchTimer !== null) {
        ctx.timers.clearTimeout(fetchTimer);
      }
    },
  };
}
