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
 *   energy?: { meter_load_kwh: number | null, load_s: number,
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
const VALUE_GROUPS = { mode: "mode", fan_speed: "fan", "features.fresh_fan": "fan", swing: "swing" };
export const BASE_STATE = ["base_power", "base_mode", "base_temperature", "base_fan", "base_swing", "base_extras", "base_fresh"];
const FINISHED = new Set(["completed", "aborted"]);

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
  return t(`capture_guide.${instruction}`, { value, function: fn ? label("function", fn) : "" });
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
  const content = h("div", { class: "capture-content", "data-testid": "capture-content" });
  const el = h("section", { class: "screen capture-screen" }, heading, content);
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
    const result = await ctx.api.post(`/diagnostics/${segment(deviceId)}/capture`, body);
    busy = false;
    if (result.ok) {
      notice = null;
      setSession(result.data);
      return;
    }
    if (result.code === "capture_active") {
      notice = i18n.t("capture.active");
    } else if (result.status === 422 && result.field === "no_profile") {
      notice = i18n.t("capture.no_profile");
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

  /** @returns {HTMLElement} */
  function modeView() {
    const modeId = uid("capture-mode");
    const profile = findDevice(ctx.store.get(), deviceId)?.profile_id ?? "-";
    return h(
      "fieldset",
      { class: "capture-mode", "aria-labelledby": modeId },
      h("legend", { id: modeId, text: i18n.t("capture.mode_label") }),
      MODES.map((choice) => {
        const id = uid(`capture-mode-${choice}`);
        const input = h("input", {
          id,
          type: "radio",
          name: "capture-mode",
          value: choice,
          checked: choice === mode,
          "data-testid": `capture-mode-${choice}`,
        });
        input.addEventListener("change", () => {
          mode = choice;
          draw();
        });
        return h(
          "div",
          { class: "radio" },
          input,
          h("label", { for: id, text: i18n.t(`capture.mode.${choice}`, { profile }) }),
        );
      }),
    );
  }

  /** @returns {(HTMLElement | null)[]} */
  function startView() {
    const sourceId = uid("capture-source");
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
    return [
      h("p", { text: i18n.t("capture.intro", { name: deviceName() }) }),
      modeView(),
      h("p", { text: i18n.t(mode === "energy" ? "capture.intro_energy" : "capture.intro_time", { baseline: BASELINE_S, window: WINDOW_S }) }),
      h("h2", { text: i18n.t("capture.prepare") }),
      h(
        "ul",
        { class: "base-state", "data-testid": "capture-base-state" },
        BASE_STATE.map((key) => h("li", { text: guide(key, BASE_TEMPERATURE) })),
      ),
      h("p", { text: i18n.t(mode === "verify_write" ? "capture.rules_write" : "capture.rules") }),
      mode === "verify_write"
        ? h("div", { class: "checkbox" }, readInput, h("label", { for: readId, text: i18n.t("capture.read_too") }))
        : null,
      showSource
        ? h(
        "fieldset",
        { class: "capture-source", "aria-labelledby": sourceId },
        h("legend", { id: sourceId, text: i18n.t("capture.source_label") }),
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
          return h("div", { class: "radio" }, input, h("label", { for: id, text: i18n.t(`capture.source.${choice}`) }));
        }),
      )
        : null,
      h("button", {
        type: "button",
        class: "btn btn-primary",
        "data-key": "capture-start",
        "data-testid": "capture-start",
        disabled: busy,
        text: i18n.t("capture.start"),
        onclick: () => void start(),
      }),
    ];
  }

  /**
   * @param {CaptureSession} current
   * @returns {HTMLElement}
   */
  function progressView(current) {
    const progressId = uid("capture-progress");
    return h(
      "div",
      { class: "capture-progress" },
      h("p", {
        id: progressId,
        class: "step-counter",
        "data-testid": "capture-step-counter",
        text: i18n.t("capture.step_of", { n: Math.max(current.step, 0), m: current.total_steps }),
      }),
      h("progress", {
        max: String(Math.max(current.total_steps, 1)),
        value: String(Math.max(current.step, 0)),
        "aria-labelledby": progressId,
      }),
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
    const timed = current.status === "baseline" || current.status === "collecting";
    const windowS = current.status === "baseline" ? BASELINE_S : (prompt?.wait_s ?? WINDOW_S);
    const left = Math.max(0, windowS - Math.floor((ctx.timers.now() - phaseStartedAt) / 1000));
    const prefs = ctx.store.get().prefs;
    const unit = prefs.unit;
    /** @type {(HTMLElement | null)[]} */
    const parts = [];
    if (current.status === "baseline") {
      parts.push(h("p", { class: "notice", text: i18n.t("capture.baseline") }));
    }
    if (prompt) {
      const functionLabel = i18n.value("function", prompt.function);
      const sourceLabel = i18n.value("capture_source", prompt.source);
      parts.push(
        prompt.before_at
          ? h("p", { text: i18n.t("capture.before", { time: timeText(prompt.before_at, i18n.lang, true) ?? "" }) })
          : null,
        h("h2", { text: i18n.t("capture.function", { name: functionLabel }) }),
        prompt.kind === "setup" || prompt.restore
          ? h("p", { class: "tag", text: i18n.t(prompt.kind === "setup" ? "capture.setup" : "capture.restore") })
          : null,
        prompt.kind === "setup" || prompt.kind === "meter" || prompt.kind === "observe"
          ? null
          : h("p", { text: i18n.t("capture.now_with", { source: sourceLabel }) }),
        h("p", {
          class: "instruction",
          "data-testid": "capture-instruction",
          text: guide(prompt.instruction ?? "", prompt.target, prompt.function),
        }),
      );
      if (prompt.kind === "temperature" && waiting && !prompt.write) {
        parts.push(valueInput(prompt.kind, unit));
      }
      if (prompt.kind === "meter" && waiting) {
        parts.push(valueInput(prompt.kind, unit));
      }
      if (prompt.command_status && (confirming || current.status === "collecting")) {
        parts.push(
          h("p", {
            "data-testid": "capture-command-status",
            text: i18n.t("capture.command_status", { status: prompt.command_status }),
          }),
        );
      }
    }
    if (confirming) {
      parts.push(
        h("p", { class: "notice", text: i18n.t("capture.confirm_question") }),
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
      );
    }
    if (timed) {
      parts.push(h("p", { class: "countdown", text: i18n.t("capture.seconds_left", { s: left }) }));
    }
    if (current.status === "paused_offline") {
      parts.push(
        h("p", { class: "cmd-message" }, icon("wifi-off"), h("span", { text: i18n.t("capture.paused") })),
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
    const meter = prompt?.kind === "meter";
    const value = prompt ? (edited || meter ? captureValue(prompt.kind, typed, unit) : "") : null;
    const disabledStep = !waiting || busy;
    parts.push(
      h(
        "div",
        { class: "step-actions" },
        h("button", {
          type: "button",
          class: "btn btn-primary",
          "data-key": "capture-done",
          "data-testid": "capture-done",
          disabled: disabledStep || value === null,
          text: i18n.t(prompt?.write ? "capture.send" : "capture.done"),
          onclick: () => void act("done", value === null || value === "" ? undefined : value),
        }),
        meter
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
        h("button", {
          type: "button",
          class: "btn",
          "data-key": "capture-skip",
          "data-testid": "capture-skip",
          disabled: disabledStep,
          text: i18n.t("capture.skip"),
          onclick: () => void act("skip"),
        }),
        prompt && prompt.kind !== "setup" && !meter && current.mode !== "energy"
          ? h("button", {
              type: "button",
              class: "btn",
              "data-key": "capture-finish",
              "data-testid": "capture-finish-function",
              disabled: disabledStep,
              text: i18n.t("capture.finish_function"),
              onclick: () => void act("finish_function"),
            })
          : null,
        h("button", {
          type: "button",
          class: "btn btn-danger",
          "data-key": "capture-abort",
          "data-testid": "capture-abort",
          disabled: busy,
          text: i18n.t("capture.abort"),
          onclick: confirmAbort,
        }),
      ),
    );
    const last = current.results[current.results.length - 1];
    if (last) {
      parts.push(h("p", { class: "step-result", "data-testid": "capture-last-result", text: resultText(last) }));
    }
    return parts;
  }

  /**
   * The temperature the user set, prefilled with the target of the script;
   * only an edited value is sent.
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
   * @param {CaptureSession} current
   * @returns {(HTMLElement | null)[]}
   */
  function summaryView(current) {
    const incomplete = !current.complete;
    return [
      h("h2", { text: i18n.t(`capture.finished_${current.status === "aborted" ? "aborted" : "completed"}`) }),
      incomplete
        ? h("p", { class: "notice", text: i18n.t(current.size_limit_reached ? "capture.size_limit" : "capture.incomplete") })
        : null,
      h(
        "ul",
        { class: "result-list", "data-testid": "capture-summary" },
        current.results.map((result) =>
          h("li", {
            text: `${i18n.value("function", result.function)} (${i18n.value("capture_source", result.source)}): ${resultText(result)}`,
          }),
        ),
      ),
      current.energy ? energyView(current.energy) : null,
      current.file ? h("p", { text: i18n.t("capture.file", { path: current.file }) }) : null,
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
      ...(current.file ? proposalView(current) : []),
    ];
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

  /**
   * @param {CaptureSession} current
   * @returns {(HTMLElement | null)[]}
   */
  function proposalView(current) {
    if (!proposal) {
      return [
        h("button", {
          type: "button",
          class: "btn",
          "data-key": "capture-compare",
          "data-testid": "capture-compare",
          disabled: busy,
          text: i18n.t("capture.compare.button"),
          onclick: () => void compareWithProfile(),
        }),
      ];
    }
    const title = proposal.base_profile_id
      ? i18n.t("capture.compare.title", { profile: proposal.base_profile_id })
      : i18n.t("capture.compare.title_new");
    return [
      h("h3", { text: title }),
      proposal.findings.length === 0
        ? h("p", { text: i18n.t("capture.compare.none") })
        : h(
            "ul",
            { class: "result-list", "data-testid": "capture-findings" },
            proposal.findings.map((finding) =>
              h("li", {
                "data-kind": finding.kind,
                text: i18n.t(`capture.compare.${finding.kind}`, {
                  function: i18n.value("function", finding.function),
                  values: finding.values.join(", ") || "-",
                  detail: finding.detail || "-",
                }),
              }),
            ),
          ),
      proposal.issues.length > 0
        ? h("p", { class: "notice", text: i18n.t("capture.compare.issues", { issues: proposal.issues.join("; ") }) })
        : null,
      h("p", { class: "hint", text: i18n.t("capture.compare.hint") }),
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
    ];
  }

  /**
   * @param {NonNullable<CaptureSession["energy"]>} energy
   * @returns {HTMLElement}
   */
  function energyView(energy) {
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
      "div",
      { class: "energy-report", "data-testid": "capture-energy" },
      h("h3", { text: i18n.t("capture.energy.title") }),
      energy.meter_load_kwh === null
        ? h("p", { text: i18n.t("capture.energy.no_meter") })
        : h("p", { text: i18n.t("capture.energy.meter", { kwh: energy.meter_load_kwh }) }),
      lines.length > 0 ? h("ul", {}, lines) : h("p", { text: i18n.t("capture.energy.none") }),
      h("p", { class: "hint", text: i18n.t("capture.energy.next") }),
    );
  }

  function draw() {
    const current = session;
    render(content, () => [
      h("p", { class: "capture-device", text: deviceName() }),
      notice ? h("p", { class: "cmd-message", role: "alert", "data-testid": "capture-notice", text: notice }) : null,
      ...(current === null
        ? startView()
        : [progressView(current), ...(FINISHED.has(current.status) ? summaryView(current) : stepView(current))]),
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
