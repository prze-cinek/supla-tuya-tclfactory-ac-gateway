// The SUPLA weekly schedule in S3, read only: a card with the state (by the
// schedule or manual mode), the program now, the legend of the programs and
// the week as seven bars of 96 quarters of an hour (Monday first). The
// colour of a quarter is the colour of its program's mode, set by CSS from
// data-program and data-accent (no inline styles, CSP). Each bar has a text
// alternative (role="img" with the periods of the day). The schedule is
// changed in the SUPLA app; the card says so.

import { temperatureText } from "../services/units.js";
import { segment } from "../services/api.js";
import { accentFor, MODE_ICONS, optionText } from "./controls.js";
import { h, icon, render, uid } from "./dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Unit} Unit */
/** @typedef {import("../services/i18n.js").I18n} I18n */
/**
 * @typedef {{ id: number, mode: string, heat: number | null, cool: number | null }} ScheduleProgram
 * @typedef {{
 *   available: boolean,
 *   enabled?: boolean,
 *   programs?: ScheduleProgram[],
 *   days?: string[],
 *   now: { day: number, minute: number },
 *   current_program?: number
 * }} Schedule
 * @typedef {{ program: number, start: number, end: number }} Segment
 */

export const SCHEDULE_REFRESH_MS = 60_000;
export const QUARTERS = 96;

/**
 * The periods of one day: consecutive quarters with the same program.
 * @param {string} day 96 characters, "0"-"4"
 * @returns {Segment[]}
 */
export function daySegments(day) {
  /** @type {Segment[]} */
  const segments = [];
  for (let quarter = 0; quarter < QUARTERS; quarter += 1) {
    const program = Number(day.charAt(quarter)) || 0;
    const last = segments[segments.length - 1];
    if (last && last.program === program) {
      last.end = quarter + 1;
    } else {
      segments.push({ program, start: quarter, end: quarter + 1 });
    }
  }
  return segments;
}

/**
 * "6:00" for quarter 24; quarter 96 is "24:00".
 * @param {number} quarter
 * @returns {string}
 */
