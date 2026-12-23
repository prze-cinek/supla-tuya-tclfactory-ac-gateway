// I18n and Preferences: texts with parameters, error codes to texts, the two
// dictionaries with the same keys, the core and the parts of the lazy screens,
// language choice and stored preferences (BR8.1).

import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";

import { SCREEN_TEXTS } from "../../gateway/panel/static/js/app.js";
import { I18n, loadDictionary, loadParts } from "../../gateway/panel/static/js/services/i18n.js";
import { FALLBACK, LANGUAGES, languageOf, localeOf } from "../../gateway/panel/static/js/services/languages.js";
import { KEYS, Preferences, browserLanguage } from "../../gateway/panel/static/js/services/prefs.js";

const STATIC = new URL("../../gateway/panel/static/", import.meta.url);
const read = (name) => JSON.parse(readFileSync(new URL(`i18n/${name}.json`, STATIC), "utf8"));
const partNames = (lang) =>
  readdirSync(new URL(`i18n/${lang}/`, STATIC))
    .filter((file) => file.endsWith(".json"))
    .map((file) => file.slice(0, -".json".length))
    .sort();
const PARTS = partNames("en");
const PL = read("pl");
const EN = read("en");
const PL_PARTS = Object.fromEntries(PARTS.map((part) => [part, read(`pl/${part}`)]));
const EN_PARTS = Object.fromEntries(PARTS.map((part) => [part, read(`en/${part}`)]));
const ERROR_CODES = [
  "password_required", "password_invalid", "unauthorized", "too_many_attempts", "busy",
  "forbidden_origin", "payload_too_large", "too_many_streams", "rate_limited", "not_found",
  "conflict_active_id", "validation_error", "device_offline", "unconfirmed_function",
  "out_of_range", "secret_store_locked", "panel_file_unusable", "reservation_active",
  "confirm_mismatch", "reset_refused", "channel_range_full", "pause_refused", "capture_active", "invalid_step_action", "internal_error",
];

test("every language of the list has its files, no unknown key, no empty text; a complete one has every key", () => {
  const codes = readdirSync(new URL("i18n/", STATIC)).filter((file) => file.endsWith(".json")).map((file) => file.slice(0, -5));
  assert.deepEqual(LANGUAGES.map(({ code }) => code).sort(), codes.sort());
  assert.equal(languageOf(FALLBACK)?.complete, true);
  const params = (text) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
  for (const { code, name, locale, complete } of LANGUAGES) {
    assert.ok(name && Intl.NumberFormat.supportedLocalesOf(locale).length === 1, code);
    const parts = existsSync(new URL(`i18n/${code}/`, STATIC)) ? partNames(code) : [];
    assert.deepEqual(parts.filter((part) => !PARTS.includes(part)), [], code);
    if (complete) {
      assert.deepEqual(parts, PARTS, code);
    }
    const pairs = [["core", EN, read(code)], ...parts.map((part) => [part, EN_PARTS[part], read(`${code}/${part}`)])];
    for (const [file, en, own] of pairs) {
      const where = `${code} ${file}`;
      assert.deepEqual(Object.keys(own).filter((key) => !(key in en)), [], where);
      if (complete) {
        assert.deepEqual(Object.keys(own).sort(), Object.keys(en).sort(), where);
      }
      for (const [key, value] of Object.entries(own)) {
        assert.equal(typeof value, "string", `${where} ${key}`);
        assert.notEqual(value.trim(), "", `${where} ${key}`);
        assert.deepEqual(params(value), params(en[key]), `${where}: placeholders of ${key}`);
      }
    }
  }
});

test("a language that is not complete shows English for what it misses", async () => {
  const files = {
    "/i18n/en.json": { a: "one", b: "two" },
    "/i18n/xx.json": { a: "eins" },
    "/i18n/en/diag.json": { c: "three" },
  };
  const fetchImpl = async (url) => ({ ok: url in files, json: async () => files[url] });
  assert.deepEqual(await loadDictionary("xx", fetchImpl), { a: "eins", b: "two" });
  assert.deepEqual(await loadDictionary("xx", fetchImpl, "diag"), { c: "three" });
  await assert.rejects(loadDictionary("xx", async () => ({ ok: false, json: async () => ({}) })), /en not loaded/);
  assert.equal(localeOf("pl"), "pl-PL");
  assert.equal(localeOf("xx"), "xx");
});

