// S6 CaptureWizardScreen (WF8, BR7.2-BR7.4): the U3 model through the shared
// engine and its guided script (gateway/diagnostics/capture_script.py). The
// start view lists the base state, the mode (discover, verify the reading,
// verify the writing, energy; the diagnostics screen links each one as
// #/diagnostics/<id>/capture/<mode>) and the source; every step shows one
// concrete instruction (capture_guide.<id>). A gateway write of the verify
// mode ends in a yes / no / not sure question; an energy session asks for
// meter readings. "Krok N z M" counts script items. Only the start, the step
// changes and the results are announced, never every second. A finished
// session can be compared with the device's profile (the proposal endpoint,
// propose-profile --base): the findings and the merged YAML to download.

import { openConfirmDialog } from "../components/dialog.js";
import { h, icon, render, timeText, uid } from "../components/dom.js";
import { segment } from "../services/api.js";
import { findDevice } from "../services/state.js";
import { formatTemperature, temperatureText, toCelsius, unitSymbol } from "../services/units.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/**
 * @typedef {{
 *   capture_id: string, device_id: string, status: string, step: number, total_steps: number,
 *   mode?: string, profile_id?: string | null, sources?: string[],
 *   current: { function: string, source: string, value_index: number, kind: string, target?: string | number | boolean | null,
 *     instruction?: string, restore?: boolean, write?: boolean, wait_s?: number, command_status?: string | null,
 *     before_at: string | null } | null,
 *   complete: boolean, size_limit_reached: boolean,
 *   results: { function: string, source: string, status: string, changed_dps: string[], target?: unknown,
 *     verdict?: string | null, user_confirmed?: string | null }[],
 *   energy?: { meter_kwh: number | null, meter_window: "load" | "off_load" | null, load_s: number,
 *     candidates: { dp: string, kind: string, scale: number | null, load: { rise: number } }[] } | null,
 *   file: string | null
 * }} CaptureSession
 */
/**
 * @typedef {{
 *   base_profile_id: string | null, profile_id: string, issues: string[],
 *   findings: { kind: string, function: string, values: string[], detail: string }[]
 * }} CaptureProposal
 */

export const BASELINE_S = 30;
export const WINDOW_S = 15;
export const MAX_VALUE_LENGTH = 64;
export const BASE_TEMPERATURE = 24;
export const SOURCE_CHOICES = ["smart_life", "remote", "both"];
/** The modes of the start view; verify_write is verify with the gateway's own writes. */
export const MODES = ["discover", "verify", "verify_write", "energy"];
export const CONFIRM_ANSWERS = ["yes", "no", "unsure"];
const VALUE_GROUPS = {
  mode: "mode",
  fan_speed: "fan",
  "features.fresh_fan": "fan",
  swing: "swing",
  "features.louver_vertical": "louver",
  "features.louver_horizontal": "louver",
};
export const BASE_STATE = ["base_power", "base_mode", "base_temperature", "base_fan", "base_swing", "base_extras", "base_fresh"];
const FINISHED = new Set(["completed", "aborted"]);
/** @type {Record<string, string>} */
const FINDING_TONES = {
  mismatch: "danger",
  write_not_seen: "warn",
  write_confirmed: "ok",
  read_confirmed: "ok",
  measured: "ok",
  other_dp: "warn",
  hypothesis_confirmed: "ok",
  new_function: "info",
  energy: "info",
  not_checked: "muted",
};

/**
 * The tone of one step result for its badge (the badge also has a text,
 * never colour only): ok, warn, danger, muted (skipped) or info (a meter reading).
 * @param {{ status: string, verdict?: string | null, user_confirmed?: string | null }} result
 * @returns {"ok" | "warn" | "danger" | "muted" | "info"}
 */
export function resultTone(result) {
  if (result.status === "skipped") {
    return "muted";
  }
  if (result.status === "meter_reading") {
    return "info";
  }
  if (result.verdict === "mismatch" || result.user_confirmed === "no") {
    return "danger";
  }
  if (result.user_confirmed === "unsure" || result.verdict === "not_visible" || result.status === "not_visible_locally") {
    return "warn";
  }
  return "ok";
}

/**
 * The functions a comparison found not checked, for a verify session of
 * only these (none without a base profile: there is nothing to verify).
 * @param {{ base_profile_id?: string | null, findings: { kind: string, function: string }[] } | null} proposal
 * @returns {string[]}
 */
export function uncheckedFunctions(proposal) {
  if (!proposal?.base_profile_id) {
    return [];
  }
  return proposal.findings.filter((item) => item.kind === "not_checked").map((item) => item.function);
}

/**
 * The hypotheses of the device's profile (meanings from other projects, kept
 * hidden): discover steps that confirm them and DPs to watch. Anything else
 * than the expected shape is no hypotheses.
 * @param {unknown} data
 * @returns {{ steps: string[], watch: { function: string, dp: string | null }[] }}
 */
export function hypothesesOf(data) {
  const value = /** @type {{ steps?: unknown, watch?: unknown } | null} */ (data);
  const steps = Array.isArray(value?.steps) ? value.steps.filter((item) => typeof item === "string") : [];
  const watch = Array.isArray(value?.watch)
    ? value.watch.filter((item) => item && typeof item.function === "string").map((item) => ({ function: String(item.function), dp: typeof item.dp === "string" ? item.dp : null }))
    : [];
  return { steps, watch };
}

