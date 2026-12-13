// Announcer: one aria-live="polite" region per page and a queue of messages (BR8.4).
// Each message is written after the previous one had time to be read, so a
// screen reader hears every text once.

/** @typedef {import("./timers.js").Timers} Timers */

export const ANNOUNCE_GAP_MS = 700;

export class Announcer {
  /**
   * @param {{ textContent: string | null } | null} region
   * @param {Timers} timers
   */
  constructor(region, timers) {
    this.region = region;
    this.timers = timers;
    /** @type {string[]} */
    this.queue = [];
    this.busy = false;
  }

  /** @param {string} text */
  announce(text) {
    if (!text) {
      return;
    }
    this.queue.push(text);
    if (!this.busy) {
      this.next();
    }
  }

  next() {
    const text = this.queue.shift();
    if (text === undefined || this.region === null) {
      this.busy = false;
      return;
    }
    this.busy = true;
    this.region.textContent = text;
    this.timers.setTimeout(() => this.next(), ANNOUNCE_GAP_MS);
  }
}