test("a key lives in one file only and every part is used by a lazy screen", () => {
  /** @type {Map<string, string>} */
  const where = new Map(Object.keys(PL).map((key) => [key, "core"]));
  for (const part of PARTS) {
    for (const key of Object.keys(PL_PARTS[part])) {
      assert.equal(where.get(key), undefined, `${key} in ${part} and ${where.get(key)}`);
      where.set(key, part);
    }
  }
  const used = new Set(Object.values(SCREEN_TEXTS).flat());
  assert.deepEqual([...used].sort(), PARTS);
});

// The i18n keys a module names as string literals: "group.key", a template
// start `group.key_${...}` and the group of a call like `i18n.value("group", x)`.
const GROUPS = new Set([PL, ...Object.values(PL_PARTS)].flatMap((dict) => Object.keys(dict).map((key) => key.split(".")[0])));
const source = (path) => readFileSync(new URL(`js/${path}`, STATIC), "utf8");
function literalKeys(path) {
  const text = source(path);
  const found = [];
  for (const match of text.matchAll(/["'`]([a-z_]+(?:\.[a-z0-9_]+)+\.?)(["'`]|\$\{)/g)) {
    if (GROUPS.has(match[1].split(".")[0])) {
      found.push({ text: match[1], prefix: match[2] === "${" || match[1].endsWith(".") });
    }
  }
  for (const match of text.matchAll(/\(\s*["']([a-z_]+)["']\s*,/g)) {
    if (GROUPS.has(match[1])) {
      found.push({ text: `${match[1]}.`, prefix: true });
    }
  }
  return found;
}
function staticImports(path) {
  const base = new URL(path, "http://x/js/");
  return [...source(path).matchAll(/^import\s[^;]*?from\s+"(\.{1,2}\/[^"]+)";/gm)].map((match) =>
    new URL(match[1], base).pathname.replace(/^\/js\//, ""),
  );
}
function closure(start) {
  const seen = new Set();
  const queue = [start];
  while (queue.length) {
    const path = queue.shift();
    if (!seen.has(path)) {
      seen.add(path);
      queue.push(...staticImports(path));
    }
  }
  return seen;
}
function assertKnown(paths, dictionary, where) {
  for (const path of paths) {
    for (const { text, prefix } of literalKeys(path)) {
      // An exact literal may also be a group (`i18n.value("capture.verdict", x)`).
      const starts = (start) => Object.keys(dictionary).some((key) => key.startsWith(start));
      const known = prefix ? starts(text) : text in dictionary || starts(`${text}.`);
      assert.ok(known, `${path} uses ${text} that is not in ${where}`);
    }
  }
}

test("the modules loaded at the start use only keys of the core dictionary", () => {
  const eager = closure("app.js");
  assert.ok(eager.has("screens/tiles.js") && !eager.has("screens/capture.js"));
  assertKnown(eager, PL, "the core");
});

test("each lazy screen finds its keys in the core and in its parts", () => {
  const modules = {
    device: "screens/device.js",
    devices: "screens/devices.js",
    diagnostics: "screens/diagnostics.js",
    capture: "screens/capture.js",
    "new-device": "screens/new-device.js",
    "device-health": "screens/device-health.js",
  };
  assert.deepEqual(Object.keys(modules).sort(), Object.keys(SCREEN_TEXTS).sort());
  for (const [name, path] of Object.entries(modules)) {
    const dictionary = Object.assign({}, PL, ...SCREEN_TEXTS[name].map((part) => PL_PARTS[part]));
    assertKnown(closure(path), dictionary, `core + ${SCREEN_TEXTS[name].join(", ")}`);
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

test("loadParts adds only the missing parts of the language of the dictionary", async () => {
  const urls = [];
  const fetchImpl = async (url) => {
    urls.push(url);
    return { ok: true, json: async () => ({ [`${url}.text`]: "x" }) };
  };
  const i18n = new I18n("en", { "app.name": "Gateway" });
  await loadParts(i18n, ["capture", "diag"], fetchImpl);
  await loadParts(i18n, ["diag", "health"], fetchImpl);
  assert.deepEqual(urls, ["/i18n/en/capture.json", "/i18n/en/diag.json", "/i18n/en/health.json"]);
  assert.deepEqual([...i18n.parts].sort(), ["capture", "diag", "health"]);
  assert.equal(i18n.t("app.name"), "Gateway");
  assert.ok(i18n.has("/i18n/en/health.json.text"));
  await assert.rejects(loadParts(i18n, ["newdev"], async () => ({ ok: false, json: async () => ({}) })), /en\/newdev/);
  assert.equal(i18n.parts.has("newdev"), false);
});
