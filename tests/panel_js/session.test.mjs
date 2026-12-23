// SessionManager: mode from GET /status, login outcomes, refresh every 60 min
// and on visibility, expiry and logout (WF2, BR1.2-BR1.6, BR1.9).

import assert from "node:assert/strict";
import { test } from "node:test";

import { REFRESH_MS, SessionManager } from "../../gateway/panel/static/js/services/session.js";
import { PageVersion } from "../../gateway/panel/static/js/services/version.js";
import { FakeApi, FakeTimers, fail, ok, storeWith } from "./helpers.mjs";

function setup(answer) {
  const timers = new FakeTimers();
  const store = storeWith([], { mode: "unknown" });
  const api = new FakeApi(answer);
  const ended = [];
  const session = new SessionManager({ api, store, timers, onSessionEnd: (reason) => ended.push(reason) });
  return { timers, store, api, session, ended };
}

const STATUS = {
  panel_mode: "protected",
  panel_warnings: ["password_short"],
  command_confirm_s: 12,
};

test("init finds every mode from GET /status", async () => {
  const cases = [
    [ok({ ...STATUS, panel_mode: "open" }), "open", false],
    [ok(STATUS), "protected", true],
    [fail(401, "unauthorized"), "protected", false],
    [fail(503, "password_invalid"), "misconfigured", false],
    [fail(0, "network"), "unreachable", false],
  ];
  for (const [answer, mode, loggedIn] of cases) {
    const t = setup(() => answer);
    assert.equal(await t.session.init(), mode);
    assert.equal(t.store.get().mode, mode);
    assert.equal(t.store.get().loggedIn, loggedIn);
  }
  const t = setup(() => ok(STATUS));
  await t.session.init();
  assert.deepEqual(t.store.get().warnings, ["password_short"]);
  assert.equal(t.store.get().commandConfirmS, 12);
});

test("login outcomes map the answers; busy is never retried", async () => {
  const cases = [
    [ok({ token: "x", expires_at: "2026-01-01T00:00:00Z" }), "ok"],
    [fail(401, "unauthorized"), "unauthorized"],
    [fail(429, "busy"), "busy"],
    [fail(0, "network"), "unreachable"],
    [fail(503, "password_invalid"), "misconfigured"],
    [fail(403, "forbidden_origin"), "forbidden"],
    [fail(500, "internal_error"), "error"],
  ];
  for (const [answer, outcome] of cases) {
    const t = setup(() => answer);
    assert.equal(await t.session.login("pw"), outcome);
    assert.equal(t.api.calls.length, 1);
    assert.deepEqual(t.api.calls[0].body, { password: "pw" });
  }
  const t = setup(() => ok({ expires_at: "2026-01-01T00:00:00Z" }));
  await t.session.login("pw");
  assert.equal(t.store.get().loggedIn, true);
  assert.equal(t.session.expiresAt, "2026-01-01T00:00:00Z");
});

test("the session is refreshed every 60 min", async () => {
  const t = setup(() => ok({ expires_at: "later" }));
  await t.session.login("pw");
  await t.timers.advance(REFRESH_MS - 1);
  assert.equal(t.api.calls.length, 1);
  await t.timers.advance(1);
  assert.equal(t.api.calls.at(-1).path, "/auth/refresh");
  await t.timers.advance(REFRESH_MS);
  assert.equal(t.api.calls.filter((call) => call.path === "/auth/refresh").length, 2);
});

test("a visible tab refreshes only after more than 60 min", async () => {
  const t = setup(() => ok({ expires_at: "later" }));
  await t.session.login("pw");
  t.timers.time += 30 * 60 * 1000;
  t.session.onVisibility("visible");
  assert.equal(t.api.calls.length, 1);
  t.timers.time += 31 * 60 * 1000;
  t.session.onVisibility("hidden");
  assert.equal(t.api.calls.length, 1);
  t.session.onVisibility("visible");
  assert.equal(t.api.calls.at(-1).path, "/auth/refresh");
});

test("401 on refresh expires the session once", async () => {
  const answers = [ok({ expires_at: "later" }), fail(401, "unauthorized")];
  const t = setup(() => answers.shift());
  await t.session.login("pw");
  assert.equal(await t.session.refresh(), false);
  assert.equal(t.store.get().loggedIn, false);
  assert.equal(t.store.get().expired, true);
  assert.deepEqual(t.ended, ["expired"]);
  t.session.expire();
  assert.deepEqual(t.ended, ["expired"], "a second 401 does nothing more");
});

test("logout calls the API, clears the timer and ends the session", async () => {
  const t = setup(() => ok({ expires_at: "later" }));
  await t.session.login("pw");
  await t.session.logout();
  assert.equal(t.api.calls.at(-1).path, "/auth/logout");
  assert.equal(t.store.get().loggedIn, false);
  assert.equal(t.store.get().expired, false);
  assert.deepEqual(t.ended, ["logout"]);
  await t.timers.advance(REFRESH_MS * 2);
  assert.equal(t.api.calls.filter((call) => call.path === "/auth/refresh").length, 0);
});

test("expire does nothing in the open mode", async () => {
  const t = setup(() => ok({ ...STATUS, panel_mode: "open" }));
  await t.session.init();
  t.session.expire();
  assert.deepEqual(t.ended, []);
  assert.equal(t.store.get().mode, "open");
});

test("another gateway version loads the page again once, when the user is not busy", () => {
  let busy = true;
  let reloads = 0;
  const page = new PageVersion({ busy: () => busy, reload: () => (reloads += 1) });
  page.seen(undefined); // no status yet, or signed out
  page.seen("1.0.0");
  page.seen("1.0.0");
  page.seen(null); // the session ended during the update
  busy = false;
  page.check();
  assert.equal(reloads, 0, "the same version never reloads");
  busy = true;
  page.seen("1.0.1");
  assert.equal(reloads, 0, "the user is in the middle of something");
  busy = false;
  page.seen("1.0.1");
  page.seen("1.0.1");
  assert.equal(reloads, 1);
});
