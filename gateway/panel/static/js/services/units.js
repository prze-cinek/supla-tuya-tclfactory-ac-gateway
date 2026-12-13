// UnitFormatter: degrees C from the API shown in C or F (BR8.2).
// The API and SUPLA always use C; F is only a display: C x 9/5 + 32, an
// integer for the target temperature and 0.1 for the current temperature.

/** @typedef {import("../types.js").Unit} Unit */
/** @typedef {"target" | "current"} TemperatureKind */

/**
 * @param {number} celsius
 * @returns {number}
 */
export function toFahrenheit(celsius) {
  return (celsius * 9) / 5 + 32;
}

/**
 * Degrees F typed by the user back to C on the profile grid (capture, BR7.2).
 * @param {number} fahrenheit
 * @returns {number}
 */
export function toCelsius(fahrenheit) {
  return ((fahrenheit - 32) * 5) / 9;
}

/**
 * @param {number | undefined} step
 * @returns {number}
 */
function stepDecimals(step) {
  if (!step || Number.isInteger(step)) {
    return 0;
  }
  const text = String(step);
  return text.includes(".") ? text.split(".")[1].length : 1;
}

/**
 * The number shown for a temperature in C, or `null` without a value.
 * @param {unknown} celsius
 * @param {{ unit: Unit, kind: TemperatureKind, step?: number, lang?: string }} options
 * @returns {string | null}
 */
export function formatTemperature(celsius, options) {
  if (typeof celsius !== "number" || !Number.isFinite(celsius)) {
    return null;
  }
  let value = celsius;
  let decimals = options.kind === "current" ? 1 : stepDecimals(options.step);
  if (options.unit === "F") {
    value = toFahrenheit(celsius);
    decimals = options.kind === "current" ? 1 : 0;
  }
  const factor = 10 ** decimals;
  const rounded = Math.round(value * factor) / factor;
  return new Intl.NumberFormat(options.lang ?? "en", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
    useGrouping: false,
  }).format(rounded);
}

/**
 * @param {Unit} unit
 * @returns {string}
 */
export function unitSymbol(unit) {
  return unit === "F" ? "°F" : "°C";
}

/**
 * The text for `aria-valuetext` and announcements: number and unit.
 * @param {unknown} celsius
 * @param {{ unit: Unit, kind: TemperatureKind, step?: number, lang?: string }} options
 * @returns {string}
 */
export function temperatureText(celsius, options) {
  const number = formatTemperature(celsius, options);
  return number === null ? "--.-" : `${number} ${unitSymbol(options.unit)}`;
}

/**
 * The next target temperature in C after +/- on the profile grid (BR4.5).
 * @param {number} value
 * @param {1 | -1} direction
 * @param {{ minimum?: number, maximum?: number, step?: number }} range
 * @returns {number}
 */
export function stepTemperature(value, direction, range) {
  const step = range.step && range.step > 0 ? range.step : 1;
  const next = Math.round((value + direction * step) * 1000) / 1000;
  const low = range.minimum ?? Number.NEGATIVE_INFINITY;
  const high = range.maximum ?? Number.POSITIVE_INFINITY;
  return Math.min(high, Math.max(low, next));
}
