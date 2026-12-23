// CommandDispatcher (BR4.3, BR4.4, BR4.7, BR4.8, BR4.9, BR4.10).
//
// - Temperature +/- and slider arrows: `queue` collects the changes of one
//   device and sends them 600 ms after the last one. A slider dragged with
//   the pointer uses `hold` and is sent by `flush` when it is released.
// - Power, mode and the other selectors: `sendNow` sends at once, together
//   with the changes collected for that device.
// - Each device has its own collection and timer; nothing waits for another
//   device. The browser makes the `command_id` (UUID) and retries a network
//   failure once with the same id.
// - A sent value stays pending until `command_result` with its id. Only
//   `confirmed` keeps it (and `held`: the unit is off, the gateway keeps the
//   value until it is on); every other result, an error answer and no result
//   after `command_confirm_s` + 5 s bring back the confirmed value with a
//   message for 8 s or until the next interaction with the device.

import { segment } from "./api.js";

/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("./api.js").ApiClient} ApiClient */
/** @typedef {import("./store.js").Store<AppState>} AppStore */
/** @typedef {import("./timers.js").Timers} Timers */
/**
 * @typedef {object} Outstanding
 * @property {string} deviceId
 * @property {Record<string, unknown>} changes
 * @property {unknown} timer
 * @property {boolean} accepted
 */

export const DEBOUNCE_MS = 600;
export const MESSAGE_MS = 8000;
export const CONFIRM_MARGIN_S = 5;

/** `command_result.status` -> message key; `confirmed` and `duplicate` have none. */
export const RESULT_MESSAGES = Object.freeze({
  timeout: "cmd.timeout",
  rejected_unconfirmed_function: "cmd.unconfirmed",
  device_offline: "cmd.offline",
  invalid: "cmd.invalid",
});

/** Error `code` of `POST /devices/{id}/commands` -> message key. */
export const ERROR_MESSAGES = Object.freeze({
  device_offline: "cmd.offline",
  unconfirmed_function: "cmd.unconfirmed",
  out_of_range: "cmd.out_of_range",
  not_found: "cmd.not_found",
  rate_limited: "cmd.rate_limited",
  validation_error: "cmd.invalid",
  network: "cmd.network",
});

export class CommandDispatcher {
  /**
   * @param {{
   *   api: Pick<ApiClient, "post">,
   *   store: AppStore,
   *   timers: Timers,
   *   newId: () => string,
   *   announce?: (deviceId: string, key: string) => void,
   *   debounceMs?: number
   * }} options
   */
  constructor(options) {
    this.api = options.api;
    this.store = options.store;
    this.timers = options.timers;
    this.newId = options.newId;
    this.announce = options.announce ?? (() => {});
    this.debounceMs = options.debounceMs ?? DEBOUNCE_MS;
    /** @type {Map<string, Record<string, unknown>>} */
    this.collected = new Map();
    /** @type {Map<string, unknown>} */
    this.debounce = new Map();
    /** @type {Map<string, Outstanding>} */
    this.outstanding = new Map();
    /** @type {Set<string>} */
    this.sentIds = new Set();
    /** @type {Map<string, unknown>} */
    this.messageTimers = new Map();
  }

  /**
   * Collect a change and send it after the debounce time.
   * @param {string} deviceId
   * @param {string} field
   * @param {unknown} value
   */
  queue(deviceId, field, value) {
    this.collect(deviceId, field, value);
    this.cancelDebounce(deviceId);
    this.debounce.set(
      deviceId,
      this.timers.setTimeout(() => {
        this.debounce.delete(deviceId);
        void this.flush(deviceId);
      }, this.debounceMs),
    );
  }

  /**
   * Collect a change without a timer (slider dragged with the pointer).
   * @param {string} deviceId
   * @param {string} field
   * @param {unknown} value
   */
  hold(deviceId, field, value) {
    this.collect(deviceId, field, value);
    this.cancelDebounce(deviceId);
  }

  /**
   * Send a change at once with everything collected for the device.
   * @param {string} deviceId
   * @param {string} field
   * @param {unknown} value
   * @returns {Promise<void>}
   */
  sendNow(deviceId, field, value) {
    this.collect(deviceId, field, value);
    return this.flush(deviceId);
  }

  /**
   * @param {string} deviceId
   * @param {string} field
   * @param {unknown} value
   */
  collect(deviceId, field, value) {
    this.clearMessage(deviceId);
    const changes = this.collected.get(deviceId) ?? {};
    changes[field] = value;
    this.collected.set(deviceId, changes);
    this.setPending(deviceId, { [field]: value }, null);
  }

  /** @param {string} deviceId */
  cancelDebounce(deviceId) {
    if (this.debounce.has(deviceId)) {
      this.timers.clearTimeout(this.debounce.get(deviceId));
      this.debounce.delete(deviceId);
    }
  }

