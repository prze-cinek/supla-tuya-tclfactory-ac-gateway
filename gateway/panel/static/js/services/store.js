// Store: the one source of the interface state (frontend-components.md section 1).

/**
 * @template T
 */
export class Store {
  /** @param {T} initial */
  constructor(initial) {
    /** @type {T} */
    this.state = initial;
    /** @type {Set<(state: T) => void>} */
    this.listeners = new Set();
  }

  /** @returns {T} */
  get() {
    return this.state;
  }

  /**
   * Replace the state with `change(state)` and notify every subscriber.
   * @param {(state: T) => T} change
   */
  update(change) {
    const next = change(this.state);
    if (next === this.state) {
      return;
    }
    this.state = next;
    for (const listener of [...this.listeners]) {
      listener(next);
    }
  }

  /** @param {Partial<T>} patch */
  set(patch) {
    this.update((state) => ({ ...state, ...patch }));
  }

  /**
   * @param {(state: T) => void} listener
   * @returns {() => void} unsubscribe
   */
  subscribe(listener) {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }
}
