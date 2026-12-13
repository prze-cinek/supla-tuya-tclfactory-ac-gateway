// EventStreamClient: snapshot after open with buffered events, Lost after 3 s,
// 35 s of silence, the ping event, 3 failures then GET /status (WF3, BR5.1-BR5.3).

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  EventStreamClient,
  LOST_AFTER_MS,
  SILENCE_MS,
  openRawStream,
} from "../../gateway/panel/static/js/services/events.js";
import { FakeSource, FakeTimers, flush } from "./helpers.mjs";

function setup({ syncResult = true, status = { status: 200, code: null } } = {}) {
  const timers = new FakeTimers();
  const sources = [];
  const events = [];
  const states = [];
  const flags = { login: 0, misconfigured: 0 };
  /** @type {(value: boolean) => void} */
  let releaseSync = () => {};
  let syncCalls = 0;
  const client = new EventStreamClient({
    createSource: (url) => {
      const source = new FakeSource(url);
      sources.push(source);
      return source;
    },
    timers,
    sync: () => {
      syncCalls += 1;
      return syncResult === "manual"
        ? new Promise((resolve) => {
            releaseSync = resolve;
          })
        : Promise.resolve(syncResult);
    },
    checkStatus: async () => status,
    onEvent: (name, data) => events.push([name, data]),
    onState: (state) => states.push(state),
    onLoginRequired: () => (flags.login += 1),
    onMisconfigured: () => (flags.misconfigured += 1),
  });
  return { timers, sources, events, states, flags, client, release: (v) => releaseSync(v), syncs: () => syncCalls };
}

test("events during the snapshot wait in the buffer and follow it (BR5.1)", async () => {
  const t = setup({ syncResult: "manual" });
  t.client.start();
  const [source] = t.sources;
  source.emit("open");
  await flush();
  assert.equal(t.client.state, "Syncing");
  source.emit("state_update", { device_id: "a", state_revision: 4 });
  assert.equal(t.events.length, 0);
  t.release(true);
  await flush();
  assert.deepEqual(t.events, [["state_update", { device_id: "a", state_revision: 4 }]]);
  assert.equal(t.client.state, "Live");
  source.emit("command_result", { command_id: "c" });
  assert.equal(t.events.length, 2);
  assert.deepEqual(t.states, ["Connecting", "Syncing", "Live"]);
});

test("an error reconnects; Lost after 3 s without a stream, Live again after open", async () => {
  const t = setup();
  t.client.start();
  t.sources[0].emit("open");
  await flush();
  t.sources[0].emit("error");
  await flush();
  assert.equal(t.sources[0].closed, true);
  assert.equal(t.client.state, "Reconnecting");
  await t.timers.advance(1000);
  assert.equal(t.sources.length, 2, "first retry after 1 s");
  t.sources[1].emit("error");
  await flush();
  await t.timers.advance(LOST_AFTER_MS - 1000);
  assert.equal(t.client.state, "Lost");
  await t.timers.advance(3000);
  t.sources[2].emit("open");
  await flush();
  assert.equal(t.client.state, "Live");
  assert.equal(t.syncs(), 2, "a new snapshot after the reconnect");
});

test("35 s without any frame counts as a lost stream; ping events keep it alive", async () => {
  const t = setup();
  t.client.start();
  t.sources[0].emit("open");
  await flush();
  await t.timers.advance(SILENCE_MS - 5000);
  t.sources[0].emit("ping", {});
  await t.timers.advance(SILENCE_MS - 1);
  assert.equal(t.client.state, "Live");
  assert.equal(t.events.length, 0, "ping is not an event for the store");
  await t.timers.advance(1);
  assert.equal(t.client.state, "Reconnecting");
  assert.equal(t.sources[0].closed, true);
});

test("after 3 failed attempts a 401 from /status ends in LoginRequired", async () => {
  const t = setup({ status: { status: 401, code: "unauthorized" } });
  t.client.start();
  for (let i = 0; i < 3; i += 1) {
    t.sources.at(-1).emit("error");
    await flush();
    await t.timers.advance(3000);
  }
  assert.equal(t.client.state, "LoginRequired");
  assert.equal(t.flags.login, 1);
  const count = t.sources.length;
  await t.timers.advance(60_000);
  assert.equal(t.sources.length, count, "no more attempts");
});

test("503 password_invalid stops the stream; other answers retry every 10 s", async () => {
  const bad = setup({ status: { status: 503, code: "password_invalid" } });
  bad.client.start();
  for (let i = 0; i < 3; i += 1) {
    bad.sources.at(-1).emit("error");
    await flush();
    await bad.timers.advance(3000);
  }
  assert.equal(bad.flags.misconfigured, 1);
  assert.equal(bad.client.state, "Stopped");

  const busy = setup({ status: { status: 200, code: null } });
  busy.client.start();
  for (let i = 0; i < 2; i += 1) {
    busy.sources.at(-1).emit("error");
    await flush();
    await busy.timers.advance(3000);
  }
  busy.sources.at(-1).emit("error");
  await flush();
  const count = busy.sources.length;
  await busy.timers.advance(9_999);
  assert.equal(busy.sources.length, count);
  await busy.timers.advance(1);
  assert.equal(busy.sources.length, count + 1);
});

test("a failed snapshot counts as a failure and a broken frame is ignored", async () => {
  const t = setup({ syncResult: false });
  t.client.start();
  t.sources[0].emit("open");
  await flush();
  assert.equal(t.client.state, "Reconnecting");
  for (const listener of t.sources[0].listeners.get("state_update")) {
    listener({ data: "{not json" });
  }
  assert.equal(t.events.length, 0);
  t.client.stop();
  assert.equal(t.client.state, "Stopped");
});

test("the raw stream of S5 passes only raw_dps of its device", () => {
  const sources = [];
  const seen = [];
  const close = openRawStream(
    (url) => {
      const source = new FakeSource(url);
      sources.push(source);
      return source;
    },
    "living room",
    (data) => seen.push(data.changed),
  );
  assert.equal(sources[0].url, "/events?raw_device=living%20room");
  sources[0].emit("raw_dps", { device_id: "living room", changed: { 1: true }, at: "t" });
  sources[0].emit("raw_dps", { device_id: "other", changed: { 2: 1 }, at: "t" });
  assert.deepEqual(seen, [{ 1: true }]);
  close();
  assert.equal(sources[0].closed, true);
});