  /**
   * Send the collected changes of a device now.
   * @param {string} deviceId
   * @returns {Promise<void>}
   */
  async flush(deviceId) {
    this.cancelDebounce(deviceId);
    const changes = this.collected.get(deviceId);
    this.collected.delete(deviceId);
    if (!changes || Object.keys(changes).length === 0) {
      return;
    }
    const commandId = this.newId();
    this.sentIds.add(commandId);
    this.setPending(deviceId, changes, commandId);
    /** @type {Outstanding} */
    const entry = { deviceId, changes, timer: null, accepted: false };
    this.outstanding.set(commandId, entry);
    this.announce(deviceId, "cmd.waiting");
    const path = `/devices/${segment(deviceId)}/commands`;
    const body = { command_id: commandId, changes };
    let result = await this.api.post(path, body);
    if (result.status === 0) {
      result = await this.api.post(path, body);
    }
    if (!this.outstanding.has(commandId)) {
      return;
    }
    if (result.ok) {
      entry.accepted = true;
      const confirmS = this.store.get().commandConfirmS + CONFIRM_MARGIN_S;
      entry.timer = this.timers.setTimeout(() => this.expire(commandId), confirmS * 1000);
      return;
    }
    const key = ERROR_MESSAGES[/** @type {keyof typeof ERROR_MESSAGES} */ (result.code)];
    this.finish(commandId, key ?? "cmd.failed");
  }

  /**
   * An SSE `command_result`.
   * @param {{ command_id?: string, status?: string, superseded_by?: string }} data
   */
  onResult(data) {
    const commandId = data.command_id ?? "";
    if (!this.outstanding.has(commandId) || data.status === "duplicate") {
      return;
    }
    if (data.status === "confirmed") {
      this.finish(commandId, null, "cmd.confirmed");
      return;
    }
    if (data.status === "held") {
      this.finish(commandId, null, "cmd.held");
      return;
    }
    if (data.status === "superseded") {
      const by = data.superseded_by;
      if (by && this.sentIds.has(by)) {
        this.finish(commandId, null);
      } else {
        this.finish(commandId, by ? "cmd.superseded_other" : "cmd.superseded_external");
      }
      return;
    }
    const key = RESULT_MESSAGES[/** @type {keyof typeof RESULT_MESSAGES} */ (data.status)];
    this.finish(commandId, key ?? "cmd.failed");
  }

  /** @param {string} commandId */
  expire(commandId) {
    if (this.outstanding.has(commandId)) {
      this.finish(commandId, "cmd.timeout");
    }
  }

  /**
   * End a command: drop its pending fields, show a message when given.
   * @param {string} commandId
   * @param {string | null} messageKey
   * @param {string} [announceKey]
   */
  finish(commandId, messageKey, announceKey) {
    const entry = this.outstanding.get(commandId);
    if (!entry) {
      return;
    }
    this.outstanding.delete(commandId);
    if (entry.timer !== null) {
      this.timers.clearTimeout(entry.timer);
    }
    this.dropPending(entry.deviceId, commandId);
    if (messageKey) {
      this.showMessage(entry.deviceId, messageKey);
      this.announce(entry.deviceId, messageKey);
    } else if (announceKey) {
      this.announce(entry.deviceId, announceKey);
    }
  }

  /**
   * @param {string} deviceId
   * @param {Record<string, unknown>} changes
   * @param {string | null} commandId
   */
  setPending(deviceId, changes, commandId) {
    this.store.update((state) => {
      const fields = { ...(state.pending[deviceId] ?? {}) };
      for (const [field, value] of Object.entries(changes)) {
        fields[field] = { value, commandId };
      }
      return { ...state, pending: { ...state.pending, [deviceId]: fields } };
    });
  }

  /**
   * Remove the pending fields owned by `commandId`; a newer command keeps its own.
   * @param {string} deviceId
   * @param {string} commandId
   */
  dropPending(deviceId, commandId) {
    this.store.update((state) => {
      const fields = { ...(state.pending[deviceId] ?? {}) };
      let changed = false;
      for (const [field, item] of Object.entries(fields)) {
        if (item.commandId === commandId) {
          delete fields[field];
          changed = true;
        }
      }
      return changed ? { ...state, pending: { ...state.pending, [deviceId]: fields } } : state;
    });
  }

  /**
   * @param {string} deviceId
   * @param {string} key
   */
  showMessage(deviceId, key) {
    const until = this.timers.now() + MESSAGE_MS;
    const message = { key, until };
    this.store.update((state) => ({
      ...state,
      messages: { ...state.messages, [deviceId]: message },
    }));
    this.timers.clearTimeout(this.messageTimers.get(deviceId));
    this.messageTimers.set(
      deviceId,
      this.timers.setTimeout(() => {
        if (this.store.get().messages[deviceId] === message) {
          this.clearMessage(deviceId);
        }
      }, MESSAGE_MS),
    );
  }

  /** @param {string} deviceId */
  clearMessage(deviceId) {
    if (!(deviceId in this.store.get().messages)) {
      return;
    }
    this.store.update((state) => {
      const messages = { ...state.messages };
      delete messages[deviceId];
      return { ...state, messages };
    });
  }

  /** Forget every command (logout, BR3.3). */
  reset() {
    for (const handle of this.debounce.values()) {
      this.timers.clearTimeout(handle);
    }
    for (const entry of this.outstanding.values()) {
      this.timers.clearTimeout(entry.timer);
    }
    for (const handle of this.messageTimers.values()) {
      this.timers.clearTimeout(handle);
    }
    this.debounce.clear();
    this.collected.clear();
    this.outstanding.clear();
    this.messageTimers.clear();
    this.store.update((state) => ({ ...state, pending: {}, messages: {} }));
  }
}
