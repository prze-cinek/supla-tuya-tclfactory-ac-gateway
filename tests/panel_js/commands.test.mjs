// CommandDispatcher: debounce, pending and confirmed values, fallback timeout,
// error answers, retry with the same command_id, superseded texts (BR4.3,
// BR4.4, BR4.7-BR4.10).

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  CommandDispatcher,
  DEBOUNCE_MS,
  MESSAGE_MS,
} from "../../gateway/panel/static/js/services/commands.js";
import { shownValue } from "../../gateway/panel/static/js/services/state.js";
import { FakeApi, FakeTimers, device, fail, flush, ok, storeWith } from "./helpers.mjs";

function setup(answer = () => ok({ duplicate: false }, 202), devices = [device()]) {
  const timers = new FakeTimers();
  const store = storeWith(devices, { commandConfirmS: 10 });
  const api = new FakeApi(answer);
  let next = 0;
  const announced = [];
  const commands = new CommandDispatcher({
    api,
    store,
    timers,
    newId: () => `cmd-${(next += 1)}`,
    announce: (deviceId, key) => announced.push([deviceId, key]),
  });
  return { timers, store, api, commands, announced };
}

const shown = (store, field, id = "living-room") =>
  shownValue(store.get(), store.get().devices.find((d) => d.id === id), field);

test("+/- taps are collected and sent once 600 ms after the last one", async () => {
  const { timers, store, api, commands } = setup();
  commands.queue("living-room", "target_temperature", 23);
  await timers.advance(400);
  commands.queue("living-room", "target_temperature", 24);
  await timers.advance(DEBOUNCE_MS - 1);
  assert.equal(api.calls.length, 0);
  assert.deepEqual(shown(store, "target_temperature"), { value: 24, pending: true, held: false });
  await timers.advance(1);
  assert.equal(api.calls.length, 1);
  assert.equal(api.calls[0].path, "/devices/living-room/commands");
  assert.deepEqual(api.calls[0].body, { command_id: "cmd-1", changes: { target_temperature: 24 } });
});

test("power goes at once and takes the collected temperature with it", async () => {
  const { timers, api, commands } = setup();
  commands.queue("living-room", "target_temperature", 25);
  await commands.sendNow("living-room", "power", false);
  assert.equal(api.calls.length, 1);
  assert.deepEqual(api.calls[0].body.changes, { target_temperature: 25, power: false });
  await timers.advance(DEBOUNCE_MS * 2);
  assert.equal(api.calls.length, 1, "the debounce timer was cancelled");
});

test("confirmed keeps the value; other results bring back the confirmed one with a message", async () => {
  const { store, commands, announced } = setup();
  await commands.sendNow("living-room", "power", false);
  commands.onResult({ command_id: "cmd-1", status: "confirmed" });
  assert.equal(shown(store, "power").pending, false);
  assert.equal(store.get().messages["living-room"], undefined);
  assert.deepEqual(announced.at(-1), ["living-room", "cmd.confirmed"]);

  await commands.sendNow("living-room", "power", false);
  commands.onResult({ command_id: "cmd-2", status: "rejected_unconfirmed_function" });
  assert.deepEqual(shown(store, "power"), { value: true, pending: false, held: false });
  assert.equal(store.get().messages["living-room"].key, "cmd.unconfirmed");
});

test("no result after command_confirm_s + 5 s falls back with the timeout text", async () => {
  const { timers, store, commands } = setup();
  await commands.sendNow("living-room", "power", false);
  await timers.advance(14_999);
  assert.equal(shown(store, "power").pending, true);
  await timers.advance(1);
  assert.deepEqual(shown(store, "power"), { value: true, pending: false, held: false });
  assert.equal(store.get().messages["living-room"].key, "cmd.timeout");
  await timers.advance(MESSAGE_MS);
  assert.equal(store.get().messages["living-room"], undefined, "the message goes after 8 s");
});

test("429 rate_limited restores the confirmed value and is not retried", async () => {
  const { store, api, commands } = setup(() => fail(429, "rate_limited"));
  await commands.sendNow("living-room", "power", false);
  assert.equal(api.calls.length, 1);
  assert.deepEqual(shown(store, "power"), { value: true, pending: false, held: false });
  assert.equal(store.get().messages["living-room"].key, "cmd.rate_limited");
});

test("a network failure is retried once with the same command_id", async () => {
  const answers = [fail(0, "network"), ok({ duplicate: false }, 202)];
  const { api, store, commands } = setup(() => answers.shift());
  await commands.sendNow("living-room", "power", false);
  assert.equal(api.calls.length, 2);
  assert.equal(api.calls[0].body.command_id, api.calls[1].body.command_id);
  assert.equal(shown(store, "power").pending, true);

  const twice = setup(() => fail(0, "network"));
  await twice.commands.sendNow("living-room", "power", false);
  assert.equal(twice.api.calls.length, 2);
  assert.equal(twice.store.get().messages["living-room"].key, "cmd.network");
});

test("superseded: silent for a newer command of this tab, two texts otherwise (BR4.9)", async () => {
  const { store, commands } = setup();
  await commands.sendNow("living-room", "target_temperature", 23);
  await commands.sendNow("living-room", "target_temperature", 24);
  commands.onResult({ command_id: "cmd-1", status: "superseded", superseded_by: "cmd-2" });
  assert.equal(store.get().messages["living-room"], undefined);
  assert.deepEqual(shown(store, "target_temperature"), { value: 24, pending: true, held: false });

  commands.onResult({ command_id: "cmd-2", status: "superseded", superseded_by: "from-supla" });
  assert.equal(store.get().messages["living-room"].key, "cmd.superseded_other");
  await commands.sendNow("living-room", "power", false);
  commands.onResult({ command_id: "cmd-3", status: "superseded" });
  assert.equal(store.get().messages["living-room"].key, "cmd.superseded_external");
});

test("devices are independent and a new interaction clears the message", async () => {
  const other = device({ id: "bedroom", name: "Bedroom" });
  const { timers, store, api, commands } = setup(
    (method, path) => (path.includes("bedroom") ? fail(409, "device_offline") : ok({}, 202)),
    [device(), other],
  );
  commands.queue("living-room", "target_temperature", 23);
  await commands.sendNow("bedroom", "power", false);
  assert.equal(api.calls.length, 1, "the living-room collection keeps waiting");
  assert.equal(store.get().messages.bedroom.key, "cmd.offline");
  await timers.advance(DEBOUNCE_MS);
  assert.equal(api.calls.length, 2);
  commands.queue("bedroom", "target_temperature", 20);
  assert.equal(store.get().messages.bedroom, undefined);
  commands.reset();
  await flush();
  assert.deepEqual(store.get().pending, {});
});

test("held: the unit is off, the command ends without an error message", async () => {
  const { store, commands, announced } = setup();
  await commands.sendNow("living-room", "target_temperature", 20);
  commands.onResult({ command_id: "cmd-1", status: "held" });
  assert.equal(shown(store, "target_temperature").pending, false);
  assert.equal(store.get().messages["living-room"], undefined);
  assert.deepEqual(announced.at(-1), ["living-room", "cmd.held"]);
});
