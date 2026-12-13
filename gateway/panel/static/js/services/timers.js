// Timers and clock of the interface, injected into every service so tests run
// on a manual clock (unit-test-instructions.md, "Czas").

/**
 * @typedef {object} Timers
 * @property {(callback: () => void, ms: number) => unknown} setTimeout
 * @property {(handle: unknown) => void} clearTimeout
 * @property {() => number} now
 */

/** @type {Timers} */
export const systemTimers = {
  setTimeout: (callback, ms) => globalThis.setTimeout(callback, ms),
  clearTimeout: (handle) => globalThis.clearTimeout(/** @type {any} */ (handle)),
  now: () => Date.now(),
};

/**
 * A random UUID v4 for `command_id` (BR4.7).
 * @returns {string}
 */
export function newCommandId() {
  return globalThis.crypto.randomUUID();
}