/**
 * The start request of one mode: verify_write is verify with `write`; a
 * write-only verify sends `source: "none"`.
 * @param {string} mode
 * @param {string} source
 * @param {boolean} readToo
 * @param {string} lang
 * @returns {Record<string, unknown>}
 */
export function startBody(mode, source, readToo, lang) {
  if (mode === "energy") {
    return { language: lang, mode };
  }
  if (mode === "verify_write") {
    return { language: lang, mode: "verify", write: true, source: readToo ? source : "none" };
  }
  return { language: lang, mode, source };
}

/**
 * The value of the "Done" button, read when it is clicked (not when the
 * screen was drawn, so a value typed meanwhile is sent): a meter reading
 * always, a temperature only when edited, otherwise `""` (the target of the
 * script); `null` when the input is not usable.
 * @param {string} kind
 * @param {string} typed
 * @param {boolean} edited
 * @param {"C" | "F"} unit
 * @returns {string | number | null}
 */
export function doneValue(kind, typed, edited, unit) {
  return edited || kind === "meter" ? captureValue(kind, typed, unit) : "";
}

/**
 * The meter reading in kWh (decimal comma allowed); `null` when it is not
 * a non-negative number.
 * @param {string} raw
 * @returns {number | null}
 */
export function meterValue(raw) {
  const text = raw.trim().replace(",", ".");
  const number = Number(text);
  return text !== "" && Number.isFinite(number) && number >= 0 ? number : null;
}

/**
 * The value sent with `done`: degrees C for a temperature the user typed
 * (BR7.2, BR8.2); `""` means "the target of the script"; `null` when the
 * input is not usable.
 * @param {string} kind
 * @param {string} raw
 * @param {"C" | "F"} unit
 * @returns {string | number | null}
 */
export function captureValue(kind, raw, unit) {
  const text = raw.trim();
  if (kind === "temperature") {
    const number = Number(text.replace(",", "."));
    if (text === "" || !Number.isFinite(number)) {
      return null;
    }
    const celsius = unit === "F" ? toCelsius(number) : number;
    return Math.round(celsius * 10) / 10;
  }
  if (kind === "value") {
    return text.length <= MAX_VALUE_LENGTH ? text : null;
  }
  if (kind === "meter") {
    return meterValue(text);
  }
  return "";
}

/**
 * The text of a guided instruction: the temperature in the user's unit, the
 * function and its value with their panel labels when `label` is given.
 * @param {(key: string, params?: Record<string, string | number>) => string} t
 * @param {string} instruction
 * @param {unknown} target
 * @param {{ unit: "C" | "F", lang: string, fn?: string, label?: (group: string, value: string) => string }} options
 * @returns {string}
 */
export function guideText(t, instruction, target, options) {
  const label = options.label ?? ((_group, value) => value);
  const fn = options.fn ?? "";
  /** @type {string} */
  let value;
  if (typeof target === "number") {
    value = temperatureText(target, { unit: options.unit, kind: "target", step: 0.5, lang: options.lang });
  } else if (typeof target === "boolean") {
    value = label("value", target ? "on" : "off");
  } else {
    const group = /** @type {Record<string, string>} */ (VALUE_GROUPS)[fn];
    value = group ? label(group, String(target ?? "")) : String(target ?? "");
  }
  return t(`capture_guide.${instruction}`, { value, function: fn ? label("function", fn.replace(/^features\./, "")) : "" });
}

/**
 * @param {AppContext} ctx
 * @param {string[]} params
 * @returns {Screen}
 */
