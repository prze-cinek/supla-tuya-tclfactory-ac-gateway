// S6 CaptureWizardScreen (WF8, BR7.2-BR7.4): the U3 model through the shared
// engine. "Krok N z M" counts function x source sub-steps. Only the start,
// the sub-step changes and the results are announced, never every second.

import { openConfirmDialog } from "../components/dialog.js";
import { h, icon, render, timeText, uid } from "../components/dom.js";
import { segment } from "../services/api.js";
import { findDevice } from "../services/state.js";
import { toCelsius, unitSymbol } from "../services/units.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/**
 * @typedef {{
 *   capture_id: string, device_id: string, status: string, step: number, total_steps: number,
 *   current: { function: string, source: string, value_index: number, kind: string, before_at: string | null } | null,
 *   complete: boolean, size_limit_reached: boolean, results: { function: string, source: string, status: string, changed_dps: string[] }[],
 *   file: string | null
 * }} CaptureSession
 */

export const BASELINE_S = 30;
export const WINDOW_S = 15;
export const MAX_VALUE_LENGTH = 64;
const FINISHED = new Set(["completed", "aborted"]);

/**
 * The value sent with `done`: trimmed text for a named value, degrees C for
 * the temperature (BR7.2, BR8.2); `null` when the input is not usable.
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
    return text !== "" && text.length <= MAX_VALUE_LENGTH ? text : null;
  }
  return "";
}

/**
 * @param {AppContext} ctx
 * @param {string[]} params
 * @returns {Screen}
 */
export function createCaptureScreen(ctx, params) {
  const { i18n } = ctx;
  const deviceId = params[0] ?? "";
  const heading = h("h1", { tabindex: "-1", text: i18n.t("capture.title") });
  const content = h("div", { class: "capture-content", "data-testid": "capture-content" });
  const el = h("section", { class: "screen capture-screen" }, heading, content);
  /** @type {CaptureSession | null} */
  let session = null;
  /** @type {string | null} */
  let notice = null;
  let typed = "";
  let busy = false;
  let phaseStartedAt = 0;
  let lastPhase = "";
  /** @type {unknown} */
  let tickTimer = null;

  /** @returns {string} */
  function deviceName() {
    return findDevice(ctx.store.get(), deviceId)?.name ?? deviceId;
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
    if (next.status === "waiting_for_user" && next.current) {
      ctx.announce(i18n.t("capture.step_of", { n: next.step, m: next.total_steps }));
    } else if (next.status === "baseline") {
      ctx.announce(i18n.t("capture.baseline"));
    } else if (FINISHED.has(next.status)) {
      ctx.announce(i18n.t(`capture.finished_${next.status}`));
    }
  }

  /** @param {CaptureSession["results"][number]} result */
  function resultText(result) {
    if (result.changed_dps.length > 0) {
      return i18n.t("capture.result_dps", { dps: result.changed_dps.join(", ") });
    }
    return i18n.value("capture_status", result.status);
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
      typed = "";
      setSession(result.data);
    } else {
      notice = result.status === 404 ? i18n.t("capture.missing") : i18n.error(result.code);
      draw();
    }
  }

  async function start() {
    busy = true;
    draw();
    const result = await ctx.api.post(`/diagnostics/${segment(deviceId)}/capture`, {
      language: ctx.store.get().prefs.lang,
    });
    busy = false;
    if (result.ok) {
      notice = null;
      setSession(result.data);
      return;
    }
    notice = result.code === "capture_active" ? i18n.t("capture.active") : i18n.error(result.code);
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

  /** @returns {HTMLElement[]} */
  function startView() {
    return [
      h("p", { text: i18n.t("capture.intro", { name: deviceName() }) }),
      h("p", { text: i18n.t("capture.intro_time", { baseline: BASELINE_S, window: WINDOW_S }) }),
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
    const timed = current.status === "baseline" || current.status === "collecting";
    const left = Math.max(
      0,
      (current.status === "baseline" ? BASELINE_S : WINDOW_S) - Math.floor((ctx.timers.now() - phaseStartedAt) / 1000),
    );
    const unit = ctx.store.get().prefs.unit;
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
        h("p", {
          "data-testid": "capture-instruction",
          text: i18n.t(`capture.instruction_${prompt.kind}`, { function: functionLabel, source: sourceLabel }),
        }),
      );
      if (prompt.kind !== "change" && waiting) {
        parts.push(valueInput(prompt.kind, prompt.function, unit));
      }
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
    const value = prompt ? captureValue(prompt.kind, typed, unit) : null;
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
          text: i18n.t("capture.done"),
          onclick: () => void act("done", value ?? undefined),
        }),
        h("button", {
          type: "button",
          class: "btn",
          "data-key": "capture-skip",
          "data-testid": "capture-skip",
          disabled: disabledStep,
          text: i18n.t("capture.skip"),
          onclick: () => void act("skip"),
        }),
        prompt?.kind === "value"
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
   * @param {string} kind
   * @param {string} functionName
   * @param {"C" | "F"} unit
   * @returns {HTMLElement}
   */
  function valueInput(kind, functionName, unit) {
    const inputId = uid("capture-value");
    const input = h("input", {
      id: inputId,
      class: "input",
      type: kind === "temperature" ? "number" : "text",
      step: kind === "temperature" ? "0.5" : null,
      maxlength: kind === "value" ? String(MAX_VALUE_LENGTH) : null,
      value: typed,
      "data-key": "capture-value",
      "data-testid": "capture-value",
      autocomplete: "off",
    });
    input.addEventListener("input", () => {
      typed = input.value;
      const done = content.querySelector('[data-testid="capture-done"]');
      if (done instanceof HTMLButtonElement && session?.current) {
        done.disabled = busy || captureValue(session.current.kind, typed, unit) === null;
      }
    });
    const label = kind === "temperature" ? i18n.t("capture.temperature_input", { unit: unitSymbol(unit) }) : i18n.t("capture.value_input");
    const values = findDevice(ctx.store.get(), deviceId)?.capabilities[functionName]?.values ?? [];
    const quick = values.map((value) =>
      h("button", {
        type: "button",
        class: "btn btn-small",
        "data-key": `capture-quick-${value}`,
        text: value,
        onclick: () => {
          typed = value;
          draw();
        },
      }),
    );
    return h(
      "div",
      { class: "value-input" },
      h("label", { for: inputId, class: "field-label", text: label }),
      input,
      quick.length > 0 && kind === "value" ? h("div", { class: "quick-values" }, quick) : null,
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
    ];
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
