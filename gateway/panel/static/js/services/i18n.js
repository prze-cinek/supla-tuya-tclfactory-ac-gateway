// I18n: texts from i18n/pl.json and i18n/en.json, error codes to texts (BR8.1).
// The interface never shows an API `code` or the English `message` of the server.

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
 * Load the dictionary of one language from the panel (`/i18n/<lang>.json`).
 * @param {Lang} lang
 * @param {(url: string) => Promise<{ ok: boolean, json(): Promise<unknown> }>} fetchImpl
 * @returns {Promise<Dictionary>}
 */
export async function loadDictionary(lang, fetchImpl) {
  const response = await fetchImpl(`/i18n/${lang}.json`);
  if (!response.ok) {
    throw new Error(`i18n ${lang} not loaded`);
  }
  const data = await response.json();
  if (typeof data !== "object" || data === null || Array.isArray(data)) {
    throw new TypeError(`i18n ${lang} is not an object`);
  }
  return /** @type {Dictionary} */ (data);
}
