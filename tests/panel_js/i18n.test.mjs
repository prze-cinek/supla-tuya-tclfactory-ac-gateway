// I18n and Preferences: texts with parameters, error codes to texts, the two
// dictionaries with the same keys, language choice and stored preferences (BR8.1).

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { I18n, loadDictionary } from "../../gateway/panel/static/js/services/i18n.js";
import { KEYS, Preferences, browserLanguage } from "../../gateway/panel/static/js/services/prefs.js";

const read = (lang) =>
  JSON.parse(readFileSync(new URL(`../../gateway/panel/static/i18n/${lang}.json`, import.meta.url), "utf8"));
const PL = read("pl");
const EN = read("en");
const ERROR_CODES = [
  "password_required", "password_invalid", "unauthorized", "too_many_attempts", "busy",
  "forbidden_origin", "payload_too_large", "too_many_streams", "rate_limited", "not_found",
  "conflict_active_id", "validation_error", "device_offline", "unconfirmed_function",
  "out_of_range", "secret_store_locked", "panel_file_unusable", "reservation_active",
  "confirm_mismatch", "reset_refused", "channel_range_full", "pause_refused", "capture_active", "invalid_step_action", "internal_error",
];

test("pl.json and en.json have the same keys and no empty text", () => {
  assert.deepEqual(Object.keys(PL).sort(), Object.keys(EN).sort());
  for (const [key, value] of [...Object.entries(PL), ...Object.entries(EN)]) {
    assert.equal(typeof value, "string", key);
    assert.notEqual(value.trim(), "", key);
  }
  for (const key of Object.keys(PL)) {
    const params = (text) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    assert.deepEqual(params(PL[key]), params(EN[key]), `placeholders of ${key}`);
  }
});

test("every C4 error code has a text in both languages (the server message is never shown)", () => {
  for (const code of ERROR_CODES) {
    assert.ok(PL[`error.${code}`], code);
    assert.ok(EN[`error.${code}`], code);
  }
  const i18n = new I18n("pl", PL);
  assert.equal(i18n.error("rate_limited"), "Za dużo zmian w krótkim czasie. Spróbuj ponownie za chwilę.");
  assert.equal(i18n.error("brand_new_code"), PL["error.generic"]);
  assert.equal(i18n.error(null), PL["error.generic"]);
});

test("t fills placeholders and returns the key when it is missing", () => {
  const i18n = new I18n("en", { greet: "Step {n} of {m}", plain: "x" });
  assert.equal(i18n.t("greet", { n: 2, m: 22 }), "Step 2 of 22");
  assert.equal(i18n.t("greet", { n: 2 }), "Step 2 of {m}");
  assert.equal(i18n.t("missing.key"), "missing.key");
  assert.equal(i18n.value("mode", "cool"), "cool");
  const pl = new I18n("pl", PL);
  assert.equal(pl.value("mode", "cool"), "Chłodzenie");
  assert.equal(pl.value("mode", "turbo-x"), "turbo-x");
});

test("functionName drops the features. prefix and falls back to the name", () => {
  const pl = new I18n("pl", PL);
  assert.equal(pl.functionName("current_temperature"), "temperatura w pokoju");
  assert.equal(pl.functionName("features.beep"), "sygnał dźwiękowy");
  assert.equal(pl.functionName("features.brand_new"), "brand_new");
  assert.equal(pl.functionName(""), "");
});

test("the default language is the first pl or en of the browser, else en", () => {
  assert.equal(browserLanguage(["de-DE", "pl-PL", "en"]), "pl");
  assert.equal(browserLanguage(["en-GB", "pl"]), "en");
  assert.equal(browserLanguage(["fr"]), "en");
  assert.equal(browserLanguage(undefined), "en");
});

test("preferences keep only gw.lang, gw.unit and gw.theme with allowed values", () => {
  const data = new Map();
  const storage = { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v) };
  const prefs = new Preferences(storage, ["pl"]);
  assert.deepEqual(prefs.load(), { lang: "pl", unit: "C", theme: "dark" });
  assert.equal(prefs.save("unit", "F"), true);
  assert.equal(prefs.save("theme", "neon"), false);
  data.set(KEYS.lang, "xx");
  assert.deepEqual(prefs.load(), { lang: "pl", unit: "F", theme: "dark" });
  assert.deepEqual([...data.keys()].sort(), [KEYS.lang, KEYS.unit].sort());
  const broken = new Preferences({ getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } }, ["en"]);
  assert.deepEqual(broken.load(), { lang: "en", unit: "C", theme: "dark" });
  assert.equal(broken.save("lang", "pl"), true);
});

test("loadDictionary fails loudly on a missing or wrong file", async () => {
  const good = await loadDictionary("pl", async () => ({ ok: true, json: async () => ({ a: "b" }) }));
  assert.deepEqual(good, { a: "b" });
  await assert.rejects(loadDictionary("pl", async () => ({ ok: false, json: async () => ({}) })));
  await assert.rejects(loadDictionary("pl", async () => ({ ok: true, json: async () => ["x"] })), TypeError);
});
