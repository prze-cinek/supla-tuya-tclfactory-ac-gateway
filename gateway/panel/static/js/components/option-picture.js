// The drawings on the choice tiles of S3: a fan speed or a fresh air step as
// a propeller in a ring that fills, the swing and a fixed louver position as the stream of air in the
// room. Up-down is the room seen from the side (wall on the left, floor
// below), left-right the room seen from above (wall and unit at the top), so
// left and right are those of a person who faces the unit. Pale is the whole
// range, strong the choice. Decorative: the tile keeps its text.

import { SVG_NS } from "./dom.js";

/** @typedef {[string, string]} Shape a class and a path */

/** Angles in degrees, 0 to the right and 90 down; `half` is half the width of a stream. */
const VIEWS = Object.freeze({
  vertical: {
    angles: { top: 7, upper: 26, middle: 45, lower: 64, bottom: 83 },
    room: "M4 2V46H61",
    unit: "M4 5H20a3 3 0 0 1 3 3v3a6 6 0 0 1 -6 6H4z",
    x: 17,
    y: 18,
    rx: 41,
    ry: 26,
    half: 9,
  },
  horizontal: {
    angles: { left: 152, left_centre: 121, centre: 90, right_centre: 59, right: 28 },
    room: "M10 4H54",
    unit: "M17 4H47v5a3 3 0 0 1 -3 3H20a3 3 0 0 1 -3 -3z",
    x: 32,
    y: 14,
    rx: 31,
    ry: 31,
    half: 13,
  },
});

/** The arrow across the stream of a swing, with a head at both ends. */
const SWING_ARROWS = Object.freeze({
  vertical: "M46 23Q42 34 27 38M40.5 25.5L46 23L48.5 28.5M32.5 41L27 38L30 32.5",
  horizontal: "M15 28Q32 43 49 28M16 34L15 28L21 27.5M43 27.5L49 28L48 34",
});

/**
 * A part of an ellipse around the outlet of the unit.
 * @param {{ x: number, y: number, rx: number, ry: number }} view
 * @param {number} from
 * @param {number} to
 * @returns {string}
 */
function sector({ x, y, rx, ry }, from, to) {
  const point = (/** @type {number} */ angle) => {
    const rad = (angle * Math.PI) / 180;
    return `${(x + rx * Math.cos(rad)).toFixed(1)} ${(y + ry * Math.sin(rad)).toFixed(1)}`;
  };
  return `M${x} ${y}L${point(from)}A${rx} ${ry} 0 0 1 ${point(to)}Z`;
}

/**
 * The room with a fixed stream (`value` is a position), a swing over the
 * whole range (`swing`) or no stream.
 * @param {"vertical" | "horizontal"} axis
 * @param {string} value
 * @param {boolean} [swing]
 * @returns {Shape[]}
 */
function room(axis, value, swing = false) {
  const view = VIEWS[axis];
  const all = Object.values(view.angles);
  const angle = /** @type {Record<string, number>} */ (view.angles)[value];
  const range = sector(view, Math.min(...all) - view.half, Math.max(...all) + view.half);
  /** @type {Shape[]} */
  const shapes = [[swing ? "pic-strong" : "pic-pale", range]];
  if (swing) {
    shapes.push(["pic-arrow", SWING_ARROWS[axis]]);
  } else if (angle !== undefined) {
    shapes.push(["pic-strong", sector(view, angle - view.half, angle + view.half)]);
  }
  shapes.push(["pic-line", view.room], ["pic-unit", view.unit]);
  return shapes;
}

/** Three blades around the hub at 32, 26. */
const BLADES =
  "M32.0 24.0C27.1 19.7 26.6 12.6 33.7 13.6C36.5 16.0 34.2 20.4 32.0 24.0ZM33.7 27.0C39.9 24.9 46.4 28.0 41.9 33.7C38.5 34.9 35.7 30.7 33.7 27.0ZM30.3 27.0C29.0 33.4 23.1 37.4 20.4 30.7C21.1 27.1 26.1 26.8 30.3 27.0Z";

/** The dial of a speed: an open ring around the propeller, filled clockwise. */
const DIAL = Object.freeze({ x: 32, y: 26, radius: 20, start: 135, sweep: 270 });

/**
 * A part of the ring from its start.
 * @param {number} share  0..1
 * @returns {string}
 */
function arc(share) {
  const { x, y, radius, start, sweep } = DIAL;
  const point = (/** @type {number} */ angle) => {
    const rad = (angle * Math.PI) / 180;
    return `${(x + radius * Math.cos(rad)).toFixed(1)} ${(y + radius * Math.sin(rad)).toFixed(1)}`;
  };
  const end = sweep * share;
  // Two halves: one arc of exactly half a circle has no fixed centre.
  return `M${point(start)}A${radius} ${radius} 0 0 1 ${point(start + end / 2)}A${radius} ${radius} 0 0 1 ${point(start + end)}`;
}

/**
 * A propeller in a ring that fills with the speed: the first speed of the
 * profile has a short arc, the last one the whole ring. "auto" has a letter A
 * in the ring, "off" a pale propeller.
 * @param {string} value
 * @param {string[]} values
 * @returns {Shape[]}
 */
function dial(value, values) {
  /** @type {Shape} */
  const ring = ["pic-ring", arc(1)];
  if (value === "auto") {
    return [ring, ["pic-arc", "M26 34L32 18L38 34M28.2 28.5H35.8"]];
  }
  const steps = values.filter((item) => item !== "auto" && item !== "off");
  const level = steps.indexOf(value) + 1;
  if (level === 0) {
    return [ring, ["pic-blades is-pale", BLADES]];
  }
  return [ring, ["pic-arc", arc(level / steps.length)], ["pic-blades", BLADES]];
}

/**
 * The shapes of the drawing of one value of a choice; none when it has no
 * drawing.
 * @param {string} group  the dictionary group of the values (`valueGroup`)
 * @param {string} field
 * @param {string} value
 * @param {string[]} values
 * @returns {Shape[]}
 */
export function optionShapes(group, field, value, values) {
  if (group === "fan") {
    return dial(value, values);
  }
  if (group === "louver") {
    return room(field.endsWith("horizontal") ? "horizontal" : "vertical", value);
  }
  if (group === "swing" && value !== "both") {
    return room(value === "horizontal" ? "horizontal" : "vertical", "", value !== "off");
  }
  return [];
}

/**
 * The drawing of one value of a choice (`optionShapes`), or null.
 * @param {string} group
 * @param {string} field
 * @param {string} value
 * @param {string[]} values
 * @returns {SVGSVGElement | null}
 */
export function optionPicture(group, field, value, values) {
  const shapes = optionShapes(group, field, value, values);
  if (shapes.length === 0) {
    return null;
  }
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "option-picture");
  svg.setAttribute("viewBox", "0 0 64 48");
  svg.setAttribute("focusable", "false");
  svg.setAttribute("aria-hidden", "true");
  for (const [name, d] of shapes) {
    const el = document.createElementNS(SVG_NS, "path");
    el.setAttribute("class", name);
    el.setAttribute("d", d);
    svg.append(el);
  }
  return svg;
}
