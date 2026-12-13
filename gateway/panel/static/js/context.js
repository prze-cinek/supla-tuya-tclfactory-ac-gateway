// Typedefs shared by the shell and the screens: the application context and
// the screen interface. No code.

/**
 * @typedef {import("./types.js").AppState} AppState
 * @typedef {import("./services/store.js").Store<AppState>} AppStore
 * @typedef {import("./services/i18n.js").I18n} I18n
 * @typedef {import("./services/api.js").ApiClient} ApiClient
 * @typedef {import("./services/session.js").SessionManager} SessionManager
 * @typedef {import("./services/commands.js").CommandDispatcher} CommandDispatcher
 * @typedef {import("./services/events.js").SourceLike} SourceLike
 * @typedef {import("./services/timers.js").Timers} Timers
 */

/**
 * @typedef {object} AppContext
 * @property {AppStore} store
 * @property {I18n} i18n
 * @property {ApiClient} api
 * @property {SessionManager} session
 * @property {CommandDispatcher} commands
 * @property {Timers} timers
 * @property {(hash: string) => void} navigate
 * @property {(text: string) => void} announce
 * @property {(name: "lang" | "unit" | "theme", value: string) => void} setPref
 * @property {(url: string) => SourceLike} createSource
 * @property {() => Promise<void>} refreshStatus
 * @property {Map<string, string>} memory
 */

/**
 * @typedef {object} Screen
 * @property {HTMLElement} el
 * @property {string} title
 * @property {(state: AppState) => void} update
 * @property {() => HTMLElement | null} focusTarget
 * @property {() => void} [destroy]
 */

/**
 * @typedef {(ctx: AppContext, params: string[]) => Screen} ScreenFactory
 */

export {};
