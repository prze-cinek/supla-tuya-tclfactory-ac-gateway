// State helpers: events applied to the device list (BR5.1, BR5.4, BR5.5),
// shown values (BR4.4) and when controls work (BR4.6).

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyEvent,
  applySnapshot,
  controlsEnabled,
  flatten,
  mergeState,
  shownValue,
} from "../../gateway/panel/static/js/services/state.js";
import { device, storeWith } from "./helpers.mjs";

const stateOf = (devices = [device()], patch = {}) => storeWith(devices, patch).get();

test("state_update with an old revision is skipped, a newer one merges its fields only", () => {
  const state = stateOf();
  assert.equal(applyEvent(state, "state_update", { device_id: "living-room", state_revision: 3, state: { power: false } }), state);
  const next = applyEvent(state, "state_update", {
    device_id: "living-room",
    state_revision: 4,
    state: { target_temperature: 25 },
    connection_state: "online",
    source: "external",
    last_change_at: "2026-12-12T10:00:00Z",
  });
  const updated = next.devices[0];
  assert.equal(updated.state.target_temperature, 25);
  assert.equal(updated.state.power, true, "fields not in the event stay");
  assert.equal(updated.last_change_source, "external");
  assert.equal(updated.last_change_at, "2026-12-12T10:00:00Z");
});

test("an unknown source without a value change keeps the last change info", () => {
  const state = stateOf([device({ last_change_source: "panel", last_change_at: "t1" })]);
  const same = applyEvent(state, "state_update", {
    device_id: "living-room",
    state_revision: 5,
    state: { power: true },
    connection_state: "offline",
    source: "unknown",
    last_change_at: null,
  });
  assert.equal(same.devices[0].last_change_source, "panel");
  assert.equal(same.devices[0].last_change_at, "t1");
  assert.equal(same.devices[0].connection_state, "offline");
});

test("features are nested in the state and flat in the field names", () => {
  assert.deepEqual(flatten({ power: true, features: { eco: false } }), { power: true, "features.eco": false });
  assert.deepEqual(mergeState({ features: { eco: false, turbo: true } }, { features: { eco: true } }), {
    features: { eco: true, turbo: true },
  });
});

test("command_result removes the server-side pending command", () => {
  const pending = { command_id: "other-tab", source: "panel", changes: { power: false } };
  const state = stateOf([device({ pending_commands: [pending], pending })]);
  assert.deepEqual(shownValue(state, state.devices[0], "power"), { value: false, pending: true, held: false });
  const next = applyEvent(state, "command_result", { device_id: "living-room", command_id: "other-tab" });
  assert.deepEqual(next.devices[0].pending_commands, []);
  assert.deepEqual(shownValue(next, next.devices[0], "power"), { value: true, pending: false, held: false });
  assert.equal(applyEvent(next, "command_result", { device_id: "living-room", command_id: "x" }), next);
});

test("own pending value wins over the server pending and the confirmed value", () => {
  const state = stateOf([device()], {
    pending: { "living-room": { target_temperature: { value: 26, commandId: "c1" } } },
  });
  assert.deepEqual(shownValue(state, state.devices[0], "target_temperature"), { value: 26, pending: true, held: false });
  assert.deepEqual(shownValue(state, state.devices[0], "power"), { value: true, pending: false, held: false });
});

test("device_list replaces the list and drops pending values of removed devices", () => {
  const state = stateOf([device()], { pending: { "living-room": { power: { value: false, commandId: null } } } });
  const next = applyEvent(state, "device_list", { devices: [device({ id: "bedroom" })] });
  assert.deepEqual(next.devices.map((d) => d.id), ["bedroom"]);
  assert.deepEqual(next.pending, {});
  assert.equal(applySnapshot(state, []).devicesLoaded, true);
  assert.equal(applyEvent(state, "unknown_event", {}), state);
  assert.equal(applyEvent(state, "state_update", "not an object"), state);
});

test("controls work only online, with a live stream and without a configuration error", () => {
  const online = device();
  assert.equal(controlsEnabled(stateOf([online]), online), true);
  assert.equal(controlsEnabled(stateOf([online], { stream: "Lost" }), online), false);
  assert.equal(controlsEnabled(stateOf([online], { mode: "misconfigured" }), online), false);
  const offline = device({ connection_state: "offline" });
  assert.equal(controlsEnabled(stateOf([offline]), offline), false);
  const broken = device({ config_error: { field: "profile", value: "x", expected: "known profile" } });
  assert.equal(controlsEnabled(stateOf([broken]), broken), false);
  const connection = applyEvent(stateOf([online]), "connection", { device_id: "living-room", connection_state: "offline" });
  assert.equal(connection.devices[0].connection_state, "offline");
});

test("a held value is shown until the unit is on; state_update brings and clears it", () => {
  const state = stateOf([device()]);
  const update = (revision, held) => ({ device_id: "living-room", state: {}, state_revision: revision, source: "unknown", held });
  const next = applyEvent(state, "state_update", update(900, { target_temperature: 20, features: { eco: true } }));
  assert.deepEqual(shownValue(next, next.devices[0], "target_temperature"), { value: 20, pending: false, held: true });
  assert.deepEqual(shownValue(next, next.devices[0], "features.eco"), { value: true, pending: false, held: true });
  assert.equal(next.devices[0].last_change_source, state.devices[0].last_change_source);
  const after = applyEvent(next, "state_update", update(901, {}));
  assert.equal(shownValue(after, after.devices[0], "target_temperature").held, false);
});
