// DOM helpers: every value goes in through textContent and setAttribute only
// (security-design.md S12); there is no HTML parsing anywhere in the panel.

export const SVG_NS = "http://www.w3.org/2000/svg";
export const SPRITE = "/icons/sprite.svg";

/**
 * @typedef {string | number | boolean | null | undefined | ((event: any) => void)} AttrValue
 * @typedef {Node | string | null | undefined | false} Child
 */

/**
 * Create an element. `text` sets textContent, `on<event>` adds a listener,
 * `true` adds an empty attribute, `false`, `null` and `undefined` add nothing.
 * @template {keyof HTMLElementTagNameMap} K
 * @param {K} tag
 * @param {Record<string, AttrValue>} [attrs]
 * @param {...(Child | Child[])} children
 * @returns {HTMLElementTagNameMap[K]}
 */
export function h(tag, attrs, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs ?? {})) {
    if (value === false || value === null || value === undefined) {
      continue;
    }
    if (typeof value === "function") {
      element.addEventListener(name.slice(2).toLowerCase(), value);
    } else if (name === "text") {
      element.textContent = String(value);
    } else {
      element.setAttribute(name, value === true ? "" : String(value));
    }
  }
  append(element, children);
  return element;
}

/**
 * @param {Element} parent
 * @param {(Child | Child[])[]} children
 */
export function append(parent, children) {
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) {
      continue;
    }
    parent.append(typeof child === "string" ? document.createTextNode(child) : child);
  }
}

/**
 * An icon from the sprite; decorative (`aria-hidden`) unless it has a label.
 * @param {string} name
 * @param {string} [label]
 * @returns {SVGSVGElement}
 */
export function icon(name, label) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", `icon icon-${name}`);
  svg.setAttribute("width", "24");
  svg.setAttribute("height", "24");
  svg.setAttribute("focusable", "false");
  if (label) {
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", label);
  } else {
    svg.setAttribute("aria-hidden", "true");
  }
  const use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", `${SPRITE}#i-${name}`);
  svg.append(use);
  return svg;
}

/**
 * Set or remove a boolean attribute.
 * @param {Element} element
 * @param {string} name
 * @param {boolean} on
 */
export function toggleAttr(element, name, on) {
  if (on) {
    element.setAttribute(name, "");
  } else {
    element.removeAttribute(name);
  }
}

/**
 * Replace the children of `container` with `build()`, keeping the focus on the
 * element with the same `data-key` (lists and tables that re-render).
 * @param {Element} container
 * @param {() => (Child | Child[])[]} build
 */
export function render(container, build) {
  const active = document.activeElement;
  const key =
    active instanceof HTMLElement && container.contains(active) ? active.dataset.key : undefined;
  container.replaceChildren();
  append(container, build());
  if (key) {
    const again = container.querySelector(`[data-key="${CSS.escape(key)}"]`);
    if (again instanceof HTMLElement) {
      again.focus();
    }
  }
}

/** @type {Map<string, number>} */
const counters = new Map();

/**
 * A unique element id for label and description links.
 * @param {string} prefix
 * @returns {string}
 */
export function uid(prefix) {
  const next = (counters.get(prefix) ?? 0) + 1;
  counters.set(prefix, next);
  return `${prefix}-${next}`;
}

/**
 * The local time of an ISO timestamp (`12:04:05`), or `null`.
 * @param {string | null | undefined} iso
 * @param {string} lang
 * @param {boolean} [seconds]
 * @returns {string | null}
 */
export function timeText(iso, lang, seconds = false) {
  if (!iso) {
    return null;
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return date.toLocaleTimeString(lang, {
    hour: "2-digit",
    minute: "2-digit",
    second: seconds ? "2-digit" : undefined,
  });
}

/**
 * The local day and time of an ISO timestamp (`22 gru, 12:04`), or `null`.
 * @param {string | null | undefined} iso
 * @param {string} lang
 * @returns {string | null}
 */
export function dayTimeText(iso, lang) {
  const date = new Date(iso ?? "");
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return date.toLocaleString(lang, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
