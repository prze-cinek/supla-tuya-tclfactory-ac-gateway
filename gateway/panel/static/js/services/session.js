// SessionManager (WF2, BR1.2-BR1.6, BR2.1, BR2.2, BR2.6).
//
// The mode comes from `GET /status` (200 with `panel_mode`) and its errors:
// 401 means a password is set and there is no session, 503
// `password_invalid` the misconfigured mode. The token itself lives only in
// the HttpOnly cookie; the interface keeps `expires_at` in memory. The
// session is refreshed every 60 min and when the tab comes back after more
// than 60 min. A 401 on any request ends the session ("Sesja wygasła").

/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Status} Status */
/** @typedef {import("./api.js").ApiClient} ApiClient */
/** @typedef {import("./store.js").Store<AppState>} AppStore */
/** @typedef {import("./timers.js").Timers} Timers */
/**
 * @typedef {"ok" | "unauthorized" | "busy" | "unreachable" | "misconfigured" | "forbidden" | "open" | "error"} LoginOutcome
 */

export const REFRESH_MS = 60 * 60 * 1000;

export class SessionManager {
  /**
   * @param {{
   *   api: Pick<ApiClient, "get" | "post">,
   *   store: AppStore,
   *   timers: Timers,
   *   onSessionEnd?: (reason: "expired" | "logout") => void
   * }} options
   */
  constructor(options) {
    this.api = options.api;
    this.store = options.store;
    this.timers = options.timers;
    this.onSessionEnd = options.onSessionEnd ?? (() => {});
    /** @type {string | null} */
    this.expiresAt = null;
    this.lastRefreshAt = 0;
    /** @type {unknown} */
    this.refreshTimer = null;
  }

  /**
   * Find the mode and whether there is a session.
   * @returns {Promise<AppState["mode"]>}
   */
  async init() {
    const result = await this.api.get("/status");
    if (result.ok) {
      const status = /** @type {Status} */ (result.data);
      this.applyStatus(status);
      const mode = status.panel_mode ?? "open";
      this.store.set({ mode, loggedIn: mode === "protected" });
      if (mode === "protected") {
        this.lastRefreshAt = this.timers.now();
        this.schedule();
      }
      return mode;
    }
    if (result.status === 401) {
      this.store.set({ mode: "protected", loggedIn: false });
      return "protected";
    }
    if (result.status === 503 && result.code === "password_invalid") {
      this.store.set({ mode: "misconfigured", loggedIn: false });
      return "misconfigured";
    }
    this.store.set({ mode: "unreachable", loggedIn: false });
    return "unreachable";
  }

  /** @param {Status} status */
  applyStatus(status) {
    this.store.set({
      status,
      warnings: Array.isArray(status.panel_warnings) ? status.panel_warnings : [],
      commandConfirmS:
        typeof status.command_confirm_s === "number" ? status.command_confirm_s : 10,
    });
  }

  /**
   * `POST /auth/login`; a 429 `busy` is never retried automatically (BR1.9).
   * @param {string} password
   * @returns {Promise<LoginOutcome>}
   */
  async login(password) {
    const result = await this.api.post("/auth/login", { password });
    if (result.ok) {
      this.expiresAt = typeof result.data?.expires_at === "string" ? result.data.expires_at : null;
      this.lastRefreshAt = this.timers.now();
      this.store.set({ loggedIn: true, expired: false, mode: "protected" });
      this.schedule();
      return "ok";
    }
    switch (result.status) {
      case 0:
        return "unreachable";
      case 401:
        return "unauthorized";
      case 403:
        return "forbidden";
      case 404:
        return "open";
      case 429:
        return "busy";
      case 503:
        if (result.code === "password_invalid") {
          this.store.set({ mode: "misconfigured" });
          return "misconfigured";
        }
        return "error";
      default:
        return "error";
    }
  }

  schedule() {
    this.timers.clearTimeout(this.refreshTimer);
    this.refreshTimer = this.timers.setTimeout(() => {
      void this.refresh();
    }, REFRESH_MS);
  }

  /** @returns {Promise<boolean>} */
  async refresh() {
    if (!this.store.get().loggedIn) {
      return false;
    }
    const result = await this.api.post("/auth/refresh");
    if (result.ok) {
      this.expiresAt = typeof result.data?.expires_at === "string" ? result.data.expires_at : null;
      this.lastRefreshAt = this.timers.now();
      this.schedule();
      return true;
    }
    if (result.status === 401) {
      this.expire();
    } else {
      this.schedule();
    }
    return false;
  }

  /**
   * The tab is visible again: refresh when the last refresh is older than 60 min.
   * @param {string} visibility
   */
  onVisibility(visibility) {
    if (
      visibility === "visible" &&
      this.store.get().loggedIn &&
      this.timers.now() - this.lastRefreshAt > REFRESH_MS
    ) {
      void this.refresh();
    }
  }

  /** Any 401 from the API: the session is gone (BR5.3). */
  expire() {
    if (this.store.get().mode !== "protected") {
      return;
    }
    const wasLoggedIn = this.store.get().loggedIn;
    this.timers.clearTimeout(this.refreshTimer);
    this.refreshTimer = null;
    this.expiresAt = null;
    this.store.set({ loggedIn: false, expired: wasLoggedIn });
    if (wasLoggedIn) {
      this.onSessionEnd("expired");
    }
  }

  /** `POST /auth/logout`, then back to S1 (BR1.6). */
  async logout() {
    await this.api.post("/auth/logout");
    this.timers.clearTimeout(this.refreshTimer);
    this.refreshTimer = null;
    this.expiresAt = null;
    this.store.set({ loggedIn: false, expired: false });
    this.onSessionEnd("logout");
  }
}
