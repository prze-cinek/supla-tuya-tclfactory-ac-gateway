// TV mode (#/tv): the route, the keys of the remote and the spatial
// navigation of the focus over the grid of controls. Pure functions only.

import assert from "node:assert/strict";
import { test } from "node:test";

import { resolveRoute } from "../../gateway/panel/static/js/app.js";
import { nearestBox, pickTarget, remoteAction } from "../../gateway/panel/static/js/screens/tv.js";

/** A box at column x and row y of a grid of 100 x 50 cells with 20 px gaps. */
function cell(x, y, width = 1) {
  const left = x * 120;
  const top = y * 70;
  return { left, top, right: left + width * 120 - 20, bottom: top + 50 };
}

test("TV mode has its own route and asks for a login like the control screen", () => {
  assert.equal(resolveRoute("#/tv", { mode: "open", loggedIn: false }).name, "tv");
  assert.equal(resolveRoute("#/tv", { mode: "open", loggedIn: false }).locked, false);
  assert.equal(resolveRoute("#/tv", { mode: "protected", loggedIn: true }).name, "tv");
  const anon = resolveRoute("#/tv", { mode: "protected", loggedIn: false });
  assert.deepEqual([anon.name, anon.redirect], ["login", "#/login"]);
  assert.equal(resolveRoute("#/tv/x", { mode: "open", loggedIn: false }).redirect, "#/");
});

test("the keys of a remote: D-pad, plus and minus, Back; OK is left to the button", () => {
  assert.equal(remoteAction({ key: "ArrowUp" }), "up");
  assert.equal(remoteAction({ key: "ArrowDown" }), "down");
  assert.equal(remoteAction({ key: "ArrowLeft" }), "left");
  assert.equal(remoteAction({ key: "ArrowRight" }), "right");
  for (const key of ["+", "=", "Add", "ChannelUp", "PageUp"]) {
    assert.equal(remoteAction({ key }), "plus", key);
  }
  for (const key of ["-", "_", "Subtract", "ChannelDown", "PageDown"]) {
    assert.equal(remoteAction({ key }), "minus", key);
  }
  for (const key of ["Escape", "Backspace", "GoBack", "BrowserBack"]) {
    assert.equal(remoteAction({ key }), "back", key);
  }
  assert.equal(remoteAction({ key: "Enter" }), null);
  assert.equal(remoteAction({ key: " " }), null);
  assert.equal(remoteAction({ key: "a" }), null);
  assert.equal(remoteAction({ key: "ArrowLeft", altKey: true }), null);
  assert.equal(remoteAction({ key: "-", ctrlKey: true }), null);
});

test("the focus moves to the neighbour in line before one off to the side", () => {
  // Row 0: power, -, +; row 1: three mode buttons; a wide card below.
  const boxes = [cell(0, 0), cell(1, 0), cell(2, 0), cell(0, 1), cell(1, 1), cell(2, 1), cell(0, 2, 3)];
  const from = (index) => ({ box: boxes[index], others: boxes.filter((_, i) => i !== index) });
  const move = (index, direction) => {
    const { box, others } = from(index);
    const found = pickTarget(box, others, direction);
    return found < 0 ? -1 : boxes.indexOf(others[found]);
  };
  assert.equal(move(0, "right"), 1);
  assert.equal(move(1, "right"), 2);
  assert.equal(move(2, "right"), -1);
  assert.equal(move(2, "left"), 1);
  assert.equal(move(0, "left"), -1);
  assert.equal(move(1, "down"), 4);
  assert.equal(move(5, "up"), 2);
  assert.equal(move(0, "up"), -1);
  assert.equal(move(4, "down"), 6);
  assert.equal(move(6, "up"), 4, "from a wide box up goes to the one above its centre");
});

test("a box further along but in line wins over a nearer one beside it", () => {
  const from = { left: 0, top: 0, right: 100, bottom: 100 };
  const inLine = { left: 400, top: 20, right: 500, bottom: 80 };
  const beside = { left: 120, top: 300, right: 220, bottom: 400 };
  assert.equal(pickTarget(from, [beside, inLine], "right"), 1);
  assert.equal(pickTarget(from, [beside], "right"), 0, "with nothing in line the one beside is taken");
  assert.equal(pickTarget(from, [], "down"), -1);
});

test("a lost focus goes back to the nearest control", () => {
  const boxes = [cell(0, 0), cell(1, 0), cell(2, 0)];
  assert.equal(nearestBox(cell(2, 0), boxes), 2);
  assert.equal(nearestBox({ left: 130, top: 10, right: 140, bottom: 20 }, boxes), 1);
  assert.equal(nearestBox(cell(0, 0), []), -1);
});
