// Entry point of the panel interface (ES module, no build step, JSDoc types
// checked by `make panel-js`). It wires the services (frontend-components.md
// section 1), the hash router (section 2) and the shell, and starts the event
// stream once the panel may be used (open mode or a session).

import { h } from "./components/dom.js";
import { createLockedNotice, createShell } from "./components/shell.js";
import { createHelpScreen } from "./screens/help.js";
import { createLoginScreen } from "./screens/login.js";
import { createStatusScreen } from "./screens/status.js";
import { createTilesScreen } from "./screens/tiles.js";
import { Announcer } from "./services/announcer.js";
import { ApiClient } from "./services/api.js";
import { CommandDispatcher } from "./services/commands.js";
import { EventStreamClient } from "./services/events.js";
import { I18n, loadDictionary, loadParts } from "./services/i18n.js";
import { Preferences } from "./services/prefs.js";
import { SessionManager } from "./services/session.js";
import { applyEvent, applySnapshot, findDevice, initialState } from "./services/state.js";
import { Store } from "./services/store.js";
import { newCommandId, systemTimers } from "./services/timers.js";
import { PageVersion } from "./services/version.js";

/** @typedef {import("./context.js").AppContext} AppContext */
/** @typedef {import("./context.js").Screen} Screen */
/** @typedef {import("./context.js").ScreenFactory} ScreenFactory */
/** @typedef {import("./types.js").AppState} AppState */

/**
 * Mark the document root as loaded by the panel script.
 * @param {{ documentElement: { dataset: DOMStringMap } }} doc
 * @returns {void}
 */
export function markLoaded(doc) {
  doc.documentElement.dataset.panel = "loaded";
}

/**
 * @typedef {{ name: string, pattern: RegExp, locked: boolean, titleKey: string }} RouteDef
 */

