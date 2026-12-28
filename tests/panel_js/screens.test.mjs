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
  hypothesesOf,
  meterValue,
  MODES,
  resultTone,
  startBody,
  uncheckedFunctions,
} from "../../gateway/panel/static/js/screens/capture.js";
import { optionText, valueGroup, valueLabel } from "../../gateway/panel/static/js/components/controls.js";
import { optionShapes } from "../../gateway/panel/static/js/components/option-picture.js";
import { compareFeatures, energyNote, energyText, FEATURES, featureIcon, featurePlace, isSwitch } from "../../gateway/panel/static/js/screens/device.js";
import { versionText } from "../../gateway/panel/static/js/components/shell.js";
import {
  clampView,
  durationText,
  niceTicks,
  panView,
  runs,
  summarize,
  summarizeEnergy,
  timeTicks,
  zoomView,
} from "../../gateway/panel/static/js/components/history.js";
import {
  currentPeriod,
  daySegments,
  nextChange,
  nextChangeText,
  programSummary,
  quarterTime,
} from "../../gateway/panel/static/js/components/schedule.js";
import { roomBadge, roomReason, unitTarget } from "../../gateway/panel/static/js/components/room.js";
import { moveThreshold } from "../../gateway/panel/static/js/components/room-settings.js";
import { journalText, seconds, shown } from "../../gateway/panel/static/js/screens/device-health.js";
import { deviceTileLook, mergeRawDps } from "../../gateway/panel/static/js/screens/diagnostics.js";
import { pictureError } from "../../gateway/panel/static/js/screens/devices.js";
import { currentPictureUrl, pictureFormat, pictureUrl } from "../../gateway/panel/static/js/components/picture.js";
import { backupPasswordProblem, sizeText } from "../../gateway/panel/static/js/components/backup.js";
import { dpChangeLines } from "../../gateway/panel/static/js/components/dp-change.js";
import {
  functionLabel,
  PROFILE_ID_PATTERN,
  suggestProfileId,
  wizardStage,
} from "../../gateway/panel/static/js/screens/new-device.js";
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
  assert.deepEqual(resolveRoute("#/new-device", user).params, []);
  assert.equal(resolveRoute("#/new-device", user).name, "new-device");
  assert.deepEqual(resolveRoute("#/new-device/new-unit", user).params, ["new-unit"]);
  assert.equal(resolveRoute("#/new-device/a/b", user).redirect, "#/");
  assert.equal(resolveRoute("#/diagnostics/ac-1/health", user).name, "device-health");
  assert.deepEqual(resolveRoute("#/diagnostics/ac-1/health", user).params, ["ac-1"]);
  assert.equal(resolveRoute("#/diagnostics/ac-1/health/x", user).redirect, "#/");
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
    "capture_guide.verify_write_on|function.eco|value.on",
  );
  assert.equal(
    guideText(both, "verify_set", "x1", { unit: "C", lang: "en", fn: "features.other", label }),
    "capture_guide.verify_set|function.other|x1",
  );
});

test("only the not checked functions of a comparison with a base profile are offered", () => {
  const findings = [
    { kind: "read_confirmed", function: "power" },
    { kind: "not_checked", function: "features.light" },
    { kind: "measured", function: "current_temperature" },
    { kind: "not_checked", function: "features.beep" },
  ];
  assert.deepEqual(uncheckedFunctions({ base_profile_id: "AC-like-Teta", findings }), [
    "features.light",
    "features.beep",
  ]);
  assert.deepEqual(uncheckedFunctions({ base_profile_id: null, findings }), []);
  assert.deepEqual(uncheckedFunctions({ base_profile_id: "AC-like-Teta", findings: [] }), []);
  assert.deepEqual(uncheckedFunctions(null), []);
});

