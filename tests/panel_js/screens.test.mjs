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
import { captureValue } from "../../gateway/panel/static/js/screens/capture.js";
import { mergeRawDps } from "../../gateway/panel/static/js/screens/diagnostics.js";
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

test("the capture value: trimmed name, temperature in C also from F", () => {
  assert.equal(captureValue("value", "  heat ", "C"), "heat");
  assert.equal(captureValue("value", "   ", "C"), null);
  assert.equal(captureValue("value", "x".repeat(65), "C"), null);
  assert.equal(captureValue("temperature", "22,5", "C"), 22.5);
  assert.equal(captureValue("temperature", "72", "F"), 22.2);
  assert.equal(captureValue("temperature", "warm", "C"), null);
  assert.equal(captureValue("change", "", "C"), "");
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
