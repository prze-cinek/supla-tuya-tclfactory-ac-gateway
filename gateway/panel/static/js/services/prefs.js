// Preferences: language, unit and theme in localStorage (BR8.1-BR8.3, BR3.3).
// Only `gw.lang`, `gw.unit` and `gw.theme` are ever stored in the browser.

import { FALLBACK, LANGUAGES, languageOf } from "./languages.js";

/** @typedef {import("../types.js").Prefs} Prefs */
/** @typedef {import("../types.js").Lang} Lang */
/** @typedef {{ getItem(key: string): string | null, setItem(key: string, value: string): void }} StorageLike */

export const KEYS = Object.freeze({ lang: "gw.lang", unit: "gw.unit", theme: "gw.theme" });
const ALLOWED = Object.freeze({ lang: LANGUAGES.map((language) => language.code), unit: ["C", "F"], theme: ["dark", "light"] });

/**
 * BR8.1: the first of `navigator.languages` the panel has, else English.
 * @param {readonly string[] | undefined} languages
 * @returns {Lang}
 */
export function browserLanguage(languages) {
  for (const tag of languages ?? []) {
    const base = String(tag).toLowerCase().split("-")[0];
    if (languageOf(base)) {
      return base;
    }
  }
  return FALLBACK;
}

export class Preferences {
  /**
   * @param {StorageLike | null} storage
   * @param {readonly string[] | undefined} languages
   */
  constructor(storage, languages) {
    this.storage = storage;
    this.languages = languages;
  }

  /**
   * @param {"lang" | "unit" | "theme"} name
   * @returns {string | null}
   */
  read(name) {
    try {
      const value = this.storage?.getItem(KEYS[name]) ?? null;
      return value !== null && ALLOWED[name].includes(value) ? value : null;
    } catch {
      return null;
    }
  }

  /** @returns {Prefs} */
  load() {
    const lang = /** @type {Lang | null} */ (this.read("lang")) ?? browserLanguage(this.languages);
    const unit = /** @type {"C" | "F" | null} */ (this.read("unit")) ?? "C";
    const theme = /** @type {"dark" | "light" | null} */ (this.read("theme")) ?? "dark";
    return { lang, unit, theme };
  }

  /**
   * @param {"lang" | "unit" | "theme"} name
   * @param {string} value
   * @returns {boolean} whether the value was valid
   */
  save(name, value) {
    if (!ALLOWED[name].includes(value)) {
      return false;
    }
    try {
      this.storage?.setItem(KEYS[name], value);
    } catch {
      // A browser without storage keeps the choice for this page only.
    }
    return true;
  }
}
