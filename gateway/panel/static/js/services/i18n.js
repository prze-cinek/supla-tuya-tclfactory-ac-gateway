// I18n: texts from i18n/<lang>.json (services/languages.js), error codes to texts (BR8.1).
// The interface never shows an API `code` or the English `message` of the server.
// The core dictionary (`i18n/<lang>.json`) is loaded at the start; the texts of
// the screens loaded later are parts (`i18n/<lang>/<part>.json`) that come with
// the screen module (`extend`), so the first load stays small.

import { FALLBACK, languageOf } from "./languages.js";

/** @typedef {import("../types.js").Lang} Lang */
/** @typedef {Record<string, string>} Dictionary */

export class I18n {
  /**
   * @param {Lang} lang
   * @param {Dictionary} dictionary
   */
  constructor(lang, dictionary) {
    this.lang = lang;
    this.dictionary = dictionary;
    /** @type {Set<string>} */
    this.parts = new Set();
  }

  /**
   * Add the texts of one part (`capture`, `health`, ...) to the dictionary.
   * @param {string} part
   * @param {Dictionary} dictionary
   * @returns {void}
   */
  extend(part, dictionary) {
    this.dictionary = { ...this.dictionary, ...dictionary };
    this.parts.add(part);
  }

  /**
   * @param {string} key
   * @returns {boolean}
   */
  has(key) {
    return Object.prototype.hasOwnProperty.call(this.dictionary, key);
  }

  /**
   * The text of `key` with `{name}` placeholders filled; the key itself when missing.
   * @param {string} key
   * @param {Record<string, string | number>} [params]
   * @returns {string}
   */
  t(key, params) {
    const template = this.has(key) ? this.dictionary[key] : key;
    if (!params) {
      return template;
    }
    return template.replace(/\{(\w+)\}/g, (whole, name) =>
      Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : whole,
    );
  }

  /**
   * The text of an API error code; unknown codes get the general text.
   * @param {string | null | undefined} code
   * @returns {string}
   */
  error(code) {
    const key = `error.${code ?? "generic"}`;
    return this.has(key) ? this.t(key) : this.t("error.generic");
  }

  /**
   * The label of a value from the profile (`mode.cool`), else the value itself.
   * @param {string} group
   * @param {unknown} value
   * @returns {string}
   */
  value(group, value) {
    const key = `${group}.${String(value)}`;
    return this.has(key) ? this.t(key) : String(value);
  }

  /**
   * The label of a profile function; `features.x` uses the label of `x`.
   * @param {string} name
   * @returns {string}
   */
  functionName(name) {
    return this.value("function", name.replace(/^features\./, ""));
  }
}

/**
 * Load the core dictionary of one language (`/i18n/<lang>.json`) or, with
 * `part`, the texts of one screen (`/i18n/<lang>/<part>.json`).
 * A language that is not complete gets the English text of what it misses.
 * @param {Lang} lang
 * @param {(url: string) => Promise<{ ok: boolean, json(): Promise<unknown> }>} fetchImpl
 * @param {string} [part]
 * @returns {Promise<Dictionary>}
 */
export async function loadDictionary(lang, fetchImpl, part) {
  if (lang === FALLBACK || languageOf(lang)?.complete) {
    return loadFile(lang, fetchImpl, part);
  }
  const [base, own] = await Promise.all([
    loadFile(FALLBACK, fetchImpl, part),
    loadFile(lang, fetchImpl, part).catch(() => ({})),
  ]);
  return { ...base, ...own };
}

/**
 * @param {Lang} lang
 * @param {(url: string) => Promise<{ ok: boolean, json(): Promise<unknown> }>} fetchImpl
 * @param {string} [part]
 * @returns {Promise<Dictionary>}
 */
async function loadFile(lang, fetchImpl, part) {
  const name = part ? `${lang}/${part}` : lang;
  const response = await fetchImpl(`/i18n/${name}.json`);
  if (!response.ok) {
    throw new Error(`i18n ${name} not loaded`);
  }
  const data = await response.json();
  if (typeof data !== "object" || data === null || Array.isArray(data)) {
    throw new TypeError(`i18n ${name} is not an object`);
  }
  return /** @type {Dictionary} */ (data);
}

/**
 * Load the parts the dictionary of `i18n` does not have yet and add them.
 * @param {I18n} i18n
 * @param {readonly string[]} parts
 * @param {(url: string) => Promise<{ ok: boolean, json(): Promise<unknown> }>} fetchImpl
 * @returns {Promise<void>}
 */
export async function loadParts(i18n, parts, fetchImpl) {
  const missing = parts.filter((part) => !i18n.parts.has(part));
  const loaded = await Promise.all(missing.map((part) => loadDictionary(i18n.lang, fetchImpl, part)));
  missing.forEach((part, index) => i18n.extend(part, loaded[index]));
}
