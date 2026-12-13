// UnitFormatter: degrees C from the API shown in C or F (BR8.2), the +/- step
// on the profile grid with limits (BR4.5) and F typed in the capture wizard.

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  formatTemperature,
  stepTemperature,
  temperatureText,
  toCelsius,
  toFahrenheit,
  unitSymbol,
} from "../../gateway/panel/static/js/services/units.js";

test("C x 9/5 + 32", () => {
  assert.equal(toFahrenheit(0), 32);
  assert.equal(toFahrenheit(100), 212);
  assert.equal(toFahrenheit(22), 71.6);
  assert.ok(Math.abs(toCelsius(71.6) - 22) < 1e-9);
});

test("F: the target temperature is an integer, the current one has 0.1", () => {
  assert.equal(formatTemperature(22, { unit: "F", kind: "target" }), "72");
  assert.equal(formatTemperature(24.5, { unit: "F", kind: "current" }), "76.1");
  assert.equal(temperatureText(22.5, { unit: "F", kind: "target" }), "73 °F");
});

test("C follows the decimals of the profile step and the language", () => {
  assert.equal(formatTemperature(22, { unit: "C", kind: "target", step: 1 }), "22");
  assert.equal(formatTemperature(22, { unit: "C", kind: "target", step: 0.5 }), "22.0");
  assert.equal(formatTemperature(22.5, { unit: "C", kind: "target", step: 0.5, lang: "pl" }), "22,5");
  assert.equal(formatTemperature(24, { unit: "C", kind: "current" }), "24.0");
  assert.equal(unitSymbol("C"), "°C");
});

test("no value gives null and --.- text", () => {
  assert.equal(formatTemperature(null, { unit: "C", kind: "current" }), null);
  assert.equal(formatTemperature("22", { unit: "C", kind: "current" }), null);
  assert.equal(formatTemperature(Number.NaN, { unit: "F", kind: "target" }), null);
  assert.equal(temperatureText(undefined, { unit: "C", kind: "current" }), "--.-");
});

test("+/- moves one step in C and stops at the limits", () => {
  const range = { minimum: 16, maximum: 31, step: 0.5 };
  assert.equal(stepTemperature(22, 1, range), 22.5);
  assert.equal(stepTemperature(16.5, -1, range), 16);
  assert.equal(stepTemperature(16, -1, range), 16);
  assert.equal(stepTemperature(31, 1, range), 31);
  assert.equal(stepTemperature(20.1, 1, { step: 0.1 }), 20.2);
  assert.equal(stepTemperature(20, 1, {}), 21, "step 1 without a profile step");
});
