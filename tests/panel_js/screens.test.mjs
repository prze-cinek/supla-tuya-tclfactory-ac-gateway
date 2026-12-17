// Pure parts of the screens: the router, the add wizard checks and the 422
// field mapping (BR6.1, BR6.7), test connection texts (BR6.2), the capture
// value (BR7.2) and raw DPS rows (BR7.1).

import assert from "node:assert/strict";
import { test } from "node:test";

import { resolveRoute } from "../../gateway/panel/static/js/app.js";
import {
  isIpv4,
  placeError,
  testResultKey,
  validateBasic,
  validateKeys,
} from "../../gateway/panel/static/js/screens/add-device.js";
import {
  BASE_STATE,
  captureValue,
  doneValue,
  guideText,
  meterValue,
  MODES,
  resultTone,
  startBody,
} from "../../gateway/panel/static/js/screens/capture.js";
import { optionText, valueGroup, valueLabel } from "../../gateway/panel/static/js/components/controls.js";
import { featureIcon } from "../../gateway/panel/static/js/screens/device.js";
import {
  currentPeriod,
  daySegments,
  programSummary,
  quarterTime,
} from "../../gateway/panel/static/js/components/schedule.js";
import { mergeRawDps } from "../../gateway/panel/static/js/screens/diagnostics.js";
import { I18n } from "../../gateway/panel/static/js/services/i18n.js";
import { fail } from "./helpers.mjs";

const PROPS = { profiles: ["AC-like-Fresh"], activeIds: ["salon"], reservedIds: ["office"] };
const VALUES = {
  id: "bedroom",
  name: "Bedroom",
  address: "192.168.1.102",
  profile_id: "AC-like-Fresh",
  protocol_version: "auto",
  device_id: "",
  local_key: "",
};

test("the router sends to S1, S2 or the locked notice by mode and session", () => {
  const open = { mode: "open", loggedIn: false };
  const anon = { mode: "protected", loggedIn: false };
  const user = { mode: "protected", loggedIn: true };
  assert.equal(resolveRoute("#/", open).name, "tiles");
  assert.deepEqual(resolveRoute("#/device/a%20b", open).params, ["a b"]);
  assert.equal(resolveRoute("#/devices", open).locked, true);
  assert.equal(resolveRoute("#/devices", user).locked, false);
  assert.deepEqual([resolveRoute("#/status", anon).name, resolveRoute("#/status", anon).redirect], ["login", "#/login"]);
  assert.equal(resolveRoute("#/login", user).redirect, "#/");
  assert.equal(resolveRoute("#/nowhere", open).redirect, "#/");
  assert.equal(resolveRoute("#/help/password", { mode: "misconfigured", loggedIn: false }).name, "help");
  assert.equal(resolveRoute("#/", { mode: "misconfigured", loggedIn: false }).name, "login");
  assert.deepEqual(resolveRoute("#/diagnostics/abc/capture", user).params, ["abc"]);
  assert.deepEqual(resolveRoute("#/diagnostics/abc/capture/verify_write", user).params, ["abc", "verify_write"]);
  assert.equal(resolveRoute("#/diagnostics/abc/capture/Verify", user).redirect, "#/");
});

test("step 1 checks id, name, IPv4, profile and protocol version (BR6.1)", () => {
  assert.deepEqual(validateBasic(VALUES, PROPS), { errors: {}, info: null });
  const bad = validateBasic(
    { ...VALUES, id: "Bed Room", name: "  ", address: "192.168.1.256", profile_id: "x", protocol_version: "9" },
    PROPS,
  );
  assert.deepEqual(Object.keys(bad.errors).sort(), ["address", "id", "name", "profile_id", "protocol_version"]);
  assert.equal(validateBasic({ ...VALUES, id: "salon" }, PROPS).errors.id, "wizard.error_id_exists");
  assert.deepEqual(validateBasic({ ...VALUES, id: "office" }, PROPS), { errors: {}, info: "wizard.info_reserved" });
  assert.equal(isIpv4("10.0.0.1"), true);
  assert.equal(isIpv4("10.0.0"), false);
  assert.equal(isIpv4("01.2.3.4.5"), false);
  assert.deepEqual(Object.keys(validateKeys(VALUES)).sort(), ["device_id", "local_key"]);
  assert.deepEqual(validateKeys({ ...VALUES, device_id: "a", local_key: "b" }), {});
});

test("every row of the BR6.7 table goes to its step and field", () => {
  const rows = [
    ["id", 1, "id"],
    ["name", 1, "name"],
    ["address", 1, "address"],
    ["profile_id", 1, "profile_id"],
    ["protocol_version", 1, "protocol_version"],
    ["device_id", 2, "device_id"],
    ["local_key", 2, "local_key"],
  ];
  for (const [field, step, target] of rows) {
    const placed = placeError(fail(422, "validation_error", field));
    assert.deepEqual([placed.step, placed.field], [step, target], field);
  }
  assert.deepEqual(placeError(fail(422, "validation_error", "channel_range")), {
    step: 3,
    field: null,
    key: "wizard.error_channel_range",
  });
  assert.equal(placeError(fail(422, "validation_error")).key, "wizard.error_rejected");
  assert.equal(placeError(fail(422, "validation_error", "devices.x.connection")).step, 3);
  assert.deepEqual(placeError(fail(409, "conflict_active_id")).step, 1);
  assert.equal(placeError(fail(409, "secret_store_locked")).key, "error.secret_store_locked");
});

