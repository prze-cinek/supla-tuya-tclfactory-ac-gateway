// The languages of the panel: the only list of them in the code. A new one is
// a row here and its files `i18n/<code>.json` and `i18n/<code>/<part>.json`
// (docs/dev/how-to.md, "Add a panel language").

/**
 * @typedef {object} Language
 * @property {string} code ISO 639-1, the name of the files and `<html lang>`
 * @property {string} name the name in the language itself, never translated
 * @property {string} locale number and date format of the charts
 * @property {boolean} complete `false`: the texts it does not have yet are in English
 */

/** The language of an unknown browser and of missing texts. */
export const FALLBACK = "en";

/** @type {readonly Readonly<Language>[]} */
export const LANGUAGES = Object.freeze([
  { code: "pl", name: "Polski", locale: "pl-PL", complete: true },
  { code: "en", name: "English", locale: "en-GB", complete: true },
]);

/**
 * @param {string} code
 * @returns {Readonly<Language> | null}
 */
export function languageOf(code) {
  return LANGUAGES.find((language) => language.code === code) ?? null;
}

/**
 * @param {string} code
 * @returns {string}
 */
export function localeOf(code) {
  return languageOf(code)?.locale ?? code;
}