export function quarterTime(quarter) {
  const minutes = quarter * 15;
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

/**
 * What a program does: "Grzanie 21,0 °C", "Auto 20,0–24,0 °C", "Wyłączony".
 * @param {I18n} i18n
 * @param {ScheduleProgram | undefined} program
 * @param {Unit} unit
 * @returns {string}
 */
export function programSummary(i18n, program, unit) {
  if (!program || program.mode === "off") {
    return i18n.t("schedule.off");
  }
  const options = { unit, kind: /** @type {const} */ ("current"), lang: i18n.lang };
  const mode = optionText(i18n, "mode", program.mode);
  const heat = program.heat === null ? null : temperatureText(program.heat, options);
  const cool = program.cool === null ? null : temperatureText(program.cool, options);
  if (program.mode === "heat" && heat) {
    return `${mode} ${heat}`;
  }
  if (program.mode === "cool" && cool) {
    return `${mode} ${cool}`;
  }
  if (heat && cool) {
    return `${mode} ${heat} – ${cool}`;
  }
  const one = heat ?? cool;
  return one ? `${mode} ${one}` : mode;
}

/**
 * The program at `now` and the quarter where its period ends (96: end of the day).
 * @param {Schedule} schedule
 * @returns {{ program: number, until: number } | null}
 */
export function currentPeriod(schedule) {
  const day = schedule.days?.[schedule.now.day];
  if (!day) {
    return null;
  }
  const quarter = Math.min(QUARTERS - 1, Math.floor(schedule.now.minute / 15));
  const found = daySegments(day).find((item) => quarter >= item.start && quarter < item.end);
  return found ? { program: found.program, until: found.end } : null;
}

/**
 * The name of a program for the legend and the text alternative.
 * @param {I18n} i18n
 * @param {number} id
 */
function programName(i18n, id) {
  return id === 0 ? i18n.t("schedule.no_program") : i18n.t("schedule.program", { n: id });
}

/**
 * @param {ScheduleProgram[]} programs
 * @param {number} id
 */
function programById(programs, id) {
  return programs.find((program) => program.id === id);
}

/**
 * The accent of a program's quarters: its mode, "off" for off and for no program.
 * @param {ScheduleProgram | undefined} program
 */
function accentOf(program) {
  return !program || program.mode === "off" ? "off" : accentFor(program.mode);
}

/**
 * The text alternative of a day: "poniedziałek: 0:00–6:00 brak programu; 6:00–22:00 Program 1, Grzanie 21,0 °C; ...".
 * @param {I18n} i18n
 * @param {string} dayName
 * @param {string} day
 * @param {ScheduleProgram[]} programs
 * @param {Unit} unit
 */
function dayText(i18n, dayName, day, programs, unit) {
  const parts = daySegments(day).map((item) => {
    const when = `${quarterTime(item.start)}–${quarterTime(item.end)}`;
    if (item.program === 0) {
      return `${when} ${programName(i18n, 0)}`;
    }
    const summary = programSummary(i18n, programById(programs, item.program), unit);
    return `${when} ${programName(i18n, item.program)}, ${summary}`;
  });
  return `${dayName}: ${parts.join("; ")}`;
}

/**
 * The card of S3; it fetches the schedule when created and every minute.
 * @param {AppContext} ctx
 * @param {string} deviceId
 */
export function createScheduleCard(ctx, deviceId) {
  const { i18n } = ctx;
  const titleId = uid("schedule-title");
  const body = h("div", { class: "schedule-body" });
  const badge = h("span", { class: "badge badge-muted", "data-testid": "schedule-state" });
  const el = h(
    "section",
    { class: "detail-card schedule-card", "aria-labelledby": titleId, "data-testid": "detail-schedule", hidden: true },
    h(
      "div",
      { class: "schedule-head" },
      h(
        "h2",
        { id: titleId, class: "card-title selector-caption" },
        h("span", { class: "caption-icon" }, icon("layout-grid")),
        h("span", { text: i18n.t("schedule.title") }),
      ),
      badge,
    ),
    body,
  );
  /** @type {Schedule | null} */
  let schedule = null;
  /** @type {Unit} */
  let unit = "C";
  let drawn = "";
  let stopped = false;

  async function load() {
    const result = await ctx.api.get(`/devices/${segment(deviceId)}/schedule`);
    if (stopped) {
      return;
    }
    schedule = result.ok ? /** @type {Schedule} */ (result.data) : null;
    draw();
  }

  function draw() {
    const signature = JSON.stringify([schedule, unit, i18n.lang]);
    if (signature === drawn) {
      return;
    }
    drawn = signature;
    el.hidden = schedule === null;
    if (schedule === null) {
      return;
    }
    if (!schedule.available || !schedule.days || !schedule.programs) {
      badge.className = "badge badge-muted";
      badge.textContent = i18n.t("schedule.state_none");
      render(body, () => [h("p", { class: "section-lead", text: i18n.t("schedule.none") })]);
      return;
    }
    const enabled = schedule.enabled === true;
    badge.className = enabled ? "badge badge-ok" : "badge badge-muted";
    badge.textContent = i18n.t(enabled ? "schedule.state_on" : "schedule.state_manual");
    const current = /** @type {Schedule} */ (schedule);
    render(body, () => [
      h("p", { class: "section-lead", text: i18n.t(enabled ? "schedule.lead_on" : "schedule.lead_manual") }),
      enabled ? nowLine(current) : null,
      legend(current),
      week(current),
      h("p", { class: "fine-print", text: i18n.t("schedule.where") }),
    ]);
  }

  /** @param {Schedule} data */
  function nowLine(data) {
    const period = currentPeriod(data);
    if (!period) {
      return null;
    }
    const programs = data.programs ?? [];
    const program = programById(programs, period.program);
    const what =
      period.program === 0
        ? i18n.t("schedule.no_program")
        : `${programName(i18n, period.program)} · ${programSummary(i18n, program, unit)}`;
    const mode = program && program.mode in MODE_ICONS ? MODE_ICONS[/** @type {keyof typeof MODE_ICONS} */ (program.mode)] : "power";
    return h(
      "p",
      { class: "schedule-now", "data-accent": accentOf(program), "data-testid": "schedule-now" },
      h("span", { class: "schedule-now-icon" }, icon(period.program === 0 ? "power" : mode)),
      h("span", { class: "schedule-now-label", text: i18n.t("schedule.now") }),
      h("strong", { text: what }),
      h("span", { class: "schedule-until", text: i18n.t("schedule.until", { time: quarterTime(period.until) }) }),
    );
  }

  /** @param {Schedule} data */
  function legend(data) {
    const programs = data.programs ?? [];
    const used = new Set((data.days ?? []).join(""));
    const items = programs
      .filter((program) => used.has(String(program.id)))
      .map((program) =>
        h(
          "li",
          { class: "legend-item" },
          h("span", { class: "swatch", "data-program": String(program.id), "data-accent": accentOf(program), "aria-hidden": "true" }),
          h("span", { class: "legend-name", text: programName(i18n, program.id) }),
          h("span", { class: "legend-what", text: programSummary(i18n, program, unit) }),
        ),
      );
    items.push(
      h(
        "li",
        { class: "legend-item" },
        h("span", { class: "swatch", "data-program": "0", "data-accent": "off", "aria-hidden": "true" }),
        h("span", { class: "legend-name", text: programName(i18n, 0) }),
      ),
    );
    return h("ul", { class: "schedule-legend", "aria-label": i18n.t("schedule.legend") }, ...items);
  }

  /** @param {Schedule} data */
  function week(data) {
    const programs = data.programs ?? [];
    const accents = new Map(programs.map((program) => [program.id, accentOf(program)]));
    const nowQuarter = Math.min(QUARTERS - 1, Math.floor(data.now.minute / 15));
    const hours = h(
      "div",
      { class: "schedule-hours", "aria-hidden": "true" },
      ...["0:00", "6:00", "12:00", "18:00", "24:00"].map((text) => h("span", { text })),
    );
    const rows = (data.days ?? []).map((day, index) => {
      const today = index === data.now.day;
      const cells = [];
      for (let quarter = 0; quarter < QUARTERS; quarter += 1) {
        const program = Number(day.charAt(quarter)) || 0;
        cells.push(
          h("span", {
            class: today && quarter === nowQuarter ? "q is-now" : "q",
            "data-program": String(program),
            "data-accent": program === 0 ? "off" : (accents.get(program) ?? "off"),
          }),
        );
      }
      const longName = i18n.t(`schedule.day_long.${index}`);
      return h(
        "div",
        { class: today ? "schedule-row is-today" : "schedule-row" },
        h("span", { class: "schedule-day", "aria-hidden": "true", text: i18n.t(`schedule.day.${index}`) }),
        h(
          "div",
          {
            class: "schedule-bar",
            role: "img",
            "aria-label": dayText(i18n, today ? `${longName} (${i18n.t("schedule.today")})` : longName, day, programs, unit),
          },
          ...cells,
        ),
      );
    });
    return h("div", { class: "schedule-week", "data-testid": "schedule-week" }, h("div", { class: "schedule-row schedule-axis" }, h("span", { class: "schedule-day" }), hours), ...rows);
  }

  void load();
  let timer = ctx.timers.setTimeout(tick, SCHEDULE_REFRESH_MS);
  function tick() {
    void load();
    timer = ctx.timers.setTimeout(tick, SCHEDULE_REFRESH_MS);
  }

  return {
    el,
    /** @param {AppState} state */
    update(state) {
      unit = state.prefs.unit;
      draw();
    },
    destroy() {
      stopped = true;
      ctx.timers.clearTimeout(timer);
    },
  };
}