test("test connection results have their own texts", () => {
  assert.equal(testResultKey("ok"), "wizard.test_ok");
  assert.equal(testResultKey("auth_error"), "wizard.test_auth_error");
  assert.equal(testResultKey("unknown_protocol"), "wizard.test_unknown_protocol");
  assert.equal(testResultKey("timeout"), "wizard.test_timeout");
  assert.equal(testResultKey("anything else"), "wizard.test_timeout");
});

test("the capture value: script target when empty, temperature in C also from F", () => {
  assert.equal(captureValue("value", "  heat ", "C"), "heat");
  assert.equal(captureValue("value", "   ", "C"), "");
  assert.equal(captureValue("value", "x".repeat(65), "C"), null);
  assert.equal(captureValue("temperature", "22,5", "C"), 22.5);
  assert.equal(captureValue("temperature", "72", "F"), 22.2);
  assert.equal(captureValue("temperature", "warm", "C"), null);
  assert.equal(captureValue("change", "", "C"), "");
});

test("guided texts: temperature in the user's unit, value names as they are", () => {
  const seen = [];
  const t = (key, params) => {
    seen.push([key, params]);
    return `${key}:${params?.value ?? ""}`;
  };
  assert.equal(guideText(t, "temperature_cool", 25.5, { unit: "C", lang: "pl" }), "capture_guide.temperature_cool:25,5 °C");
  assert.equal(guideText(t, "temperature_heat", 22, { unit: "F", lang: "en" }), "capture_guide.temperature_heat:72 °F");
  assert.equal(guideText(t, "mode_heat", "heat", { unit: "C", lang: "en" }), "capture_guide.mode_heat:heat");
  assert.equal(guideText(t, "setup_heat", null, { unit: "C", lang: "en" }), "capture_guide.setup_heat:");
  assert.equal(BASE_STATE.length, 7);
  const label = (group, value) => `${group}.${value}`;
  const both = (key, params) => `${key}|${params?.function}|${params?.value}`;
  assert.equal(
    guideText(both, "verify_set", "heat", { unit: "C", lang: "en", fn: "mode", label }),
    "capture_guide.verify_set|function.mode|mode.heat",
  );
  assert.equal(
    guideText(both, "verify_write_on", true, { unit: "C", lang: "en", fn: "features.eco", label }),
    "capture_guide.verify_write_on|function.features.eco|value.on",
  );
  assert.equal(
    guideText(both, "verify_set", "x1", { unit: "C", lang: "en", fn: "features.other", label }),
    "capture_guide.verify_set|function.features.other|x1",
  );
});

test("start requests of the modes and meter readings", () => {
  assert.deepEqual(MODES, ["discover", "verify", "verify_write", "energy"]);
  assert.deepEqual(startBody("discover", "both", false, "pl"), { language: "pl", mode: "discover", source: "both" });
  assert.deepEqual(startBody("energy", "both", true, "en"), { language: "en", mode: "energy" });
  assert.deepEqual(startBody("verify_write", "remote", false, "en"), {
    language: "en",
    mode: "verify",
    write: true,
    source: "none",
  });
  assert.equal(startBody("verify_write", "remote", true, "en").source, "remote");
  assert.equal(meterValue(" 120,54 "), 120.54);
  assert.equal(meterValue(""), null);
  assert.equal(meterValue("-1"), null);
  assert.equal(meterValue("dużo"), null);
  assert.equal(captureValue("meter", "3.5", "C"), 3.5);
});

test("a step result has a tone for its badge; a mismatch or a no is a problem", () => {
  assert.equal(resultTone({ status: "single_dp", verdict: "match" }), "ok");
  assert.equal(resultTone({ status: "multiple_dps" }), "ok");
  assert.equal(resultTone({ status: "skipped", verdict: "mismatch" }), "muted");
  assert.equal(resultTone({ status: "meter_reading" }), "info");
  assert.equal(resultTone({ status: "single_dp", verdict: "mismatch" }), "danger");
  assert.equal(resultTone({ status: "single_dp", user_confirmed: "no" }), "danger");
  assert.equal(resultTone({ status: "not_visible_locally" }), "warn");
  assert.equal(resultTone({ status: "single_dp", user_confirmed: "unsure" }), "warn");
});

