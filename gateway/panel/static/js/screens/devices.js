// S7 DevicesScreen (WF6, WF7, BR6.1-BR6.5): the device list with removal of
// panel devices, reserved channel ranges and the add wizard.

import { openConfirmDialog } from "../components/dialog.js";
import { h, icon, render } from "../components/dom.js";
import { dataTable } from "../components/table.js";
import { segment } from "../services/api.js";
import { openAddDeviceWizard } from "./add-device.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {{ device_id: string, channel_range?: { first: number, size: number }, active?: boolean }} ReservationItem */
/** @typedef {{ profile_id: string, diagnostic_only?: boolean }} ProfileItem */

/**
 * @param {AppContext} ctx
 * @returns {Screen}
 */
export function createDevicesScreen(ctx) {
  const { i18n } = ctx;
  /** @type {ReservationItem[]} */
  let reservations = [];
  /** @type {ProfileItem[]} */
  let profiles = [];
  /** @type {Device[]} */
  let devices = [];
  let signature = "";
  const addButton = h(
    "button",
    { type: "button", class: "btn btn-primary", "data-testid": "add-device-button" },
    icon("plus"),
    h("span", { text: i18n.t("devices.add") }),
  );
  const listArea = h("div", { class: "devices-list" });
  const reservedArea = h("div", { class: "reservations" });
  const el = h(
    "section",
    { class: "screen devices-screen" },
    h(
      "div",
      { class: "screen-head" },
      h("h1", { text: i18n.t("devices.title") }),
      h(
        "div",
        { class: "toolbar" },
        h(
          "a",
          { class: "btn", href: "#/new-device", "data-testid": "new-device-link" },
          icon("stethoscope"),
          h("span", { text: i18n.t("devices.new_model") }),
        ),
        addButton,
      ),
    ),
    listArea,
    h("h2", { text: i18n.t("devices.reserved_title") }),
    reservedArea,
  );

  async function load() {
    const [reserved, profileList] = await Promise.all([
      ctx.api.get("/channel-reservations"),
      ctx.api.get("/profiles"),
    ]);
    reservations = reserved.ok && Array.isArray(reserved.data) ? reserved.data : [];
    profiles = profileList.ok && Array.isArray(profileList.data) ? profileList.data : [];
    draw();
  }

  addButton.addEventListener("click", () => {
    openAddDeviceWizard(ctx, {
      profiles: profiles.filter((item) => !item.diagnostic_only).map((item) => item.profile_id),
      activeIds: devices.map((device) => device.id),
      reservedIds: reservations.filter((item) => !item.active).map((item) => item.device_id),
    });
  });

  /** @param {Device} device */
  function confirmRemove(device) {
    openConfirmDialog(i18n, {
      title: i18n.t("devices.remove_title", { name: device.name }),
      body: [i18n.t("devices.remove_body")],
      confirmLabel: i18n.t("devices.remove"),
      testid: "remove-dialog",
      onConfirm: async () => {
        const result = await ctx.api.del(`/devices/${segment(device.id)}`);
        if (result.ok) {
          ctx.announce(i18n.t("devices.removed", { name: device.name }));
          void load();
          return null;
        }
        return i18n.error(result.code);
      },
    });
  }

  /** @param {ReservationItem} item */
  function confirmRelease(item) {
    openConfirmDialog(i18n, {
      title: i18n.t("devices.release_title", { id: item.device_id }),
      body: [i18n.t("devices.release_body")],
      confirmLabel: i18n.t("devices.release"),
      testid: "release-dialog",
      requireTypedId: item.device_id,
      onConfirm: async (typed) => {
        const result = await ctx.api.del(`/channel-reservations/${segment(item.device_id)}`, {
          "X-Confirm-Id": typed,
        });
        if (result.ok) {
          ctx.announce(i18n.t("devices.released", { id: item.device_id }));
          void load();
          return null;
        }
        return i18n.error(result.code);
      },
    });
  }

  function draw() {
    render(listArea, () => [
      dataTable({
        caption: i18n.t("devices.caption"),
        testid: "device-table",
        emptyText: i18n.t("tiles.empty"),
        columns: [
          { key: "name", label: i18n.t("devices.col_name") },
          { key: "id", label: i18n.t("devices.col_id") },
          { key: "address", label: i18n.t("devices.col_address") },
          { key: "profile", label: i18n.t("devices.col_profile") },
          { key: "action", label: i18n.t("devices.col_origin") },
        ],
        rows: devices.map((device) => ({
          name: device.name,
          id: device.id,
          address: device.address ?? "-",
          profile: device.profile_id ?? "-",
          action:
            device.origin === "panel"
              ? h(
                  "button",
                  {
                    type: "button",
                    class: "btn btn-small btn-danger",
                    "data-key": `remove-${device.id}`,
                    "data-testid": "remove-device-button",
                    onclick: () => confirmRemove(device),
                  },
                  icon("trash"),
                  h("span", { text: i18n.t("devices.remove") }),
                  h("span", { class: "sr-only", text: `: ${device.name}` }),
                )
              : i18n.t("devices.from_yaml"),
        })),
      }),
    ]);
    const free = reservations.filter((item) => !item.active);
    render(reservedArea, () => [
      free.length === 0
        ? h("p", { class: "empty-text", text: i18n.t("devices.no_reserved") })
        : h(
            "ul",
            { class: "reservation-list", "data-testid": "reservation-list" },
            free.map((item) =>
              h(
                "li",
                {},
                h("span", {
                  text: i18n.t("devices.reserved_item", {
                    id: item.device_id,
                    first: item.channel_range?.first ?? "-",
                    size: item.channel_range?.size ?? "-",
                  }),
                }),
                " ",
                h(
                  "button",
                  {
                    type: "button",
                    class: "btn btn-small",
                    "data-key": `release-${item.device_id}`,
                    "data-testid": "release-range-button",
                    onclick: () => confirmRelease(item),
                  },
                  h("span", { text: i18n.t("devices.release_open") }),
                  h("span", { class: "sr-only", text: `: ${item.device_id}` }),
                ),
              ),
            ),
          ),
    ]);
  }

  void load();

  return {
    el,
    title: i18n.t("devices.title"),
    /** @param {AppState} state */
    update(state) {
      const next = JSON.stringify(state.devices.map((d) => [d.id, d.name, d.address, d.profile_id, d.origin]));
      if (next === signature) {
        return;
      }
      const reload = signature !== "";
      signature = next;
      devices = state.devices;
      draw();
      if (reload) {
        void load();
      }
    },
    focusTarget: () => addButton,
  };
}