export function createCaptureScreen(ctx, params) {
  const { i18n } = ctx;
  const deviceId = params[0] ?? "";
  let mode = MODES.includes(params[1] ?? "") ? String(params[1]) : "discover";
  let readToo = false;
  const heading = h("h1", { tabindex: "-1", text: i18n.t("capture.title") });
  const subtitle = h("p", { class: "screen-subtitle", "data-testid": "capture-device" });
  const content = h("div", { class: "capture-content", "data-testid": "capture-content" });
  const el = h("section", { class: "screen capture-screen" }, h("header", { class: "screen-intro" }, heading, subtitle), content);
  /** @type {CaptureSession | null} */
  let session = null;
  /** @type {string | null} */
  let notice = null;
  let typed = "";
  let edited = false;
  let source = "smart_life";
  let busy = false;
  let phaseStartedAt = 0;
  let lastPhase = "";
  /** @type {unknown} */
  let tickTimer = null;
  /** @type {CaptureProposal | null} */
  let proposal = null;
  /** Functions (verify) or steps (discover) for the next session only. @type {string[] | null} */
  let only = null;
  /** The hypotheses of the profile; empty until loaded. */
  let hypotheses = hypothesesOf(null);

  /** @returns {string} */
  function deviceName() {
    return findDevice(ctx.store.get(), deviceId)?.name ?? deviceId;
  }

  /** @param {string} group @param {string} value */
  function label(group, value) {
    return i18n.value(group, value);
  }

  /**
   * @param {string} instruction
   * @param {unknown} target
   * @param {string} [fn]
   */
  function guide(instruction, target, fn) {
    const prefs = ctx.store.get().prefs;
    return guideText(i18n.t.bind(i18n), instruction, target, { unit: prefs.unit, lang: prefs.lang, fn, label });
  }

  /** @param {CaptureSession} next */
  function setSession(next) {
    const previous = session;
    session = next;
    ctx.memory.set(`capture:${deviceId}`, next.capture_id);
    const phase = `${next.status}:${next.step}:${next.current?.value_index ?? ""}`;
    if (phase !== lastPhase) {
      lastPhase = phase;
      phaseStartedAt = ctx.timers.now();
      const target = next.current?.target;
      const prefs = ctx.store.get().prefs;
      typed =
        next.current?.kind === "temperature" && typeof target === "number" && !next.current.write
          ? (formatTemperature(target, { unit: prefs.unit, kind: "target", step: 0.5, lang: prefs.lang }) ?? "")
          : "";
      edited = false;
      announceChange(previous, next);
    }
    draw();
  }

  /**
   * @param {CaptureSession | null} previous
   * @param {CaptureSession} next
   */
  function announceChange(previous, next) {
    if (next.results.length > (previous?.results.length ?? 0)) {
      ctx.announce(resultText(next.results[next.results.length - 1]));
    }
    if (next.status === "confirming") {
      ctx.announce(i18n.t("capture.confirm_question"));
    } else if (next.status === "waiting_for_user" && next.current) {
      ctx.announce(i18n.t("capture.step_of", { n: next.step, m: next.total_steps }));
    } else if (next.status === "baseline") {
      ctx.announce(i18n.t("capture.baseline"));
    } else if (FINISHED.has(next.status)) {
      ctx.announce(i18n.t(`capture.finished_${next.status}`));
    }
  }

  /** @param {CaptureSession["results"][number]} result */
  function resultText(result) {
    const base =
      result.changed_dps.length > 0
        ? i18n.t("capture.result_dps", { dps: result.changed_dps.join(", ") })
        : i18n.value("capture_status", result.status);
    if (result.status === "meter_reading") {
      return `${base}: ${String(result.target ?? "")} kWh`;
    }
    const parts = [base];
    if (result.verdict) {
      parts.push(i18n.value("capture.verdict", result.verdict));
    }
    if (result.user_confirmed) {
      parts.push(`${i18n.t("capture.confirm_question")} ${i18n.value("capture.confirm", result.user_confirmed)}`);
    }
    return parts.join("; ");
  }

  /** @param {CaptureSession["results"][number]} result */
  function resultLine(result) {
    const how = i18n.t(`capture.with.${result.source}`);
    return `${i18n.functionName(result.function)} · ${how}: ${resultText(result)}`;
  }

  /**
   * @param {string} action
   * @param {string | number} [value]
   */
  async function act(action, value) {
    if (!session || busy) {
      return;
    }
    busy = true;
    draw();
    const body = value === undefined || value === "" ? { action } : { action, value };
    const result = await ctx.api.post(`/diagnostics/capture/${segment(session.capture_id)}/step`, body);
    busy = false;
    if (result.ok) {
      notice = null;
      setSession(result.data);
    } else {
      notice = result.status === 404 ? i18n.t("capture.missing") : i18n.error(result.code);
      draw();
    }
  }

  async function start() {
    busy = true;
    draw();
    const body = startBody(mode, source, readToo, ctx.store.get().prefs.lang);
    if (only) {
      body.functions = only;
    }
    const result = await ctx.api.post(`/diagnostics/${segment(deviceId)}/capture`, body);
    busy = false;
    only = null;
    if (result.ok) {
      notice = null;
      proposal = null;
      setSession(result.data);
      return;
    }
    if (result.code === "capture_active") {
      notice = i18n.t("capture.active");
    } else if (result.status === 422 && result.field === "no_profile") {
      notice = i18n.t("capture.no_profile");
    } else if (result.status === 422 && result.field === "functions") {
      notice = i18n.t("capture.compare.nothing_to_verify");
    } else {
      notice = i18n.error(result.code);
    }
    draw();
  }

  function confirmAbort() {
    openConfirmDialog(i18n, {
      title: i18n.t("capture.abort_title"),
      body: [i18n.t(session?.status === "collecting" ? "capture.abort_collecting" : "capture.abort_body")],
      confirmLabel: i18n.t("capture.abort"),
      testid: "capture-abort-dialog",
      onConfirm: async () => {
        await act("abort");
        return null;
      },
    });
  }

  /**
   * The mode of a session as one of MODES (verify with the gateway source is verify_write).
   * @param {CaptureSession | null} current
   * @returns {string}
   */
  function sessionMode(current) {
    if (!current) {
      return mode;
    }
    if (current.mode === "verify" && (current.sources ?? []).includes("gateway")) {
      return "verify_write";
    }
    return MODES.includes(current.mode ?? "") ? String(current.mode) : "discover";
  }

  /**
   * A numbered section of the start view.
   * @param {number} n
   * @param {string} title
   * @param {(HTMLElement | null)[]} children
   * @returns {HTMLElement}
   */
  function section(n, title, children) {
    const titleId = uid("capture-section");
    return h(
      "section",
      { class: "card capture-section", "aria-labelledby": titleId },
      h("h2", { id: titleId, class: "section-title" }, h("span", { class: "section-number", text: String(n) }), h("span", { text: title })),
      ...children,
    );
  }

  /** @returns {HTMLElement} */
  function modeView() {
    const modeId = uid("capture-mode");
    const profile = findDevice(ctx.store.get(), deviceId)?.profile_id ?? "-";
    return h(
      "fieldset",
      { class: "choice-list capture-mode", "aria-labelledby": modeId },
      h("legend", { id: modeId, class: "sr-only", text: i18n.t("capture.section.mode") }),
      MODES.map((choice) => {
        const id = uid(`capture-mode-${choice}`);
        const descId = uid(`capture-mode-desc-${choice}`);
        const input = h("input", {
          id,
          type: "radio",
          name: "capture-mode",
          value: choice,
          checked: choice === mode,
          "aria-describedby": descId,
          "data-testid": `capture-mode-${choice}`,
        });
        input.addEventListener("change", () => {
          mode = choice;
          draw();
        });
        return h(
          "div",
          { class: "choice" },
          input,
          h(
            "label",
            { for: id, class: "choice-label" },
            h("span", { class: "choice-title", text: i18n.t(`capture.mode.${choice}`) }),
            h("span", { id: descId, class: "choice-desc", text: i18n.t(`capture.mode_desc.${choice}`, { profile }) }),
          ),
        );
      }),
    );
  }

  /** @returns {HTMLElement | null} */
  function sourceView() {
    const sourceId = uid("capture-source");
    return h(
      "fieldset",
      { class: "choice-list capture-source", "aria-labelledby": sourceId },
      h("legend", { id: sourceId, class: "sr-only", text: i18n.t("capture.section.source") }),
      SOURCE_CHOICES.map((choice) => {
        const id = uid(`capture-source-${choice}`);
        const input = h("input", {
          id,
          type: "radio",
          name: "capture-source",
          value: choice,
          checked: choice === source,
          "data-testid": `capture-source-${choice}`,
        });
        input.addEventListener("change", () => {
          source = choice;
        });
        return h(
          "div",
          { class: "choice" },
          input,
          h("label", { for: id, class: "choice-label" }, h("span", { class: "choice-title", text: i18n.t(`capture.source.${choice}`) })),
        );
      }),
    );
  }

  /** @returns {string[]} */
  function rules() {
    if (mode === "verify_write") {
      return ["capture.rule.send", "capture.rule.watch", "capture.rule.writable"];
    }
    if (mode === "energy") {
      return ["capture.rule.meter", "capture.rule.still", "capture.rule.nothing_sent"];
    }
    return ["capture.rule.one", "capture.rule.beep", "capture.rule.base", "capture.rule.nothing_sent"];
  }

  /** @returns {(HTMLElement | null)[]} */
  function startView() {
    const readId = uid("capture-read-too");
    const readInput = h("input", {
      id: readId,
      type: "checkbox",
      checked: readToo,
      "data-testid": "capture-read-too",
    });
    readInput.addEventListener("change", () => {
      readToo = readInput.checked;
      draw();
    });
    const showSource = mode === "discover" || mode === "verify" || (mode === "verify_write" && readToo);
    let n = 2;
    return [
      section(1, i18n.t("capture.section.mode"), [modeView()]),
      section(n, i18n.t("capture.section.prepare"), [
        h("p", { class: "section-lead", text: i18n.t("capture.prepare") }),
        h(
          "ul",
          { class: "checklist", "data-testid": "capture-base-state" },
          BASE_STATE.map((key) => h("li", {}, icon("circle-check"), h("span", { text: guide(key, BASE_TEMPERATURE) }))),
        ),
      ]),
      mode === "verify_write"
        ? section(++n, i18n.t("capture.section.read_too"), [
            h("div", { class: "checkbox" }, readInput, h("label", { for: readId, text: i18n.t("capture.read_too") })),
          ])
        : null,
      showSource ? section(++n, i18n.t("capture.section.source"), [sourceView()]) : null,
      section(++n, i18n.t("capture.section.start"), [
        h(
          "ul",
          { class: "rule-list" },
          rules().map((key) => h("li", { text: i18n.t(key) })),
        ),
        h(
          "p",
          { class: "capture-duration" },
          icon("info-circle"),
          h("span", {
            text: i18n.t(mode === "energy" ? "capture.intro_energy" : "capture.intro_time", { baseline: BASELINE_S, window: WINDOW_S }),
          }),
        ),
        h("button", {
          type: "button",
          class: "btn btn-primary btn-large",
          "data-key": "capture-start",
          "data-testid": "capture-start",
          disabled: busy,
          text: i18n.t("capture.start"),
          onclick: () => void start(),
        }),
      ]),
      mode === "discover" ? hypothesesView() : null,
    ];
  }

  /**
   * "Check only the hypotheses": the discover steps of the profile's
   * hypotheses (same preparation and source as above) and the DPs to watch
   * in the raw DPS table. Nothing when the profile has none.
   * @returns {HTMLElement | null}
   */
  function hypothesesView() {
    const { steps, watch } = hypotheses;
    if (steps.length === 0 && watch.length === 0) {
      return null;
    }
    const titleId = uid("capture-hypotheses");
    const stepName = (/** @type {string} */ step) => i18n.functionName(step);
    return h(
      "section",
      { class: "card capture-section hypotheses", "aria-labelledby": titleId, "data-testid": "capture-hypotheses" },
      h("h2", { id: titleId, class: "section-title" }, icon("eye"), h("span", { text: i18n.t("capture.hypotheses.title") })),
      h("p", { class: "section-lead", text: i18n.t("capture.hypotheses.lead") }),
      steps.length
        ? h(
            "div",
            { class: "hypotheses-block" },
            h("h3", { text: i18n.t("capture.hypotheses.steps_title") }),
            h("p", { class: "field-hint", text: i18n.t("capture.hypotheses.steps_hint") }),
            h(
              "ul",
              { class: "hypotheses-steps", "data-testid": "capture-hypotheses-steps" },
              steps.map((step) => h("li", { class: "badge badge-info", text: stepName(step) })),
            ),
            h("button", {
              type: "button",
              class: "btn",
              "data-key": "capture-hypotheses-start",
              "data-testid": "capture-hypotheses-start",
              disabled: busy,
              text: i18n.t("capture.hypotheses.start"),
              onclick: () => void checkHypotheses(),
            }),
          )
        : null,
      watch.length
        ? h(
            "div",
            { class: "hypotheses-block" },
            h("h3", { text: i18n.t("capture.hypotheses.watch_title") }),
            h("p", { class: "field-hint", text: i18n.t("capture.hypotheses.watch_hint") }),
            h(
              "ul",
              { class: "hypotheses-watch", "data-testid": "capture-hypotheses-watch" },
              watch.map((item) => {
                const key = item.function.replace(/^features\./, "");
                const hintKey = `capture.hypotheses.watch.${key}`;
                const hint = i18n.has(hintKey) ? i18n.t(hintKey) : i18n.t("capture.hypotheses.watch.default");
                return h(
                  "li",
                  { class: "hypotheses-watch-item" },
                  h("strong", { text: i18n.functionName(item.function) }),
                  item.dp ? h("span", { class: "badge badge-muted", text: `DP ${item.dp}` }) : null,
                  h("span", { class: "field-hint", text: hint }),
                );
              }),
            ),
            h("a", { class: "btn btn-small", href: "#/diagnostics", "data-testid": "capture-hypotheses-dps", text: i18n.t("capture.hypotheses.open_dps") }),
          )
        : null,
    );
  }

  /** A discover session of only the hypotheses' steps. */
  async function checkHypotheses() {
    if (busy || hypotheses.steps.length === 0) {
      return;
    }
    mode = "discover";
    only = [...hypotheses.steps];
    await start();
  }

  async function loadHypotheses() {
    const result = await ctx.api.get(`/diagnostics/${segment(deviceId)}/hypotheses`);
    if (result.ok) {
      hypotheses = hypothesesOf(result.data);
      if (session === null) {
        draw();
      }
    }
  }

  /**
   * @param {CaptureSession} current
   * @returns {HTMLElement}
   */
  function progressView(current) {
    const progressId = uid("capture-progress");
    const prompt = current.current;
    return h(
      "div",
      { class: "capture-progress" },
      h(
        "div",
        { class: "progress-line" },
        h("p", {
          id: progressId,
          class: "step-counter",
          "data-testid": "capture-step-counter",
          text: i18n.t("capture.step_of", { n: Math.max(current.step, 0), m: current.total_steps }),
        }),
        prompt ? h("span", { class: "badge badge-function", text: i18n.functionName(prompt.function) }) : null,
      ),
      h("progress", {
        max: String(Math.max(current.total_steps, 1)),
        value: String(Math.max(current.step, 0)),
        "aria-labelledby": progressId,
      }),
    );
  }

  /**
   * The countdown of the baseline or of a sub-step window.
   * @param {string} title
   * @param {string} hint
   * @param {number} left
   * @param {number} total
   * @returns {HTMLElement}
   */
  function countdownView(title, hint, left, total) {
    return h(
      "div",
      { class: "watch-box", "data-testid": "capture-watching" },
      h("span", { class: "spinner" }, icon("loader-2")),
      h(
        "div",
        { class: "watch-text" },
        h("p", { class: "watch-title", text: title }),
        h("p", { class: "watch-hint", text: hint }),
      ),
      h(
        "div",
        { class: "watch-time" },
        h("span", { class: "countdown", text: i18n.t("capture.seconds_left", { s: left }) }),
        h("progress", { class: "watch-progress", max: String(Math.max(total, 1)), value: String(Math.max(total - left, 0)), "aria-hidden": "true" }),
      ),
    );
  }

  /**
   * @param {CaptureSession} current
   * @returns {(HTMLElement | null)[]}
   */
  function stepView(current) {
    const prompt = current.current;
    const waiting = current.status === "waiting_for_user";
    const confirming = current.status === "confirming";
    const windowS = current.status === "baseline" ? BASELINE_S : (prompt?.wait_s ?? WINDOW_S);
    const left = Math.max(0, windowS - Math.floor((ctx.timers.now() - phaseStartedAt) / 1000));
    const prefs = ctx.store.get().prefs;
    const unit = prefs.unit;
    /** @type {(HTMLElement | null)[]} */
    const card = [];
    if (current.status === "baseline") {
      card.push(
        h("p", { class: "eyebrow", text: i18n.t("capture.baseline_eyebrow") }),
        h("p", { class: "instruction", "data-testid": "capture-instruction", text: i18n.t("capture.baseline_title") }),
        countdownView(i18n.t("capture.baseline_watch"), i18n.t("capture.baseline"), left, windowS),
      );
    } else if (prompt) {
      const tag =
        prompt.kind === "setup" && !prompt.restore ? "capture.setup" : prompt.restore ? "capture.restore" : null;
      const how = prompt.write ? "gateway" : prompt.kind === "meter" ? "meter" : prompt.source;
      card.push(
        h(
          "div",
          { class: "eyebrow-line" },
          h("p", { class: "eyebrow", text: i18n.t("capture.what_now") }),
          tag ? h("span", { class: "badge badge-muted", text: i18n.t(tag) }) : null,
        ),
        h("p", {
          class: "instruction",
          "data-testid": "capture-instruction",
          text: guide(prompt.instruction ?? "", prompt.target, prompt.function),
        }),
        prompt.kind === "setup" || current.mode === "energy"
          ? null
          : h("p", { class: "how" }, icon(how === "gateway" ? "refresh" : "info-circle"), h("span", { text: i18n.t(`capture.with.${how}`) })),
      );
      if ((prompt.kind === "temperature" && waiting && !prompt.write) || (prompt.kind === "meter" && waiting)) {
        card.push(valueInput(prompt.kind, unit));
      }
      if (prompt.command_status && (confirming || current.status === "collecting")) {
        card.push(
          h("p", {
            class: "how",
            "data-testid": "capture-command-status",
            text: i18n.t("capture.command_status", { status: prompt.command_status }),
          }),
        );
      }
      if (current.status === "collecting") {
        card.push(countdownView(i18n.t("capture.watching"), i18n.t("capture.watching_hint"), left, windowS));
      } else if (waiting && prompt.kind !== "meter") {
        card.push(h("p", { class: "next-hint", text: i18n.t(prompt.write ? "capture.hint_send" : prompt.kind === "setup" ? "capture.hint_setup" : "capture.hint_done") }));
      }
    }
    if (current.status === "paused_offline") {
      card.push(
        h("p", { class: "notice" }, icon("wifi-off"), h("span", { text: i18n.t("capture.paused") })),
        h("button", {
          type: "button",
          class: "btn btn-primary",
          "data-key": "capture-resume",
          "data-testid": "capture-resume",
          disabled: busy,
          text: i18n.t("capture.resume"),
          onclick: () => void act("resume"),
        }),
      );
    }
    if (confirming) {
      card.push(
        h(
          "div",
          { class: "confirm-box" },
          h("p", { class: "confirm-question", text: i18n.t("capture.confirm_question") }),
          h(
            "div",
            { class: "step-actions", role: "group", "aria-label": i18n.t("capture.confirm_question") },
            CONFIRM_ANSWERS.map((answer) =>
              h("button", {
                type: "button",
                class: answer === "yes" ? "btn btn-primary" : "btn",
                "data-key": `capture-confirm-${answer}`,
                "data-testid": `capture-confirm-${answer}`,
                disabled: busy,
                text: i18n.t(`capture.confirm.${answer}`),
                onclick: () => void act("confirm", answer),
              }),
            ),
          ),
        ),
      );
    }
    const meter = prompt?.kind === "meter";
    const value = prompt ? doneValue(prompt.kind, typed, edited, unit) : null;
    const disabledStep = !waiting || busy;
    // While the wizard watches (baseline, a window) only "Stop and save" is offered.
    const watching = current.status === "baseline" || current.status === "collecting";
    const stepButtons = !confirming && !watching;
    card.push(
      h(
        "div",
        { class: "step-actions" },
        !stepButtons
          ? null
          : h("button", {
              type: "button",
              class: "btn btn-primary btn-large",
              "data-key": "capture-done",
              "data-testid": "capture-done",
              disabled: disabledStep || value === null,
              text: i18n.t(prompt?.write ? "capture.send" : "capture.done"),
              onclick: () => {
                const now = prompt ? doneValue(prompt.kind, typed, edited, unit) : null;
                if (now !== null) {
                  void act("done", now === "" ? undefined : now);
                }
              },
            }),
        meter && stepButtons
          ? h("button", {
              type: "button",
              class: "btn",
              "data-key": "capture-no-meter",
              "data-testid": "capture-no-meter",
              disabled: disabledStep,
              text: i18n.t("capture.no_meter"),
              onclick: () => void act("done"),
            })
          : null,
        !stepButtons
          ? null
          : h("button", {
              type: "button",
              class: "btn",
              "data-key": "capture-skip",
              "data-testid": "capture-skip",
              disabled: disabledStep,
              text: i18n.t("capture.skip"),
              onclick: () => void act("skip"),
            }),
        prompt && prompt.kind !== "setup" && !meter && current.mode !== "energy" && stepButtons
          ? h("button", {
              type: "button",
              class: "btn btn-quiet",
              "data-key": "capture-finish",
              "data-testid": "capture-finish-function",
              disabled: disabledStep,
              text: i18n.t("capture.finish_function"),
              onclick: () => void act("finish_function"),
            })
          : null,
        h("button", {
          type: "button",
          class: "btn btn-outline-danger push-end",
          "data-key": "capture-abort",
          "data-testid": "capture-abort",
          disabled: busy,
          text: i18n.t("capture.abort"),
          onclick: confirmAbort,
        }),
      ),
    );
    if (prompt?.before_at && !confirming) {
      card.push(h("p", { class: "fine-print", text: i18n.t("capture.before", { time: timeText(prompt.before_at, i18n.lang, true) ?? "" }) }));
    }
    const last = current.results[current.results.length - 1];
    return [
      h("div", { class: "card step-card", "data-status": current.status }, ...card),
      last
        ? h(
            "div",
            { class: "previous-step" },
            h("p", { class: "eyebrow", text: i18n.t("capture.previous") }),
            h("p", { class: "step-result", "data-testid": "capture-last-result" }, resultBadge(last), h("span", { text: resultLine(last) })),
          )
        : null,
    ];
  }

  /**
   * The temperature the user set, prefilled with the target of the script;
   * only an edited value is sent. The meter reading in kWh.
   * @param {string} kind
   * @param {"C" | "F"} unit
   * @returns {HTMLElement}
   */
  function valueInput(kind, unit) {
    const inputId = uid("capture-value");
    const input = h("input", {
      id: inputId,
      class: "input",
      type: "text",
      inputmode: "decimal",
      value: typed,
      "data-key": "capture-value",
      "data-testid": "capture-value",
      autocomplete: "off",
    });
    input.addEventListener("input", () => {
      typed = input.value;
      edited = true;
      const done = content.querySelector('[data-testid="capture-done"]');
      if (done instanceof HTMLButtonElement && session?.current) {
        done.disabled = busy || captureValue(kind, typed, unit) === null;
      }
    });
    const label =
      kind === "meter" ? i18n.t("capture.meter_input") : i18n.t("capture.temperature_input", { unit: unitSymbol(unit) });
    return h(
      "div",
      { class: "value-input" },
      h("label", { for: inputId, class: "field-label", text: label }),
      input,
    );
  }

  /**
   * @param {CaptureSession["results"][number]} result
   * @returns {HTMLElement}
   */
  function resultBadge(result) {
    const tone = resultTone(result);
    return h("span", { class: `badge badge-${tone}`, text: i18n.t(`capture.tone.${tone}`) });
  }

  /**
   * @param {CaptureSession} current
   * @returns {(HTMLElement | null)[]}
   */
  function summaryView(current) {
    const aborted = current.status === "aborted";
    const fileName = current.file ? current.file.split("/").pop() ?? current.file : null;
    const tableId = uid("capture-results");
    return [
      h(
        "div",
        { class: `card summary-card ${aborted ? "is-aborted" : "is-done"}` },
        h(
          "div",
          { class: "summary-head" },
          icon(aborted ? "alert-triangle" : "circle-check"),
          h(
            "div",
            {},
            h("h2", { text: i18n.t(`capture.finished_${aborted ? "aborted" : "completed"}`) }),
            h("p", {
              class: "section-lead",
              text: i18n.t(
                current.size_limit_reached ? "capture.size_limit" : current.complete ? "capture.complete_lead" : "capture.incomplete",
                { count: current.results.length },
              ),
            }),
          ),
        ),
        fileName ? h("p", { class: "file-line" }, h("span", { text: i18n.t("capture.file", { name: fileName }) })) : null,
        current.file ? h("p", { class: "fine-print", text: i18n.t("capture.file_where", { path: current.file }) }) : null,
        h(
          "a",
          {
            class: "btn btn-primary",
            href: `/api/v1/diagnostics/capture/${segment(current.capture_id)}/result`,
            download: true,
            "data-key": "capture-download",
            "data-testid": "capture-download",
          },
          icon("download"),
          h("span", { text: i18n.t("capture.download") }),
        ),
      ),
      current.energy ? energyView(current.energy) : null,
      h(
        "section",
        { class: "card", "aria-labelledby": tableId },
        h("h2", { id: tableId, text: i18n.t("capture.results_title") }),
        current.results.length === 0
          ? h("p", { class: "empty-text", "data-testid": "capture-summary", text: i18n.t("capture.no_results") })
          : h(
              "div",
              { class: "table-wrap" },
              h(
                "table",
                { class: "data-table", "data-testid": "capture-summary" },
                h(
                  "thead",
                  {},
                  h(
                    "tr",
                    {},
                    h("th", { scope: "col", text: i18n.t("capture.col.function") }),
                    h("th", { scope: "col", text: i18n.t("capture.col.source") }),
                    h("th", { scope: "col", text: i18n.t("capture.col.result") }),
                  ),
                ),
                h(
                  "tbody",
                  {},
                  current.results.map((result) =>
                    h(
                      "tr",
                      {},
                      h("td", { text: i18n.functionName(result.function) }),
                      h("td", { text: i18n.t(`capture.with.${result.source === "gateway" ? "gateway" : result.source}`) }),
                      h("td", {}, h("span", { class: "result-cell" }, resultBadge(result), h("span", { text: resultText(result) }))),
                    ),
                  ),
                ),
              ),
            ),
      ),
      ...(current.file ? proposalView(current) : []),
    ];
  }

  /**
   * A new verify session for only these functions (a read check with the
   * source chosen before; nothing is written by the gateway).
   * @param {string[]} names
   */
  async function verifyOnly(names) {
    if (busy) {
      return;
    }
    mode = "verify";
    only = names;
    await start();
  }

  async function compareWithProfile() {
    if (!session || busy) {
      return;
    }
    busy = true;
    draw();
    const result = await ctx.api.get(`/diagnostics/capture/${segment(session.capture_id)}/proposal`);
    busy = false;
    if (result.ok) {
      proposal = result.data;
      notice = null;
      ctx.announce(i18n.t("capture.compare.ready", { count: proposal?.findings.length ?? 0 }));
    } else {
      notice = i18n.error(result.code);
    }
    draw();
  }

  /** The "check only what is not checked" offer under the findings. @returns {HTMLElement | null} */
  function uncheckedView() {
    const names = uncheckedFunctions(proposal);
    if (names.length === 0) {
      return null;
    }
    return h(
      "div",
      { class: "verify-only", "data-testid": "capture-verify-only" },
      h("p", { text: i18n.t("capture.compare.unchecked_lead", { count: names.length }) }),
      h("button", {
        type: "button",
        class: "btn btn-primary",
        "data-key": "capture-verify-only",
        "data-testid": "capture-verify-only-button",
        disabled: busy,
        text: i18n.t("capture.compare.unchecked_button"),
        onclick: () => void verifyOnly(names),
      }),
    );
  }

  /**
   * @param {CaptureSession} current
   * @returns {(HTMLElement | null)[]}
   */
  function proposalView(current) {
    const titleId = uid("capture-compare");
    if (!proposal) {
      return [
        h(
          "section",
          { class: "card", "aria-labelledby": titleId },
          h("h2", { id: titleId, text: i18n.t("capture.compare.next") }),
          h("p", { class: "section-lead", text: i18n.t("capture.compare.lead") }),
          h("button", {
            type: "button",
            class: "btn",
            "data-key": "capture-compare",
            "data-testid": "capture-compare",
            disabled: busy,
            text: i18n.t("capture.compare.button"),
            onclick: () => void compareWithProfile(),
          }),
        ),
      ];
    }
    const title = proposal.base_profile_id
      ? i18n.t("capture.compare.title", { profile: proposal.base_profile_id })
      : i18n.t("capture.compare.title_new");
    return [
      h(
        "section",
        { class: "card", "aria-labelledby": titleId },
        h("h2", { id: titleId, text: title }),
        proposal.findings.length === 0
          ? h("p", { text: i18n.t("capture.compare.none") })
          : h(
              "ul",
              { class: "finding-list", "data-testid": "capture-findings" },
              proposal.findings.map((finding) => {
                const tone = FINDING_TONES[finding.kind] ?? "muted";
                return h(
                  "li",
                  { "data-kind": finding.kind },
                  h("span", { class: `badge badge-${tone}`, text: i18n.t(`capture.finding.${finding.kind}`) }),
                  h("span", {
                    text: i18n.t(`capture.compare.${finding.kind}`, {
                      function: i18n.functionName(finding.function),
                      values: finding.values.join(", ") || "-",
                      detail: finding.detail || "-",
                    }),
                  }),
                );
              }),
            ),
        proposal.issues.length > 0
          ? h("p", { class: "notice" }, icon("alert-triangle"), h("span", { text: i18n.t("capture.compare.issues", { issues: proposal.issues.join("; ") }) }))
          : null,
        uncheckedView(),
        h("p", { class: "fine-print", text: i18n.t("capture.compare.hint") }),
        h(
          "a",
          {
            class: "btn",
            href: `/api/v1/diagnostics/capture/${segment(current.capture_id)}/proposal?format=yaml`,
            download: true,
            "data-key": "capture-proposal-download",
            "data-testid": "capture-proposal-download",
          },
          icon("download"),
          h("span", { text: i18n.t("capture.compare.download") }),
        ),
      ),
    ];
  }

  /**
   * @param {NonNullable<CaptureSession["energy"]>} energy
   * @returns {HTMLElement}
   */
  function energyView(energy) {
    const titleId = uid("capture-energy");
    const lines = energy.candidates.map((candidate) =>
      h("li", {
        text: i18n.t(`capture.energy.${candidate.kind}`, {
          dp: candidate.dp,
          rise: candidate.load.rise,
          scale: candidate.scale === null ? "?" : String(candidate.scale),
        }),
      }),
    );
    return h(
      "section",
      { class: "card energy-report", "data-testid": "capture-energy", "aria-labelledby": titleId },
      h("h2", { id: titleId, text: i18n.t("capture.energy.title") }),
      energy.meter_kwh === null
        ? h("p", { text: i18n.t("capture.energy.no_meter") })
        : h("p", {
            text: i18n.t(energy.meter_window === "load" ? "capture.energy.meter" : "capture.energy.meter_all", {
              kwh: energy.meter_kwh,
            }),
          }),
      lines.length > 0 ? h("ul", { class: "rule-list" }, lines) : h("p", { text: i18n.t("capture.energy.none") }),
      h("p", { class: "fine-print", text: i18n.t("capture.energy.next") }),
    );
  }

  function draw() {
    const current = session;
    const activeMode = sessionMode(current);
    const profile = current?.profile_id ?? findDevice(ctx.store.get(), deviceId)?.profile_id ?? null;
    heading.textContent = i18n.t(`capture.title.${activeMode}`);
    render(subtitle, () => [
      icon("air-conditioning"),
      h("span", { class: "capture-device", text: i18n.t("capture.device", { name: deviceName() }) }),
      profile ? h("span", { class: "badge badge-muted", text: i18n.t("capture.profile", { profile }) }) : null,
    ]);
    render(content, () => [
      notice
        ? h("p", { class: "notice notice-danger", role: "alert", "data-testid": "capture-notice" }, icon("alert-triangle"), h("span", { text: notice }))
        : null,
      ...(current === null
        ? startView()
        : FINISHED.has(current.status)
          ? summaryView(current)
          : [progressView(current), ...stepView(current)]),
    ]);
    ctx.timers.clearTimeout(tickTimer);
    if (current && (current.status === "baseline" || current.status === "collecting")) {
      tickTimer = ctx.timers.setTimeout(draw, 1000);
    }
  }

  async function restore() {
    const known = ctx.memory.get(`capture:${deviceId}`);
    if (!known) {
      draw();
      return;
    }
    const result = await ctx.api.get(`/diagnostics/capture/${segment(known)}`);
    if (result.ok) {
      setSession(result.data);
    } else {
      ctx.memory.delete(`capture:${deviceId}`);
      notice = i18n.t("capture.missing");
      draw();
    }
  }

  void restore();
  void loadHypotheses();

  return {
    el,
    title: i18n.t("capture.title"),
    /** @param {AppState} state */
    update(state) {
      const live = /** @type {CaptureSession | null} */ (state.capture);
      if (live && session && live.capture_id === session.capture_id && JSON.stringify(live) !== JSON.stringify(session)) {
        setSession(live);
      }
    },
    focusTarget() {
      const done = content.querySelector('[data-testid="capture-done"], [data-testid="capture-start"]');
      return done instanceof HTMLElement ? done : heading;
    },
    destroy() {
      ctx.timers.clearTimeout(tickTimer);
    },
  };
}