test("the done value is the typed meter reading, not the one of the first drawing", () => {
  // The screen is drawn with an empty field; the user types 0,3 and clicks.
  assert.equal(doneValue("meter", "", false, "C"), null);
  assert.equal(doneValue("meter", "0,3", true, "C"), 0.3);
  assert.equal(doneValue("meter", "0.43", false, "C"), 0.43);
  assert.equal(doneValue("temperature", "", false, "C"), "");
  assert.equal(doneValue("temperature", "77", true, "F"), 25);
  assert.equal(doneValue("temperature", "x", true, "C"), null);
});

test("raw DPS rows follow changes and new DPs are unknown", () => {
  const rows = [{ dp: "1", value: true, function: "power", confidence: "device_schema", changed_at: null }];
  const next = mergeRawDps(rows, { 1: false, 20: 7 }, "t2");
  assert.deepEqual(next.map((row) => [row.dp, row.value, row.function, row.changed_at]), [
    ["1", false, "power", "t2"],
    ["20", 7, null, "t2"],
  ]);
  assert.equal(rows[0].value, true, "the old rows are not changed");
});

test("a profile value has a text in both languages, or a readable form of the raw value", () => {
  const pl = new I18n("pl", { "fan.medium_low": "Średnio-niski", "value.on": "włączone", "toggle.on": "włączone" });
  assert.equal(optionText(pl, "fan", "medium_low"), "Średnio-niski");
  // A value the panel has no text for yet is not shown as a raw code.
  assert.equal(optionText(pl, "fan", "super_quiet"), "Super quiet");
  assert.equal(optionText(pl, "fan", "__"), "__");
  assert.equal(valueGroup("fan_speed"), "fan");
  assert.equal(valueGroup("features.fresh_fan"), "fan");
  assert.equal(valueGroup("features.eco"), "value");
  assert.equal(valueLabel(pl, "features.humidity_current", 45, { unit: "C" }), "45 %");
  assert.equal(valueLabel(pl, "features.eco", true, { unit: "C" }), "włączone");
});

test("every feature has an icon; an unknown one gets the neutral icon", () => {
  assert.equal(featureIcon("humidity_current"), "droplet");
  assert.equal(featureIcon("quiet"), "moon");
  assert.equal(featureIcon("something_new"), "dots");
});

test("the panel dictionaries have a text for every fan speed of the profiles", async () => {
  const { readFileSync } = await import("node:fs");
  for (const lang of ["pl", "en"]) {
    const dict = JSON.parse(readFileSync(new URL(`../../gateway/panel/static/i18n/${lang}.json`, import.meta.url), "utf8"));
    for (const value of ["auto", "silent", "low", "medium_low", "medium", "medium_high", "high", "turbo", "off"]) {
      assert.ok(dict[`fan.${value}`], `${lang} fan.${value}`);
    }
  }
});

test("schedule: a day becomes periods of the same program", () => {
  const day = "0".repeat(24) + "1".repeat(64) + "2".repeat(8);
  assert.deepEqual(daySegments(day), [
    { program: 0, start: 0, end: 24 },
    { program: 1, start: 24, end: 88 },
    { program: 2, start: 88, end: 96 },
  ]);
  // One program all day is one period; an unknown character is "no program".
  assert.deepEqual(daySegments("3".repeat(96)), [{ program: 3, start: 0, end: 96 }]);
  assert.deepEqual(daySegments("x".repeat(96)), [{ program: 0, start: 0, end: 96 }]);
  assert.equal(quarterTime(0), "0:00");
  assert.equal(quarterTime(25), "6:15");
  assert.equal(quarterTime(96), "24:00");
});

test("schedule: the period now and when it ends", () => {
  const days = Array(7).fill("0".repeat(24) + "1".repeat(64) + "0".repeat(8));
  assert.deepEqual(currentPeriod({ available: true, days, now: { day: 2, minute: 6 * 60 } }), {
    program: 1,
    until: 88,
  });
  assert.deepEqual(currentPeriod({ available: true, days, now: { day: 6, minute: 1439 } }), {
    program: 0,
    until: 96,
  });
  // No days (no schedule yet) or a day out of range: nothing.
  assert.equal(currentPeriod({ available: false, now: { day: 0, minute: 0 } }), null);
  assert.equal(currentPeriod({ available: true, days, now: { day: 9, minute: 0 } }), null);
});

test("schedule: a program says its mode and set points", () => {
  const i18n = new I18n("pl", { "mode.heat": "Grzanie", "mode.auto": "Auto", "schedule.off": "Wyłączony" });
  const heat = { id: 1, mode: "heat", heat: 21, cool: null };
  assert.equal(programSummary(i18n, heat, "C"), "Grzanie 21,0 °C");
  assert.equal(programSummary(i18n, { id: 2, mode: "auto", heat: 20, cool: 24 }, "C"), "Auto 20,0 °C – 24,0 °C");
  assert.equal(programSummary(i18n, { id: 3, mode: "off", heat: null, cool: null }, "C"), "Wyłączony");
  assert.equal(programSummary(i18n, undefined, "C"), "Wyłączony");
  assert.match(programSummary(i18n, heat, "F"), /°F$/);
});