/** @type {RouteDef[]} */
export const ROUTES = [
  { name: "login", pattern: /^#\/login$/, locked: false, titleKey: "app.name" },
  { name: "tiles", pattern: /^#\/$/, locked: false, titleKey: "tiles.title" },
  { name: "device", pattern: /^#\/device\/([^/]+)$/, locked: false, titleKey: "detail.title" },
  { name: "tv", pattern: /^#\/tv$/, locked: false, titleKey: "tv.title" },
  { name: "status", pattern: /^#\/status$/, locked: false, titleKey: "status.title" },
  { name: "devices", pattern: /^#\/devices$/, locked: true, titleKey: "devices.title" },
  { name: "diagnostics", pattern: /^#\/diagnostics$/, locked: true, titleKey: "diag.title" },
  { name: "capture", pattern: /^#\/diagnostics\/([^/]+)\/capture(?:\/([a-z_]+))?$/, locked: true, titleKey: "capture.title" },
  { name: "device-health", pattern: /^#\/diagnostics\/([^/]+)\/health$/, locked: true, titleKey: "health.title_short" },
  { name: "new-device", pattern: /^#\/new-device(?:\/([^/]+))?$/, locked: true, titleKey: "newdev.title" },
  { name: "help", pattern: /^#\/help\/([a-z-]+)$/, locked: false, titleKey: "help.password.title" },
];

/**
 * Which screen a hash shows for the current mode and session.
 * `redirect` is the hash to switch to, when the shown one is not allowed.
 * @param {string} hash
 * @param {Pick<AppState, "mode" | "loggedIn">} state
 * @returns {{ name: string, params: string[], locked: boolean, redirect: string | null, titleKey: string }}
 */
export function resolveRoute(hash, state) {
  const target = hash.startsWith("#/") ? hash : "#/";
  let found = ROUTES.find((route) => route.pattern.test(target));
  /** @type {string | null} */
  let redirect = null;
  if (!found) {
    found = ROUTES[1];
    redirect = "#/";
  }
  const match = found.pattern.exec(redirect ?? target);
  // An optional group that did not match (the capture mode) is left out.
  const params = match
    ? match
        .slice(1)
        .filter((part) => part !== undefined)
        .map((part) => decodeURIComponent(part))
    : [];
  const base = { params, locked: false, titleKey: found.titleKey };
  if (found.name === "help") {
    return { ...base, name: "help", redirect };
  }
  const needsLogin = state.mode === "misconfigured" || state.mode === "unreachable" ||
    (state.mode === "protected" && !state.loggedIn);
  if (needsLogin) {
    return { ...base, name: "login", params: [], redirect: found.name === "login" ? redirect : "#/login" };
  }
  if (found.name === "login") {
    return { ...base, name: "tiles", params: [], redirect: "#/", titleKey: "tiles.title" };
  }
  return { ...base, name: found.name, locked: found.locked && state.mode !== "protected", redirect };
}

/** @type {Record<string, ScreenFactory | (() => Promise<ScreenFactory>)>} */
const SCREENS = {
  login: createLoginScreen,
  tiles: createTilesScreen,
  status: createStatusScreen,
  help: createHelpScreen,
};

/** @type {Record<string, () => Promise<ScreenFactory>>} */
const LAZY_SCREENS = {
  // S3 with its history chart is loaded when first opened (first-load budget).
  device: () => import("./screens/device.js").then((module) => module.createDeviceScreen),
  devices: () => import("./screens/devices.js").then((module) => module.createDevicesScreen),
  diagnostics: () => import("./screens/diagnostics.js").then((module) => module.createDiagnosticsScreen),
  capture: () => import("./screens/capture.js").then((module) => module.createCaptureScreen),
  "new-device": () => import("./screens/new-device.js").then((module) => module.createNewDeviceScreen),
  "device-health": () => import("./screens/device-health.js").then((module) => module.createDeviceHealthScreen),
  // TV mode: the remote control view, without the shell.
  tv: () =>
    import("./screens/tv.js").then(async (module) => {
      await module.loadTvStyles(document);
      return module.createTvScreen;
    }),
};

/**
 * The dictionary parts (`i18n/<lang>/<part>.json`) each lazy screen needs; they
 * are loaded together with its module. The core dictionary keeps the screen
 * titles (locked notice, document title) and what the eager modules use.
 * @type {Record<string, readonly string[]>}
 */
export const SCREEN_TEXTS = {
  device: ["device"],
  devices: ["devices", "wizard"],
  diagnostics: ["diag"],
  capture: ["capture"],
  "new-device": ["newdev", "wizard", "diag"],
  "device-health": ["health", "newdev"],
};

/**
 * @param {string} name
 * @param {(parts: readonly string[]) => Promise<void>} loadTexts
 * @returns {Promise<ScreenFactory>}
 */
async function screenFactory(name, loadTexts) {
  const lazy = LAZY_SCREENS[name];
  if (lazy) {
    const [factory] = await Promise.all([lazy(), loadTexts(SCREEN_TEXTS[name] ?? [])]);
    return factory;
  }
  return /** @type {ScreenFactory} */ (SCREENS[name]);
}

/** Screens where a reload would lose what the user has filled in or started. */
const KEEP_OPEN = new Set(["devices", "capture", "new-device"]);

/**
 * Whether the user is in the middle of something a reload would lose.
 * @param {Document} doc
 * @param {string} screenName
 * @returns {boolean}
 */
function userIsBusy(doc, screenName) {
  return (
    KEEP_OPEN.has(screenName) ||
    doc.querySelector("dialog[open]") !== null ||
    (doc.activeElement?.matches("input:not([type=range]), select, textarea") ?? false)
  );
}

/** @returns {string} */
function currentHash() {
  const hash = globalThis.location.hash;
  return hash.startsWith("#/") ? hash : "#/";
}

/**
 * Start the panel in this document.
 * @param {Document} doc
 */
export async function boot(doc) {
  const timers = systemTimers;
  const prefs = new Preferences(globalThis.localStorage ?? null, globalThis.navigator?.languages);
  const store = new Store(initialState(prefs.load()));
  const root = /** @type {HTMLElement} */ (doc.getElementById("app"));
  const announcer = new Announcer(doc.getElementById("announcer"), timers);
  const fetchImpl = (/** @type {string} */ url, /** @type {RequestInit} */ init) => globalThis.fetch(url, init);
  let lang = store.get().prefs.lang;
  let i18n = new I18n(lang, await loadDictionary(lang, (url) => globalThis.fetch(url)));
  /** @type {Screen | null} */
  let screen = null;
  /** @type {ReturnType<typeof createShell> | null} */
  let shell = null;
  let shownKey = "";
  let renderToken = 0;
  const pageVersion = new PageVersion({
    busy: () => userIsBusy(doc, shownKey.split(":")[0]),
    reload: () => globalThis.location.reload(),
  });

  const api = new ApiClient({ fetch: fetchImpl, onUnauthorized: () => session.expire() });
  const session = new SessionManager({
    api,
    store,
    timers,
    onSessionEnd: () => {
      stream.stop();
      commands.reset();
      store.set({ devices: [], devicesLoaded: false, status: null, capture: null });
      navigate("#/login");
    },
  });
  const commands = new CommandDispatcher({
    api,
    store,
    timers,
    newId: newCommandId,
    announce: (deviceId, key) => {
      const name = findDevice(store.get(), deviceId)?.name ?? deviceId;
      announcer.announce(`${name}: ${i18n.t(key)}`);
    },
  });

  async function refreshStatus() {
    const result = await api.get("/status");
    if (result.ok) {
      session.applyStatus(result.data);
    }
  }

  async function sync() {
    const [devices, status] = await Promise.all([api.get("/devices"), api.get("/status")]);
    if (!devices.ok || !status.ok) {
      return false;
    }
    store.update((state) => applySnapshot(state, devices.data));
    session.applyStatus(status.data);
    return true;
  }

  const stream = new EventStreamClient({
    createSource: (url) => new EventSource(url),
    timers,
    sync,
    checkStatus: async () => {
      const result = await api.get("/status");
      return { status: result.status, code: result.code };
    },
    onEvent: (name, data) => {
      store.update((state) => applyEvent(state, name, data));
      if (name === "command_result") {
        commands.onResult(/** @type {any} */ (data));
      }
      if ((name === "connection" || name === "device_list") && shownKey.startsWith("status")) {
        void refreshStatus();
      }
    },
    onState: (state, lastDataAt) => store.set({ stream: state, lastDataAt }),
    onLoginRequired: () => session.expire(),
    onMisconfigured: () => store.set({ mode: "misconfigured", loggedIn: false }),
  });

  /** @param {string} hash */
  function navigate(hash) {
    if (globalThis.location.hash === hash) {
      void show(true);
    } else {
      globalThis.location.hash = hash;
    }
  }

  /** @type {AppContext} */
  const ctx = {
    store,
    get i18n() {
      return i18n;
    },
    api,
    session,
    commands,
    timers,
    navigate,
    announce: (text) => announcer.announce(text),
    setPref: (name, value) => void setPref(name, value),
    createSource: (url) => new EventSource(url),
    refreshStatus,
    memory: new Map(),
  };

  /**
   * @param {"lang" | "unit" | "theme"} name
   * @param {string} value
   */
  async function setPref(name, value) {
    if (!prefs.save(name, value)) {
      return;
    }
    if (name === "lang" && value !== lang) {
      const next = /** @type {"pl" | "en"} */ (value);
      const dictionary = await loadDictionary(next, (url) => globalThis.fetch(url));
      const fresh = new I18n(next, dictionary);
      await loadParts(fresh, [...i18n.parts], (url) => globalThis.fetch(url));
      lang = next;
      i18n = fresh;
      store.set({ prefs: { ...store.get().prefs, lang: next } });
      applyDocument();
      await show(true);
      return;
    }
    store.set({ prefs: { ...store.get().prefs, [name]: value } });
    applyDocument();
  }

  function applyDocument() {
    const state = store.get();
    doc.documentElement.lang = state.prefs.lang;
    doc.documentElement.dataset.theme = state.prefs.theme;
  }

  /** @param {boolean} [force] */
  async function show(force = false) {
    const state = store.get();
    const route = resolveRoute(globalThis.location.hash, state);
    if (route.redirect && route.redirect !== globalThis.location.hash) {
      if (route.name === "login" && globalThis.location.hash.startsWith("#/") && globalThis.location.hash !== "#/login") {
        ctx.memory.set("returnTo", globalThis.location.hash);
      }
      globalThis.history.replaceState(null, "", route.redirect);
    }
    const key = `${route.name}:${route.params.join("/")}:${route.locked}`;
    if (!force && key === shownKey) {
      return;
    }
    shownKey = key;
    const token = ++renderToken;
    const factory = route.locked
      ? null
      : await screenFactory(route.name, (parts) => loadParts(i18n, parts, (url) => globalThis.fetch(url)));
    if (token !== renderToken) {
      return;
    }
    screen?.destroy?.();
    if (route.locked || factory === null) {
      const notice = createLockedNotice(ctx, route.titleKey);
      screen = { el: notice.el, title: i18n.t(route.titleKey), update() {}, focusTarget: () => notice.link };
    } else {
      screen = factory(ctx, route.params);
    }
    const skip = h("a", {
      href: "#main",
      class: "skip-link",
      text: i18n.t("app.skip"),
      onclick: (/** @type {Event} */ event) => {
        event.preventDefault();
        doc.getElementById("main")?.focus();
      },
    });
    if (route.name === "login" || route.name === "tv") {
      shell = null;
      root.replaceChildren(skip, screen.el);
    } else {
      if (shell === null || force) {
        shell = createShell(ctx);
      }
      shell.main.replaceChildren(screen.el);
      root.replaceChildren(skip, shell.el);
      shell.update(state, currentHash());
    }
    screen.update(store.get());
    doc.title = `${screen.title} - ${i18n.t("app.name")}`;
    screen.focusTarget()?.focus();
    pageVersion.check();
  }

  function syncStream() {
    const state = store.get();
    const allowed = state.mode === "open" || (state.mode === "protected" && state.loggedIn);
    if (allowed && (stream.state === "Stopped" || stream.state === "LoginRequired")) {
      stream.start();
    } else if (!allowed && stream.state !== "Stopped" && stream.state !== "LoginRequired") {
      stream.stop();
    }
  }

  let lastAuth = "";
  store.subscribe((state) => {
    doc.documentElement.dataset.stream = state.stream;
    const auth = `${state.mode}:${state.loggedIn}`;
    if (auth !== lastAuth) {
      lastAuth = auth;
      syncStream();
      void show();
    }
    shell?.update(state, currentHash());
    screen?.update(state);
    pageVersion.seen(state.status?.version);
  });

  applyDocument();
  globalThis.addEventListener("hashchange", () => void show());
  doc.addEventListener("visibilitychange", () => session.onVisibility(doc.visibilityState));
  await session.init();
  lastAuth = `${store.get().mode}:${store.get().loggedIn}`;
  syncStream();
  await show(true);
  markLoaded(doc);
}

// `node --test` imports this module without a DOM.
if (typeof document !== "undefined") {
  boot(document).catch((error) => {
    const root = document.getElementById("app");
    root?.replaceChildren(h("p", { class: "fatal", role: "alert", text: "Panel failed to start / Panel nie uruchomił się." }));
    throw error;
  });
}