test("the hypotheses of a profile: steps and DPs to watch; anything else is none", () => {
  const data = {
    steps: ["eco", "sleep"],
    watch: [
      { function: "features.fault_code", dp: "20" },
      { function: "features.sleep", dp: null },
    ],
  };
  assert.deepEqual(hypothesesOf(data), data);
  assert.deepEqual(hypothesesOf(null), { steps: [], watch: [] });
  assert.deepEqual(hypothesesOf({ steps: "eco", watch: {} }), { steps: [], watch: [] });
  assert.deepEqual(hypothesesOf({ steps: ["eco", 7], watch: [null, { dp: "20" }, { function: "x", dp: 20 }] }), {
    steps: ["eco"],
    watch: [{ function: "x", dp: null }],
  });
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
  const pl = new I18n("pl", { "fan.medium_low": "Średnio-niski", "value.on": "włączone", "toggle.on": "włączone", "value.no": "nie" });
  assert.equal(optionText(pl, "fan", "medium_low"), "Średnio-niski");
  // A value the panel has no text for yet is not shown as a raw code.
  assert.equal(optionText(pl, "fan", "super_quiet"), "Super quiet");
  assert.equal(optionText(pl, "fan", "__"), "__");
  assert.equal(valueGroup("fan_speed"), "fan");
  assert.equal(valueGroup("features.fresh_fan"), "fan");
  assert.equal(valueGroup("features.louver_vertical"), "louver");
  assert.equal(valueGroup("features.eco"), "value");
  assert.equal(valueLabel(pl, "features.humidity_current", 45, { unit: "C" }), "45 %");
  assert.equal(valueLabel(pl, "features.pm25", 12, { unit: "C" }), "12 µg/m³");
  assert.equal(valueLabel(pl, "features.compressor_frequency", 42, { unit: "C" }), "42 Hz");
  assert.equal(valueLabel(pl, "features.filter_dirty", false, { unit: "C" }), "nie");
  assert.equal(valueLabel(pl, "features.eco", true, { unit: "C" }), "włączone");
});

test("energy sums have two decimals; the note says since when, for the first 30 days", () => {
  const pl = new I18n("pl", { "energy.since": "Liczone od {day}", "energy.waiting": "Czeka" });
  assert.equal(energyText(pl, null), "–");
  assert.equal(energyText(pl, undefined), "–");
  assert.equal(energyText(pl, 0), "0,00");
  assert.equal(energyText(pl, 3.456), "3,46");
  const now = new Date("2026-12-30T10:00:00").getTime();
  assert.equal(energyNote(pl, "2026-12-23", now), "Liczone od 23 grudnia");
  assert.equal(energyNote(pl, "2026-11-01", now), "");
  assert.equal(energyNote(pl, null, now), "Czeka");
});

test("history: mean and highest power and the use of the window", () => {
  const view = { start: 1000, end: 3000 };
  const none = { mean: null, max: null, kwh: null };
  assert.deepEqual(summarizeEnergy(null, view), none);
  const power = /** @type {[number, number, number][]} */ ([[400, 9000, 1500], [1000, 600, 100], [1600, 900, 150]]);
  assert.deepEqual(summarizeEnergy({ step_s: 600, power, bars: [] }, view), { mean: 750, max: 900, kwh: 0.25 });
  assert.deepEqual(summarizeEnergy({ step_s: 600, power, bars: [] }, { start: 5000, end: 6000 }), none);
});

