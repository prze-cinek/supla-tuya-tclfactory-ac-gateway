// Smoke test of the panel JS test runner (plan Step 2): node --test, ES
// modules from gateway/panel/static/js and mock.timers all work in NODE_IMAGE.
import assert from "node:assert/strict";
import { mock, test } from "node:test";

import { markLoaded } from "../../gateway/panel/static/js/app.js";

test("markLoaded marks the document root", () => {
  const doc = { documentElement: { dataset: /** @type {Record<string, string>} */ ({}) } };
  markLoaded(doc);
  assert.equal(doc.documentElement.dataset.panel, "loaded");
});

test("markLoaded fails loudly without a document root", () => {
  assert.throws(() => markLoaded(/** @type {any} */ ({})), TypeError);
});

test("mock timers drive a delayed callback without real waiting", () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  try {
    let fired = 0;
    setTimeout(() => {
      fired += 1;
    }, 600);
    mock.timers.tick(599);
    assert.equal(fired, 0);
    mock.timers.tick(1);
    assert.equal(fired, 1);
  } finally {
    mock.timers.reset();
  }
});
