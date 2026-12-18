// Test doubles of the panel JS tests: a manual clock, a scripted API and a
// fake EventSource. No real timers and no network (unit-test-instructions.md).

import { Store } from "../../gateway/panel/static/js/services/store.js";
import { initialState } from "../../gateway/panel/static/js/services/state.js";

/** Let pending promise callbacks run. */
export async function flush() {
  for (let i = 0; i < 5; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

export class FakeTimers {
  constructor() {
    this.time = 0;
    this.seq = 0;
    /** @type {{ id: number, at: number, fn: () => void }[]} */
    this.queue = [];
  }

  now() {
    return this.time;
  }

  setTimeout(fn, ms) {
    this.seq += 1;
    this.queue.push({ id: this.seq, at: this.time + ms, fn });
    return this.seq;
  }

  clearTimeout(id) {
    this.queue = this.queue.filter((item) => item.id !== id);
  }

  pending() {
    return this.queue.length;
  }

  /** Move the clock and run every timer that is due, in order. */
  async advance(ms) {
    const end = this.time + ms;
    for (;;) {
      this.queue.sort((a, b) => a.at - b.at || a.id - b.id);
      const next = this.queue[0];
      if (!next || next.at > end) {
        break;
      }
      this.queue.shift();
      this.time = next.at;
      next.fn();
      await flush();
    }
    this.time = end;
    await flush();
  }
}

/** An ApiResult like ApiClient returns it. */
export function ok(data = null, status = 200) {
  return { ok: true, status, data, code: null, field: null, retryAfter: null };
}

export function fail(status, code, field = null) {
  return { ok: false, status, data: null, code, field, retryAfter: null };
}

/**
 * A scripted API: `answer(method, path, body)` gives the result; every call is recorded.
 */
export class FakeApi {
  constructor(answer = () => ok()) {
    this.answer = answer;
    this.calls = [];
  }

  async request(method, path, body, headers) {
    this.calls.push({ method, path, body, headers });
    return this.answer(method, path, body, headers);
  }

  get(path) {
    return this.request("GET", path);
  }

  post(path, body, headers) {
    return this.request("POST", path, body, headers);
  }

  del(path, headers) {
    return this.request("DELETE", path, undefined, headers);
  }

  upload(path, file) {
    return this.request("POST", path, file);
  }
}

/** A fake EventSource that tests open, fail and feed. */
export class FakeSource {
  constructor(url) {
    this.url = url;
    this.closed = false;
    this.listeners = new Map();
  }

  addEventListener(name, listener) {
    const list = this.listeners.get(name) ?? [];
    list.push(listener);
    this.listeners.set(name, list);
  }

  close() {
    this.closed = true;
  }

  emit(name, data) {
    const event = data === undefined ? {} : { data: JSON.stringify(data) };
    for (const listener of this.listeners.get(name) ?? []) {
      listener(event);
    }
  }
}

export const PREFS = Object.freeze({ lang: "pl", unit: "C", theme: "dark" });

/** A store with one or more devices (C4 Device shape) and a live stream. */
export function storeWith(devices = [device()], patch = {}) {
  return new Store({
    ...initialState({ ...PREFS }),
    mode: "open",
    stream: "Live",
    devices,
    devicesLoaded: true,
    ...patch,
  });
}

/** A C4 Device of the simulated profile; fields can be replaced. */
export function device(patch = {}) {
  return {
    id: "living-room",
    name: "Living room",
    profile_id: "test-sim-ac",
    address: "192.0.2.10",
    origin: "yaml",
    connection_state: "online",
    config_error: null,
    capabilities: {
      power: { access: "writable", type: "boolean" },
      target_temperature: { access: "writable", type: "integer", minimum: 16, maximum: 31, step: 1 },
      current_temperature: { access: "read_only", type: "integer" },
      mode: { access: "read_only", type: "enum", values: ["cool", "heat", "dry", "fan", "auto"] },
    },
    state: { power: true, target_temperature: 22, current_temperature: 24, mode: "cool" },
    state_revision: 3,
    pending: null,
    pending_commands: [],
    last_change_source: "unknown",
    last_change_at: null,
    ...patch,
  };
}
