// EventStreamClient (WF3, BR5.1-BR5.3).
//
// Connecting -> Syncing (stream open) -> Live (REST snapshot and the buffered
// events applied). An error or 35 s without any frame (the server sends a
// `ping` event every 15 s) closes the stream: Reconnecting, and Lost (bar
// S0b, controls off) when no stream is open again within 3 s. After 3
// failed attempts in a row the client asks `GET /status`: 401 ends in
// LoginRequired, 503 `password_invalid` in the misconfigured mode, any other
// answer keeps retrying every 10 s (also 503 `too_many_streams`).

/** @typedef {import("../types.js").StreamState} StreamState */
/** @typedef {import("./timers.js").Timers} Timers */
/**
 * @typedef {object} SourceLike
 * @property {(name: string, listener: (event: any) => void) => void} addEventListener
 * @property {() => void} close
 */

export const EVENT_NAMES = Object.freeze([
  "state_update",
  "command_result",
  "connection",
  "device_list",
  "capture",
  "raw_dps",
  "ping",
]);
export const SILENCE_MS = 35_000;
export const LOST_AFTER_MS = 3_000;
export const FIRST_RETRY_MS = 1_000;
export const RETRY_MS = 3_000;
export const SLOW_RETRY_MS = 10_000;
export const CHECK_AFTER_FAILURES = 3;

export class EventStreamClient {
  /**
   * @param {{
   *   createSource: (url: string) => SourceLike,
   *   timers: Timers,
   *   sync: () => Promise<boolean>,
   *   checkStatus: () => Promise<{ status: number, code: string | null }>,
   *   onEvent: (name: string, data: unknown) => void,
   *   onState: (state: StreamState, lastDataAt: number | null) => void,
   *   onLoginRequired?: () => void,
   *   onMisconfigured?: () => void,
   *   url?: string
   * }} options
   */
  constructor(options) {
    this.options = options;
    this.timers = options.timers;
    this.url = options.url ?? "/events";
    /** @type {StreamState} */
    this.state = "Stopped";
    /** @type {SourceLike | null} */
    this.source = null;
    /** @type {{ name: string, data: unknown }[]} */
    this.buffer = [];
    this.syncing = false;
    this.failures = 0;
    /** @type {number | null} */
    this.lastDataAt = null;
    /** @type {Record<"silence" | "lost" | "retry", unknown>} */
    this.handles = { silence: null, lost: null, retry: null };
  }

  start() {
    if (this.state !== "Stopped" && this.state !== "LoginRequired") {
      return;
    }
    this.failures = 0;
    this.connect();
  }

  stop() {
    this.closeSource();
    for (const name of /** @type {const} */ (["silence", "lost", "retry"])) {
      this.clear(name);
    }
    this.setState("Stopped");
  }

  /** @param {"silence" | "lost" | "retry"} name */
  clear(name) {
    if (this.handles[name] !== null) {
      this.timers.clearTimeout(this.handles[name]);
      this.handles[name] = null;
    }
  }

  /** @param {StreamState} state */
  setState(state) {
    if (this.state === state) {
      return;
    }
    this.state = state;
    this.options.onState(state, this.lastDataAt);
  }

  connect() {
    this.clear("retry");
    if (this.state === "Stopped" || this.state === "LoginRequired") {
      this.setState("Connecting");
    }
    const source = this.options.createSource(this.url);
    this.source = source;
    source.addEventListener("open", () => {
      if (this.source === source) {
        void this.opened(source);
      }
    });
    source.addEventListener("error", () => {
      if (this.source === source) {
        void this.failed();
      }
    });
    for (const name of EVENT_NAMES) {
      source.addEventListener(name, (event) => {
        if (this.source === source) {
          this.received(name, event);
        }
      });
    }
    this.watchSilence();
  }

  /** @param {SourceLike} source */
  async opened(source) {
    this.clear("lost");
    this.failures = 0;
    this.buffer = [];
    this.syncing = true;
    this.setState("Syncing");
    this.touch();
    const ok = await this.options.sync();
    if (this.source !== source) {
      return;
    }
    if (!ok) {
      this.syncing = false;
      await this.failed();
      return;
    }
    const buffered = this.buffer;
    this.buffer = [];
    this.syncing = false;
    for (const item of buffered) {
      this.options.onEvent(item.name, item.data);
    }
    this.setState("Live");
  }

  /**
   * @param {string} name
   * @param {{ data?: string }} event
   */
  received(name, event) {
    this.touch();
    this.watchSilence();
    if (name === "ping") {
      return;
    }
    let data;
    try {
      data = JSON.parse(event.data ?? "null");
    } catch {
      return;
    }
    if (this.syncing) {
      this.buffer.push({ name, data });
    } else {
      this.options.onEvent(name, data);
    }
  }

  touch() {
    this.lastDataAt = this.timers.now();
  }

  watchSilence() {
    this.clear("silence");
    this.handles.silence = this.timers.setTimeout(() => {
      this.handles.silence = null;
      void this.failed();
    }, SILENCE_MS);
  }

  closeSource() {
    if (this.source !== null) {
      this.source.close();
      this.source = null;
    }
    this.syncing = false;
    this.buffer = [];
  }

  async failed() {
    this.closeSource();
    this.clear("silence");
    this.failures += 1;
    if (this.state === "Live" || this.state === "Syncing" || this.state === "Connecting") {
      this.setState("Reconnecting");
      this.clear("lost");
      this.handles.lost = this.timers.setTimeout(() => {
        this.handles.lost = null;
        this.setState("Lost");
      }, LOST_AFTER_MS);
    }
    let delay = this.failures === 1 ? FIRST_RETRY_MS : RETRY_MS;
    if (this.failures >= CHECK_AFTER_FAILURES) {
      const answer = await this.options.checkStatus();
      if (this.state === "Stopped") {
        return;
      }
      if (answer.status === 401) {
        this.stopFor("LoginRequired");
        this.options.onLoginRequired?.();
        return;
      }
      if (answer.status === 503 && answer.code === "password_invalid") {
        this.stopFor("Stopped");
        this.options.onMisconfigured?.();
        return;
      }
      delay = SLOW_RETRY_MS;
    }
    this.clear("retry");
    this.handles.retry = this.timers.setTimeout(() => {
      this.handles.retry = null;
      this.connect();
    }, delay);
  }

  /** @param {StreamState} state */
  stopFor(state) {
    this.closeSource();
    this.clear("lost");
    this.clear("retry");
    this.setState(state);
  }
}

/**
 * The second stream of S5: only `raw_dps` of one device (BR7.1).
 * @param {(url: string) => SourceLike} createSource
 * @param {string} deviceId
 * @param {(data: { device_id: string, changed: Record<string, unknown>, at: string }) => void} onRaw
 * @returns {() => void} close
 */
export function openRawStream(createSource, deviceId, onRaw) {
  const source = createSource(`/events?raw_device=${encodeURIComponent(deviceId)}`);
  source.addEventListener("raw_dps", (event) => {
    try {
      const data = JSON.parse(event.data ?? "null");
      if (data && data.device_id === deviceId) {
        onRaw(data);
      }
    } catch {
      // A broken frame is ignored; the next one carries the full change.
    }
  });
  return () => source.close();
}