test("every feature has an icon; an unknown one gets the neutral icon", () => {
  assert.equal(featureIcon("humidity_current"), "droplet");
  assert.equal(featureIcon("uv"), "stethoscope");
  assert.equal(featureIcon("fault_code"), "alert-triangle");
  assert.equal(featureIcon("anti_mould"), "droplet");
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

test("schedule: the next change on the tile, over midnight and the week", () => {
  const days = Array(7).fill("0".repeat(24) + "1".repeat(64) + "0".repeat(8));
  const at = (day, minute) => ({ available: true, enabled: true, days, now: { day, minute } });
  assert.deepEqual(nextChange(at(0, 7 * 60)), { program: 0, day: 0, quarter: 88, inDays: 0 });
  assert.deepEqual(nextChange(at(2, 23 * 60)), { program: 1, day: 3, quarter: 24, inDays: 1 });
  assert.deepEqual(nextChange(at(6, 23 * 60)), { program: 1, day: 0, quarter: 24, inDays: 1 });
  // One program all week, or no days: no change to show.
  assert.equal(nextChange({ available: true, days: Array(7).fill("2".repeat(96)), now: { day: 0, minute: 0 } }), null);
  assert.equal(nextChange({ available: false, now: { day: 0, minute: 0 } }), null);
  const i18n = new I18n("pl", {
    "schedule.next_at": "o {time}",
    "schedule.next_tomorrow": "jutro {time}",
    "schedule.next_day": "{day} {time}",
    "schedule.program": "Program {n}",
    "schedule.no_program": "bez programu",
    "schedule.day.4": "Pt",
    "mode.heat": "Grzanie",
  });
  const programs = [{ id: 1, mode: "heat", heat: 21, cool: null }];
  const line = nextChangeText(i18n, { ...at(2, 23 * 60), programs }, "C");
  assert.equal(line?.text, "jutro 6:00 → Grzanie 21,0\u00a0°C");
  assert.equal(line?.full, "jutro 6:00: Program 1, Grzanie 21,0\u00a0°C");
  assert.equal(nextChangeText(i18n, { ...at(0, 7 * 60), programs }, "C")?.text, "o 22:00 → bez programu");
  const friday = Array(7).fill("0".repeat(96));
  friday[4] = "1".repeat(96);
  assert.equal(nextChangeText(i18n, { ...at(1, 0), days: friday, programs }, "C")?.text, "Pt 0:00 → Grzanie 21,0\u00a0°C");
  // Manual mode or no schedule: no line.
  assert.equal(nextChangeText(i18n, { ...at(0, 0), enabled: false, programs }, "C"), null);
  assert.equal(nextChangeText(i18n, null, "C"), null);
});

test("history: zoom keeps the anchor, pan and zoom stay inside the limits", () => {
  const limits = { min: 0, max: 100_000, minSpan: 3600 };
  const zoomed = zoomView({ start: 10_000, end: 20_000 }, 0.5, 12_000, limits);
  assert.deepEqual(zoomed, { start: 11_000, end: 16_000 });
  // Never shorter than an hour, never longer than the limits.
  assert.equal(zoomView(zoomed, 0.01, 12_000, limits).end - zoomView(zoomed, 0.01, 12_000, limits).start, 3600);
  assert.deepEqual(zoomView({ start: 0, end: 90_000 }, 10, 50_000, limits), { start: 0, end: 100_000 });
  // A pan past the end is moved back, its length kept.
  assert.deepEqual(panView({ start: 90_000, end: 99_000 }, 5000, limits), { start: 91_000, end: 100_000 });
  assert.deepEqual(panView({ start: 1000, end: 5000 }, -9000, limits), { start: 0, end: 4000 });
  assert.deepEqual(clampView({ start: 50, end: 40 }, limits), { start: 50, end: 3650 });
});

test("history: round ticks and time ticks at local hours and days", () => {
  assert.deepEqual(niceTicks(17.3, 22.4, 5), { min: 16, max: 24, ticks: [16, 18, 20, 22, 24] });
  assert.deepEqual(niceTicks(21, 21, 3).ticks, [20, 21, 22]);
  assert.deepEqual(niceTicks(Number.NaN, 5), { min: 0, max: 1, ticks: [0, 1] });
  const midnight = new Date(2026, 11, 17, 0, 0, 0).getTime() / 1000;
  const hourly = timeTicks(midnight - 1800, midnight + 6 * 3600, 8);
  assert.equal(hourly[0].ts, midnight);
  assert.equal(hourly[0].day, true);
  assert.equal(hourly[1].ts - hourly[0].ts, 3600);
  const daily = timeTicks(midnight - 3600, midnight + 6 * 86400, 8);
  assert.ok(daily.every((tick) => tick.day && new Date(tick.ts * 1000).getHours() === 0));
  assert.equal(daily.length, 7);
});

test("history: lines break at gaps and missing values; the summary", () => {
  /** @type {any[]} */
  const points = [
    [0, 18, 18, 18, 22, 40],
    [60, 19, 18.5, 19.5, 22, null],
    [120, null, null, null, 22, 41],
    [180, 21.8, 21.5, 22, 22, 42],
    [600, 22, 22, 22, 22, 42],
  ];
  assert.deepEqual(runs(points, 1, 60).map((run) => run.map((point) => point[0])), [[0, 60], [180], [600]]);
  assert.deepEqual(runs(points, 4, 60).map((run) => run.length), [4, 1]);
  const summary = summarize({ enabled: true, from: 0, to: 600, step_s: 60, points, periods: [[0, 600, "heat"]] }, { start: 0, end: 600 });
  assert.deepEqual(summary, { min: 18, max: 22, mean: (18 + 19 + 21.8 + 22) / 4, onSeconds: 600, reach: 180 });
  // A change of mode while running is not a switch-on; a start already at the target has nothing to reach.
  const later = summarize(
    { enabled: true, from: 0, to: 600, step_s: 60, points, periods: [[0, 120, "heat"], [120, 600, "cool"]] },
    { start: 0, end: 600 },
  );
  assert.equal(later.reach, 180);
  const empty = summarize({ enabled: true, from: 0, to: 60, points: [], periods: [] }, { start: 0, end: 60 });
  assert.deepEqual(empty, { min: null, max: null, mean: null, onSeconds: 0, reach: null });
  const i18n = new I18n("pl", {
    "history.minutes": "{n} min",
    "history.hours": "{n} h",
    "history.hours_minutes": "{h} h {m} min",
    "history.days_hours": "{d} d {h} h",
  });
  assert.equal(durationText(i18n, 1080), "18 min");
  assert.equal(durationText(i18n, 7200), "2 h");
  assert.equal(durationText(i18n, 5100), "1 h 25 min");
  assert.equal(durationText(i18n, 3 * 86400 + 7200), "3 d 2 h");
});

test("new device: the stage follows connection, evidence, sessions and the profile", () => {
  /** @type {any} */
  const base = {
    device_id: "new-unit",
    profile_id: "diagnostic-only",
    diagnostic_only: true,
    origin: "panel",
    connection_state: "online",
    protocol_version: "3.3",
    dps: [],
    matches: [],
    checklist: [{ function: "power", status: "unknown" }],
    captures: [],
  };
  assert.equal(wizardStage(null), 1);
  assert.equal(wizardStage({ ...base, connection_state: "auth_error" }), 2);
  assert.equal(wizardStage(base), 3);
  assert.equal(wizardStage({ ...base, checklist: [{ function: "power", status: "likely" }] }), 3);
  assert.equal(wizardStage({ ...base, checklist: [{ function: "power", status: "seen" }] }), 4);
  const session = { capture_id: "c", mode: "discover", status: "done", complete: true };
  assert.equal(wizardStage({ ...base, captures: [session] }), 5);
  assert.equal(wizardStage({ ...base, captures: [{ ...session, mode: "energy" }] }), 3);
  assert.equal(wizardStage({ ...base, diagnostic_only: false, profile_id: "x" }), 6);
});

test("new device: profile names and function labels", () => {
  assert.equal(suggestProfileId("new-unit"), "new-unit-model");
  assert.equal(suggestProfileId("Salon AC_2"), "salon-ac-2-model");
  assert.equal(suggestProfileId("___"), "new-model");
  assert.ok(suggestProfileId("x".repeat(80)).length <= 64);
  assert.ok(PROFILE_ID_PATTERN.test("ac-like-salon"));
  assert.ok(!PROFILE_ID_PATTERN.test("a"));
  assert.ok(!PROFILE_ID_PATTERN.test("-lead"));
  assert.ok(!PROFILE_ID_PATTERN.test("with space"));
  const i18n = new I18n("pl", { "function.power": "zasilanie", "function.humidity_current": "wilgotność" });
  assert.equal(functionLabel(i18n, "power"), "zasilanie");
  assert.equal(functionLabel(i18n, "features.humidity_current"), "wilgotność");
  assert.equal(functionLabel(i18n, "features.unknown_thing"), "unknown_thing");
});

test("device health: values, times and journal lines", () => {
  assert.equal(shown(null), "-");
  assert.equal(shown(undefined), "-");
  assert.equal(shown("cool"), "cool");
  assert.equal(shown(22.5), "22.5");
  assert.equal(shown({ a: 1 }), '{"a":1}');
  assert.equal(seconds(null), "-");
  assert.equal(seconds(420), "420 ms");
  assert.equal(seconds(1250), "1.25 s");
  assert.equal(seconds(12_340), "12.3 s");
  const i18n = new I18n("pl", {
    "source.supla": "SUPLA",
    "source.external": "poza bramką",
    "conn.auth_error": "błąd klucza",
    "conn.online": "połączony",
    "health.command_status.timeout": "brak potwierdzenia",
    "health.journal_command": "{source}: {changes} – {status} po {s} s",
    "health.journal_state": "{source}: {changes}",
    "health.journal_dp": "{changes}",
    "health.journal_connection_error": "{state} ({kind})",
    "health.journal_room_heat": "grzałaby: {room}, {unit}, {power}",
  });
  const command = { ts: 0, kind: "command", data: { source: "supla", changes: { power: true }, status: "timeout", duration_ms: 10_000 } };
  assert.equal(journalText(i18n, command), "SUPLA: power=true – brak potwierdzenia po 10.0 s");
  const state = { ts: 0, kind: "state", data: { source: "external", changed: { mode: "cool", target_temperature: 22 } } };
  assert.equal(journalText(i18n, state), "poza bramką: mode=cool, target_temperature=22");
  assert.equal(journalText(i18n, { ts: 0, kind: "dp", data: { changed: { 1: false } } }), "1=false");
  assert.equal(journalText(i18n, { ts: 0, kind: "connection", data: { state: "online" } }), "połączony");
  const lost = { ts: 0, kind: "connection", data: { state: "auth_error", error_kind: "auth" } };
  assert.equal(journalText(i18n, lost), "błąd klucza (auth)");
  const room = { ts: 0, kind: "room", data: { advice: "heat", temperature: 18.5, unit_temperature: 21, power: false } };
  assert.equal(journalText(i18n, room), "grzałaby: 18.5, 21, false");
  // an unknown status keeps its raw value
  assert.match(journalText(i18n, { ...command, data: { ...command.data, status: "new_status" } }), /new_status/);
});

test("diagnostics: a device tile shows the connection, or that the profile is missing", () => {
  assert.deepEqual(deviceTileLook({ connection_state: "online" }), { dot: "dot-ok", key: "conn.online" });
  assert.deepEqual(deviceTileLook({ connection_state: "connecting" }), { dot: "dot-warn", key: "conn.connecting" });
  assert.deepEqual(deviceTileLook({ connection_state: "auth_error" }), { dot: "dot-bad", key: "conn.auth_error" });
  assert.deepEqual(deviceTileLook({ connection_state: "offline" }), { dot: "dot-bad", key: "conn.offline" });
  // a diagnostic device says so whatever its connection
  assert.deepEqual(deviceTileLook({ connection_state: "online", diagnostic_only: true }), { dot: "dot-warn", key: "diag.no_profile" });
});

test("picture: the upload format comes from the extension, any case", () => {
  assert.equal(pictureFormat("klimatyzator.PNG"), "png");
  assert.equal(pictureFormat("photo.jpeg"), "jpg");
  assert.equal(pictureFormat("photo.JPG"), "jpg");
  assert.equal(pictureFormat("outline.svg"), "svg");
  assert.equal(pictureFormat("unit.v2.dxf"), "dxf");
  // DWG must be saved as DXF first; other files and no extension are refused
  assert.equal(pictureFormat("unit.dwg"), null);
  assert.equal(pictureFormat("photo.gif"), null);
  assert.equal(pictureFormat("README"), null);
  assert.equal(pictureFormat("toString"), null);
  assert.equal(pictureFormat("x.constructor"), null);
});

test("picture: the address carries the version; no picture, no address", () => {
  assert.equal(
    pictureUrl({ id: "ac 1", image: { type: "svg", version: "abc123", source: "dxf" } }),
    "/api/v1/devices/ac%201/image?v=abc123",
  );
  assert.equal(pictureUrl({ id: "ac-1", image: null }), null);
  assert.equal(pictureUrl({ id: "ac-1" }), null);
  assert.equal(pictureUrl({ id: "ac-1", image: /** @type {any} */ ({ type: "png" }) }), null);
});

test("picture: the one for the power of the unit, the only one always", () => {
  const image = { type: "png", version: "on1", source: "png" };
  const imageOff = { type: "png", version: "off1", source: "png" };
  const url = (/** @type {object} */ rest) =>
    currentPictureUrl(/** @type {any} */ ({ id: "ac-1", ...rest }))?.split("/image?")[1] ?? null;
  assert.equal(url({ image, image_off: imageOff, state: { power: true } }), "v=on1");
  assert.equal(url({ image, image_off: imageOff, state: { power: false } }), "power=off&v=off1");
  assert.equal(url({ image, image_off: imageOff, state: {} }), "v=on1"); // the power is not known yet
  assert.equal(url({ image, image_off: null, state: { power: false } }), "v=on1");
  assert.equal(url({ image: null, image_off: imageOff, state: { power: true } }), "power=off&v=off1");
  assert.equal(url({ state: { power: true } }), null);
});

test("picture: a refused upload says why, from the field", () => {
  const i18n = new I18n("pl", {
    "devices.picture_error.unsafe_svg": "Skrypt w SVG",
    "devices.picture_error.too_large": "Za duży",
    "error.not_found": "Nie znaleziono",
    "error.generic": "Błąd",
  });
  assert.equal(pictureError(i18n, fail(422, "invalid_image", "unsafe_svg")), "Skrypt w SVG");
  assert.equal(pictureError(i18n, fail(413, "payload_too_large")), "Za duży");
  // an unknown reason, or another error, falls back to the error text
  assert.equal(pictureError(i18n, fail(422, "invalid_image", "new_reason")), "Błąd");
  assert.equal(pictureError(i18n, fail(404, "not_found")), "Nie znaleziono");
});

test("backup: the password needs 12-128 characters and the same twice", () => {
  assert.equal(backupPasswordProblem("test-backup-pass", "test-backup-pass"), null);
  assert.equal(backupPasswordProblem("short", "short"), "backup.password_length");
  assert.equal(backupPasswordProblem("x".repeat(129), "x".repeat(129)), "backup.password_length");
  assert.equal(backupPasswordProblem("test-backup-pass", "test-backup-pas"), "backup.password_mismatch");
  assert.equal(backupPasswordProblem("", ""), "backup.password_length");
});

test("backup: sizes in kB below 1 MB, in MB above", () => {
  assert.equal(sizeText(2048, "en"), "2 kB");
  assert.equal(sizeText(0, "en"), "0 kB");
  assert.equal(sizeText(3 * 1024 * 1024 + 512 * 1024, "en"), "3.5 MB");
  assert.equal(sizeText(1536, "pl"), "1,5 kB");
});

test("DP change: protocol, lost functions, missing and new DPs; empty parts left out", () => {
  const change = {
    since: "2026-12-18T12:00:00+00:00",
    baseline_since: "2026-12-01T12:00:00+00:00",
    protocol_before: "3.3",
    protocol_now: "3.5",
    added: ["140"],
    missing: ["2", "39"],
    missing_functions: ["target_temperature", "features.light"],
    unknown_added: ["140"],
  };
  const lines = dpChangeLines(change, (name) => name.replace(/^features\./, "").toUpperCase());
  assert.deepEqual(lines, [
    { key: "dp_change.protocol", params: { before: "3.3", now: "3.5" } },
    { key: "dp_change.missing_functions", params: { functions: "TARGET_TEMPERATURE, LIGHT" } },
    { key: "dp_change.missing", params: { dps: "2, 39" } },
    { key: "dp_change.added", params: { dps: "140" } },
  ]);
  const onlyNew = { ...change, protocol_now: "3.3", missing: [], missing_functions: [] };
  assert.deepEqual(dpChangeLines(onlyNew, String), [{ key: "dp_change.added", params: { dps: "140" } }]);
  const unknownProtocol = { ...change, protocol_before: null, added: [], missing: [], missing_functions: [] };
  assert.deepEqual(dpChangeLines(unknownProtocol, String), [
    { key: "dp_change.protocol", params: { before: "?", now: "3.5" } },
  ]);
});

test("the header shows the gateway version only when it is known", () => {
  assert.equal(versionText("0.1.20"), "v0.1.20");
  assert.equal(versionText(undefined), "");
  assert.equal(versionText(""), "");
  assert.equal(versionText("0.0.0+unknown"), "");
});

test("a feature has one place, whatever its type, access or evidence", () => {
  const kinds = [
    { access: "writable", type: "boolean" },
    { access: "writable", type: "enum", values: ["off", "on"] },
    { access: "read_only", type: "boolean" },
    { access: "read_only", type: "enum", values: ["off", "standard", "child"], unconfirmed: true },
  ];
  for (const name of Object.keys(FEATURES)) {
    for (const cap of kinds) {
      assert.equal(featurePlace(name, cap), FEATURES[name].place, name);
    }
  }
  assert.equal(FEATURES.gentle_wind.place, "functions");
  assert.equal(FEATURES.quiet.place, "functions");
  assert.equal(FEATURES.filter_dirty.place, "readings");
  // a feature of a user's profile that the table does not know
  assert.equal(featurePlace("new_one", kinds[0]), "functions");
  assert.equal(featurePlace("new_one", kinds[1]), "functions");
  assert.equal(featurePlace("new_one", { access: "writable", type: "enum", values: ["a", "b"] }), "settings");
  assert.equal(featurePlace("new_one", { access: "read_only", type: "integer" }), "readings");
  assert.deepEqual(["zz", "beep", "aa", "eco"].sort(compareFeatures), ["eco", "beep", "aa", "zz"]);
});

test("every choice of the settings has its own drawing", () => {
  const fan = ["auto", "silent", "low", "medium_low", "medium", "medium_high", "high", "turbo"];
  const fresh = ["off", "low", "medium", "high", "auto"];
  const vertical = ["off", "top", "upper", "middle", "lower", "bottom"];
  const horizontal = ["off", "left", "left_centre", "centre", "right_centre", "right"];
  const shapes = (/** @type {[string, string, string, string[]]} */ ...args) =>
    optionShapes(...args).map((shape) => shape.join(" "));
  const strong = (/** @type {string[]} */ list) => list.filter((shape) => shape.startsWith("pic-strong")).length;
  for (const [group, field, values] of /** @type {[string, string, string[]][]} */ ([
    ["fan", "fan_speed", fan],
    ["fan", "features.fresh_fan", fresh],
    ["swing", "swing", ["off", "horizontal", "vertical"]],
    ["louver", "features.louver_vertical", vertical],
    ["louver", "features.louver_horizontal", horizontal],
  ])) {
    const drawn = values.map((value) => shapes(group, field, value, values));
    assert.equal(new Set(drawn.map((list) => list.join())).size, values.length, field);
    assert.ok(drawn.every((list) => list.length > 0), field);
  }
  const arcs = (/** @type {string[]} */ list) => list.filter((shape) => shape.startsWith("pic-arc")).length;
  assert.equal(arcs(shapes("fan", "fan_speed", "silent", fan)), 1);
  assert.equal(arcs(shapes("fan", "features.fresh_fan", "off", fresh)), 0);
  const ring = shapes("fan", "fan_speed", "turbo", fan);
  assert.equal(ring[1].replace("pic-arc", "pic-ring"), ring[0]); // the top speed fills the ring
  assert.equal(strong(shapes("louver", "features.louver_vertical", "off", vertical)), 0);
  assert.deepEqual(shapes("value", "features.other", "a", ["a", "b"]), []);
});

test("an on/off function is a switch, as a boolean or as a choice", () => {
  assert.equal(isSwitch({ access: "writable", type: "boolean" }), true);
  assert.equal(isSwitch({ access: "writable", type: "enum", values: ["off", "on"] }), true);
  assert.equal(isSwitch({ access: "writable", type: "enum", values: ["off", "standard"] }), false);
  assert.equal(isSwitch({ access: "writable", type: "enum", values: ["off", "on", "auto"] }), false);
  assert.equal(isSwitch(undefined), false);
});

test("every feature of the shipped profiles has a place, and a label when it is visible", async () => {
  const { readFileSync, readdirSync } = await import("node:fs");
  const dir = new URL("../../profiles/", import.meta.url);
  const text = (/** @type {URL} */ url) => readFileSync(url, "utf8");
  const dicts = ["pl", "en"].map((lang) =>
    JSON.parse(text(new URL(`../../gateway/panel/static/i18n/${lang}.json`, import.meta.url))),
  );
  let seen = 0;
  for (const file of readdirSync(dir).filter((name) => name.startsWith("AC-like-"))) {
    for (const block of text(new URL(file, dir)).split(/\n(?=  [a-z])/)) {
      const name = /^  features\.([a-z0-9_]+):/.exec(block)?.[1];
      if (!name) {
        continue;
      }
      seen += 1;
      assert.ok(FEATURES[name], `${file}: add ${name} to FEATURES in device.js`);
      if (!/^    hidden: true$/m.test(block)) {
        for (const dict of dicts) {
          assert.ok(dict[`feature.${name}`], `${file}: no feature.${name} text`);
        }
      }
    }
  }
  assert.ok(seen > 20, `only ${seen} features read`);
});

test("room thermometer: the badge and the sentence for every reading", () => {
  const sensor = (/** @type {any} */ change) => ({
    channel_id: 1234,
    via: /** @type {"server"} */ ("server"),
    mode: /** @type {"heat" | "cool"} */ ("heat"),
    start_at: 19,
    stop_at: 22,
    access: "authorized",
    temperature: 20,
    at: null,
    advice: null,
    control: false,
    phase: null,
    paused_by: null,
    sent_target: null,
    stale: false,
    resting: false,
    long_run: false,
    ...change,
  });
  const look = (/** @type {any} */ change) => [roomBadge(sensor(change)).key, roomReason(sensor(change))];
  assert.deepEqual(look({ temperature: null, access: "waiting" }), ["room.badge.waiting", "room.access.waiting"]);
  assert.deepEqual(look({ temperature: null, access: "rejected" }), ["room.badge.none", "room.access.rejected"]);
  assert.deepEqual(look({}), ["room.badge.no_advice", "room.reason.first"]);
  assert.deepEqual(look({ temperature: 80 }), ["room.badge.no_advice", "room.reason.impossible"]);
  assert.deepEqual(look({ temperature: 18, advice: "heat" }), ["room.badge.heat", "room.reason.heat.start"]);
  assert.deepEqual(look({ advice: "heat" }), ["room.badge.heat", "room.reason.heat.running"]);
  assert.deepEqual(look({ advice: "wait" }), ["room.badge.wait", "room.reason.heat.idle"]);
  assert.deepEqual(look({ temperature: 22, advice: "wait" }), ["room.badge.wait", "room.reason.heat.stop"]);
  const cool = { mode: "cool", start_at: 26, stop_at: 24 };
  assert.deepEqual(look({ ...cool, temperature: 27, advice: "cool" }), ["room.badge.cool", "room.reason.cool.start"]);
  assert.deepEqual(look({ ...cool, temperature: 25, advice: "cool" }), ["room.badge.cool", "room.reason.cool.running"]);
  assert.deepEqual(look({ ...cool, temperature: 24, advice: "wait" }), ["room.badge.wait", "room.reason.cool.stop"]);
  const running = { control: true, phase: "running", advice: "heat", sent_target: 26 };
  assert.deepEqual(look(running), ["room.badge.running.heat", "room.control.running.heat"]);
  assert.deepEqual(look({ ...running, stale: true }), ["room.badge.running.heat", "room.control.stale_running"]);
  assert.deepEqual(look({ ...running, resting: true }), ["room.badge.running.heat", "room.control.resting"]);
  assert.deepEqual(look({ ...running, long_run: true }), ["room.badge.running.heat", "room.control.long_run"]);
  assert.deepEqual(look({ control: true, phase: "idle" }), ["room.badge.idle", "room.control.idle.heat"]);
  assert.deepEqual(look({ control: true, phase: "paused", paused_by: "manual" }), [
    "room.badge.paused",
    "room.control.manual",
  ]);
});

test("room thermometer: the thresholds keep their gap and the unit's target goes past the stop", () => {
  const heat = /** @type {const} */ ({ mode: "heat", start_at: 21.5, stop_at: 22 });
  assert.deepEqual(moveThreshold(heat, "start_at", -1), { ...heat, start_at: 21 });
  assert.deepEqual(moveThreshold(heat, "start_at", 1), { ...heat, start_at: 22, stop_at: 22.5 });
  assert.deepEqual(moveThreshold(heat, "stop_at", -1), { ...heat, start_at: 21, stop_at: 21.5 });
  const top = /** @type {const} */ ({ mode: "heat", start_at: 34.5, stop_at: 35 });
  assert.equal(moveThreshold(top, "start_at", 1), top);
  const cool = /** @type {const} */ ({ mode: "cool", start_at: 24.5, stop_at: 24 });
  assert.deepEqual(moveThreshold(cool, "start_at", -1), { ...cool, start_at: 24, stop_at: 23.5 });
  const range = { minimum: 16, maximum: 31, step: 1 };
  assert.equal(unitTarget({ mode: "heat", start_at: 19, stop_at: 22 }, range), 26);
  assert.equal(unitTarget({ mode: "heat", start_at: 19, stop_at: 22.5 }, range), 27);
  assert.equal(unitTarget({ mode: "heat", start_at: 19, stop_at: 30 }, range), 31);
  assert.equal(unitTarget({ mode: "cool", start_at: 26, stop_at: 24 }, range), 20);
  assert.equal(unitTarget({ mode: "cool", start_at: 20, stop_at: 18 }, range), 16);
  assert.equal(unitTarget({ mode: "heat", start_at: 5, stop_at: 6 }, range), 16);
});
