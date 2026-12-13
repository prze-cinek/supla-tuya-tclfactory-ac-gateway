// S2 TilesScreen: one tile per device from GET /devices and /events (BR8.6).

import { createDeviceTile } from "../components/tile.js";
import { h, toggleAttr } from "../components/dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */

/**
 * @param {AppContext} ctx
 * @returns {Screen}
 */
export function createTilesScreen(ctx) {
  const { i18n } = ctx;
  const grid = h("div", { class: "tile-grid", "data-testid": "device-grid" });
  const loading = h("p", { class: "loading", text: i18n.t("tiles.loading") });
  const addLink = h("a", {
    href: "#/devices",
    class: "btn btn-primary",
    "data-testid": "empty-add-device",
    text: i18n.t("devices.add"),
  });
  const yamlLink = h("a", { href: "#/help/yaml", class: "btn", text: i18n.t("tiles.yaml_help") });
  const empty = h(
    "div",
    { class: "empty-state", hidden: true, "data-testid": "tiles-empty" },
    h("p", { text: i18n.t("tiles.empty") }),
    addLink,
    yamlLink,
  );
  const heading = h("h1", { tabindex: "-1", text: i18n.t("tiles.title") });
  const el = h("section", { class: "screen tiles-screen" }, heading, loading, empty, grid);
  /** @type {Map<string, ReturnType<typeof createDeviceTile>>} */
  const tiles = new Map();

  /** @param {AppState} state */
  function update(state) {
    toggleAttr(loading, "hidden", state.devicesLoaded);
    const isEmpty = state.devicesLoaded && state.devices.length === 0;
    toggleAttr(empty, "hidden", !isEmpty);
    toggleAttr(addLink, "hidden", !(state.mode === "protected" && state.loggedIn));
    toggleAttr(yamlLink, "hidden", state.mode === "protected");
    const seen = new Set();
    state.devices.forEach((device, index) => {
      seen.add(device.id);
      let tile = tiles.get(device.id);
      if (!tile) {
        tile = createDeviceTile(ctx, device);
        tiles.set(device.id, tile);
      }
      if (grid.children[index] !== tile.el) {
        grid.insertBefore(tile.el, grid.children[index] ?? null);
      }
      tile.update(state, device);
    });
    for (const [id, tile] of tiles) {
      if (!seen.has(id)) {
        tile.el.remove();
        tiles.delete(id);
      }
    }
  }

  return {
    el,
    title: i18n.t("tiles.title"),
    update,
    focusTarget() {
      const last = ctx.memory.get("lastTile");
      ctx.memory.delete("lastTile");
      const tile = (last && tiles.get(last)) || tiles.values().next().value;
      return tile ? tile.el : heading;
    },
  };
}
