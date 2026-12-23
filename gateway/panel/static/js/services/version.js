// PageVersion: after an update of the gateway an open page still runs the old
// scripts, which do not know the new functions. When the gateway answers with
// another version than the one this page started with, the page loads again;
// never while the user is in the middle of something (`busy`).

export class PageVersion {
  /** @param {{ busy: () => boolean, reload: () => void }} options */
  constructor(options) {
    this.options = options;
    /** @type {string | null} the first version this page saw */
    this.first = null;
    this.stale = false;
    this.reloading = false;
  }

  /** @param {string | null | undefined} version from `GET /status` */
  seen(version) {
    if (typeof version === "string" && version !== "") {
      this.first ??= version;
      this.stale = version !== this.first;
    }
    this.check();
  }

  /** Load the page again when it is out of date and the user is not busy. */
  check() {
    if (this.stale && !this.reloading && !this.options.busy()) {
      this.reloading = true;
      this.options.reload();
    }
  }
}
