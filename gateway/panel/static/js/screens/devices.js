// S7 DevicesScreen (WF6, WF7, BR6.1-BR6.5): the device list with removal of
// panel devices, reserved channel ranges and the add wizard. "Ustawienia"
// opens a row below the device: its name, its picture (JPG, PNG, SVG or a
// DXF drawing that the gateway turns into SVG) and which extra functions get a
// SUPLA channel (the rest stay in the panel only).

import { openConfirmDialog } from "../components/dialog.js";
import { h, icon, render, timeText, uid } from "../components/dom.js";
import { createRoomSettings } from "../components/room-settings.js";
import {
  createDevicePicture,
  PHOTO_MAX_BYTES,
  PHOTO_MAX_SIDE,
  PICTURE_ACCEPT,
  pictureFormat,
} from "../components/picture.js";
import { dataTable } from "../components/table.js";
import { segment } from "../services/api.js";
import { openAddDeviceWizard } from "./add-device.js";

/** Pause lengths offered in the settings, in minutes. */
const PAUSE_MINUTES = [15, 30, 60, 120];

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../components/picture.js").PictureSlot} PictureSlot */
/** @typedef {import("../context.js").Screen} Screen */
/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {import("../types.js").SuplaChannelChoice} SuplaChannelChoice */
/** @typedef {import("../types.js").SuplaChannelRoom} SuplaChannelRoom */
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
  /** The device whose settings are open, "" for none. */
  let openId = "";
  /** @type {Map<string, DeviceSettings>} */
  const settingsPanels = new Map();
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

  /** @param {Device} device */
  function toggleSettings(device) {
    openId = openId === device.id ? "" : device.id;
    draw();
    const panel = settingsPanels.get(device.id);
    if (openId && panel) {
      panel.focus();
    } else {
      /** @type {HTMLElement | null} */ (listArea.querySelector(`[data-key="settings-${CSS.escape(device.id)}"]`))?.focus();
    }
  }

  /**
   * @param {Device} device
   * @returns {DeviceSettings}
   */
  function settingsFor(device) {
    let panel = settingsPanels.get(device.id);
    if (!panel) {
      panel = createDeviceSettings(ctx, device.id);
      settingsPanels.set(device.id, panel);
    }
    panel.update(device);
    return panel;
  }

  function draw() {
    for (const id of settingsPanels.keys()) {
      if (!devices.some((device) => device.id === id)) {
        settingsPanels.delete(id);
      }
    }
    if (!devices.some((device) => device.id === openId)) {
      openId = "";
    }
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
          { key: "settings", label: i18n.t("devices.col_settings") },
        ],
        detail: (index) => (devices[index]?.id === openId ? settingsFor(devices[index]).el : null),
        rows: devices.map((device) => ({
          name: device.name,
          id: device.id,
          address: device.address ?? "-",
          profile: device.profile_id ?? "-",
          settings: h(
            "button",
            {
              type: "button",
              class: "btn btn-small",
              "aria-expanded": device.id === openId ? "true" : "false",
              "data-key": `settings-${device.id}`,
              "data-testid": "device-settings-button",
              onclick: () => toggleSettings(device),
            },
            h("span", { text: i18n.t("devices.settings") }),
            h("span", { class: "sr-only", text: `: ${device.name}` }),
          ),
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
      const next = JSON.stringify(
        state.devices.map((d) => [
          d.id,
          d.name,
          d.address,
          d.profile_id,
          d.origin,
          d.image?.version ?? "",
          d.image_off?.version ?? "",
          d.file_name ?? "",
          (d.supla_channels ?? []).map((item) => `${item.function}:${item.enabled}:${item.has_channel}`).join(","),
          d.supla_channel_room?.free ?? "",
          d.paused_until ?? "",
        ]),
      );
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

/**
 * @typedef {{ el: HTMLElement, update: (device: Device) => void, focus: () => void }} DeviceSettings
 */

/**
 * A photo in a smaller JPEG when it is large: phones take photos of several megabytes.
 * @param {File} file
 * @param {"png" | "jpg"} format
 * @returns {Promise<{ blob: Blob, format: "png" | "jpg" }>}
 */
export async function shrinkPhoto(file, format) {
  if (file.size <= PHOTO_MAX_BYTES || typeof createImageBitmap !== "function") {
    return { blob: file, format };
  }
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, PHOTO_MAX_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  canvas.getContext("2d")?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  return blob instanceof Blob ? { blob, format: "jpg" } : { blob: file, format };
}

/**
 * The text for a refused picture: the reason from `field` when the panel knows it.
 * @param {import("../services/i18n.js").I18n} i18n
 * @param {import("../types.js").ApiResult} result
 * @returns {string}
 */
export function pictureError(i18n, result) {
  if (result.status === 413) {
    return i18n.t("devices.picture_error.too_large");
  }
  const key = `devices.picture_error.${result.field ?? ""}`;
  return result.code === "invalid_image" && i18n.has(key) ? i18n.t(key) : i18n.error(result.code);
}

/**
 * One picture of a device in its settings: the main one, or the optional one
 * for the unit turned off. A frame, the file to choose and "Remove".
 * @param {AppContext} ctx
 * @param {{ base: string, slot: PictureSlot, hintId: string, say: (text: string, error?: boolean) => void }} options
 * @returns {{ el: HTMLElement, update: (device: Device) => void }}
 */
function createPictureEditor(ctx, options) {
  const { i18n } = ctx;
  const { slot, say } = options;
  const off = slot === "image_off";
  const suffix = off ? "-off" : "";
  const fileId = uid("settings-file");
  const picture = createDevicePicture({
    className: "settings-picture",
    testid: `settings-picture${suffix}`,
    slot,
  });
  const noPicture = h("p", { class: "settings-no-picture" });
  const source = h("p", { class: "field-hint", hidden: true, text: i18n.t("devices.picture_from_dxf") });
  const fileInput = /** @type {HTMLInputElement} */ (
    h("input", {
      id: fileId,
      class: "file-input",
      type: "file",
      accept: PICTURE_ACCEPT,
      "aria-describedby": options.hintId,
      "data-testid": `settings-file${suffix}`,
      onchange: () => void send(),
    })
  );
  const remove = h(
    "button",
    {
      type: "button",
      class: "btn btn-small btn-danger",
      "data-testid": `settings-remove-picture${suffix}`,
      hidden: true,
      onclick: () => void drop(),
    },
    icon("trash"),
    h("span", { text: i18n.t(off ? "devices.remove_picture_off" : "devices.remove_picture") }),
  );
  const el = h(
    "div",
    { class: "settings-picture-item" },
    h("label", { for: fileId, class: "field-label", text: i18n.t(off ? "devices.picture_off" : "devices.picture_main") }),
    h("div", { class: "settings-picture-frame" }, picture.el, noPicture),
    source,
    fileInput,
    remove,
  );

  async function send() {
    const file = fileInput.files?.[0];
    if (!file) {
      return;
    }
    const format = pictureFormat(file.name);
    if (!format) {
      say(i18n.t("devices.picture_error.unsupported_format"), true);
      fileInput.value = "";
      return;
    }
    say(i18n.t(format === "dxf" ? "devices.picture_converting" : "devices.picture_sending"));
    let body = { blob: /** @type {Blob} */ (file), format };
    if (format === "png" || format === "jpg") {
      try {
        body = await shrinkPhoto(file, format);
      } catch {
        // A photo the browser cannot read goes as it is; the gateway says what is wrong.
      }
    }
    const power = off ? "&power=off" : "";
    const result = await ctx.api.upload(`${options.base}/image?format=${body.format}${power}`, body.blob);
    fileInput.value = "";
    if (!result.ok) {
      say(pictureError(i18n, result), true);
      return;
    }
    say(i18n.t("devices.picture_saved"));
    ctx.announce(i18n.t("devices.picture_saved"));
  }

  async function drop() {
    const result = await ctx.api.del(`${options.base}/image${off ? "?power=off" : ""}`);
    if (!result.ok) {
      say(i18n.error(result.code), true);
      return;
    }
    say(i18n.t("devices.picture_removed"));
    ctx.announce(i18n.t("devices.picture_removed"));
    fileInput.focus();
  }

  return {
    el,
    update(device) {
      picture.update(device);
      const image = device[slot] ?? null;
      const other = device[off ? "image" : "image_off"] ?? null;
      noPicture.hidden = image !== null;
      noPicture.textContent = i18n.t(other ? "devices.picture_same" : "devices.no_picture");
      remove.hidden = image === null;
      source.hidden = image?.source !== "dxf";
    },
  };
}

/**
 * The settings of one device: the name, the pictures, the SUPLA channels, quiet commands and the pause.
 * @param {AppContext} ctx
 * @param {string} deviceId
 * @returns {DeviceSettings}
 */
function createDeviceSettings(ctx, deviceId) {
  const { i18n } = ctx;
  const base = `/devices/${segment(deviceId)}`;
  /** @type {Device | null} */
  let device = null;
  let dirty = false;
  const headingId = uid("settings-title");
  const nameId = uid("settings-name");
  const nameHintId = `${nameId}-hint`;
  const fileHintId = uid("settings-file-hint");
  const heading = h("h3", { id: headingId, tabindex: "-1" });
  const nameInput = /** @type {HTMLInputElement} */ (
    h("input", {
      id: nameId,
      class: "input",
      type: "text",
      maxlength: "64",
      autocomplete: "off",
      "aria-describedby": nameHintId,
      "data-testid": "settings-name",
    })
  );
  const nameHint = h("p", { class: "field-hint", id: nameHintId });
  const restore = h("button", {
    type: "button",
    class: "btn btn-small",
    "data-testid": "settings-restore-name",
    hidden: true,
    onclick: () => void saveName(null),
  });
  const saveButton = h("button", {
    type: "submit",
    class: "btn btn-primary btn-small",
    "data-testid": "settings-save-name",
    text: i18n.t("devices.save_name"),
  });
  const status = h("p", { class: "settings-status", role: "status", "data-testid": "settings-status" });
  const pictures = [
    createPictureEditor(ctx, { base, slot: "image", hintId: fileHintId, say: (text, error) => say(text, error) }),
    createPictureEditor(ctx, { base, slot: "image_off", hintId: fileHintId, say: (text, error) => say(text, error) }),
  ];
  const nameForm = h(
    "form",
    { class: "settings-section settings-name", novalidate: true },
    h("label", { for: nameId, class: "settings-section-title", text: i18n.t("devices.col_name") }),
    h("div", { class: "settings-row" }, nameInput, saveButton, restore),
    nameHint,
  );
  nameForm.addEventListener("submit", (event) => {
    event.preventDefault();
    void saveName(nameInput.value);
  });
  nameInput.addEventListener("input", () => {
    dirty = true;
  });
  const channelsHintId = uid("settings-channels");
  /** @type {Map<string, HTMLInputElement>} */
  const channelBoxes = new Map();
  const channelList = h("div", { class: "settings-channel-list" });
  const channelRoom = h("p", { class: "settings-channel-room", "data-testid": "settings-channel-room", hidden: true });
  /** @type {Set<string>} functions being saved now */
  const savingChannels = new Set();
  const channels = h(
    "fieldset",
    {
      class: "settings-section settings-channels",
      "aria-describedby": channelsHintId,
      "data-testid": "settings-supla-channels",
      hidden: true,
    },
    h("legend", { class: "settings-section-title", text: i18n.t("devices.supla_channels") }),
    h("p", { class: "field-hint", id: channelsHintId, text: i18n.t("devices.supla_channels_hint") }),
    channelRoom,
    channelList,
  );
  // Quiet commands: every write also turns the profile's beep off (profile.quiet_command).
  const quietHintId = uid("settings-quiet");
  const quietBox = /** @type {HTMLInputElement} */ (h("input", { type: "checkbox", "data-testid": "settings-quiet-box" }));
  quietBox.addEventListener("change", () => void saveQuiet(quietBox.checked));
  const quiet = h(
    "fieldset",
    {
      class: "settings-section settings-quiet",
      "aria-describedby": quietHintId,
      "data-testid": "settings-quiet",
      hidden: true,
    },
    h("legend", { class: "settings-section-title", text: i18n.t("devices.quiet_title") }),
    h("p", { class: "field-hint", id: quietHintId, text: i18n.t("devices.quiet_hint") }),
    h(
      "div",
      { class: "settings-channel-list" },
      h(
        "label",
        { class: "checkbox settings-channel" },
        quietBox,
        h("span", { class: "settings-channel-name", text: i18n.t("devices.quiet_label") }),
      ),
    ),
  );
  // Pause: the gateway leaves the unit's one local connection to another client.
  const pauseHintId = uid("settings-pause");
  const pauseState = h("p", { class: "settings-pause-state", "data-testid": "settings-pause-state" });
  const resumeButton = h("button", {
    type: "button",
    class: "btn btn-primary",
    "data-testid": "settings-resume",
    text: i18n.t("devices.pause_resume"),
  });
  resumeButton.addEventListener("click", () => void savePause(null));
  const pauseButtons = h(
    "div",
    { class: "settings-pause-buttons", role: "group", "aria-label": i18n.t("devices.pause_for") },
    ...PAUSE_MINUTES.map((minutes) => {
      const button = h("button", {
        type: "button",
        class: "btn",
        "data-testid": `settings-pause-${minutes}`,
        text: i18n.t(minutes < 60 ? "devices.pause_minutes" : "devices.pause_hours", {
          count: String(minutes < 60 ? minutes : minutes / 60),
        }),
      });
      button.addEventListener("click", () => void savePause(minutes));
      return button;
    }),
  );
  const pause = h(
    "div",
    {
      class: "settings-section settings-pause",
      role: "group",
      "aria-describedby": pauseHintId,
      "data-testid": "settings-pause",
    },
    h("span", { class: "settings-section-title", text: i18n.t("devices.pause_title") }),
    h("p", { class: "field-hint", id: pauseHintId, text: i18n.t("devices.pause_hint") }),
    pauseState,
    h(
      "div",
      { class: "settings-pause-row" },
      h("span", { class: "field-label", text: i18n.t("devices.pause_for") }),
      pauseButtons,
      resumeButton,
    ),
  );
  const room = createRoomSettings(ctx, { base, say: (text, error) => say(text, error) });
  const el = h(
    "div",
    { class: "device-settings", role: "group", "aria-labelledby": headingId, "data-testid": "device-settings" },
    heading,
    nameForm,
    h(
      "div",
      { class: "settings-section settings-picture-box" },
      h("span", { class: "settings-section-title", text: i18n.t("devices.picture") }),
      h("div", { class: "settings-pictures" }, ...pictures.map((item) => item.el)),
      h("p", { class: "field-hint", id: fileHintId, text: i18n.t("devices.picture_hint") }),
    ),
    channels,
    quiet,
    room.el,
    pause,
    status,
  );

  /**
   * @param {string} text
   * @param {boolean} [error]
   */
  function say(text, error = false) {
    status.textContent = text;
    status.classList.toggle("form-error", error);
  }

  /** @param {string | null} name */
  async function saveName(name) {
    if (name !== null && name.trim() === "") {
      say(i18n.t("devices.name_empty"), true);
      nameInput.setAttribute("aria-invalid", "true");
      nameInput.focus();
      return;
    }
    nameInput.removeAttribute("aria-invalid");
    const result = await ctx.api.post(`${base}/name`, { name });
    if (!result.ok) {
      say(result.field === "name" ? i18n.t("devices.name_invalid") : i18n.error(result.code), true);
      return;
    }
    dirty = false;
    const saved = result.data?.name ?? name ?? "";
    nameInput.value = saved;
    say(i18n.t("devices.name_saved", { name: saved }));
    ctx.announce(i18n.t("devices.name_saved", { name: saved }));
  }

  /**
   * Pause for `minutes`, or connect again now (`null`).
   * @param {number | null} minutes
   */
  async function savePause(minutes) {
    const buttons = /** @type {HTMLButtonElement[]} */ ([
      ...Array.from(pauseButtons.querySelectorAll("button")),
      resumeButton,
    ]);
    for (const button of buttons) {
      button.disabled = true;
    }
    const result = await ctx.api.post(`${base}/pause`, { minutes });
    for (const button of buttons) {
      button.disabled = false;
    }
    if (!result.ok) {
      say(i18n.error(result.code), true);
      return;
    }
    const saved = /** @type {Device | undefined} */ (result.data);
    updatePause(saved?.paused_until ?? null);
    const until = timeText(saved?.paused_until, i18n.lang);
    const text = until ? i18n.t("devices.paused_now", { time: until }) : i18n.t("devices.resumed_now");
    say(text);
    ctx.announce(text);
  }

  /** @param {boolean} enabled */
  async function saveQuiet(enabled) {
    quietBox.disabled = true;
    const result = await ctx.api.post(`${base}/quiet-commands`, { enabled });
    quietBox.disabled = false;
    if (!result.ok) {
      quietBox.checked = !enabled;
      say(i18n.error(result.code), true);
      return;
    }
    const text = i18n.t(enabled ? "devices.quiet_on" : "devices.quiet_off");
    say(text);
    ctx.announce(text);
  }

  /** @param {boolean | null} enabled */
  function updateQuiet(enabled) {
    quiet.hidden = enabled === null;
    if (!quietBox.disabled) {
      quietBox.checked = enabled === true;
    }
  }

  /** @param {string | null} until */
  function updatePause(until) {
    const time = timeText(until, i18n.lang);
    pauseState.textContent = time ? i18n.t("devices.paused_until", { time }) : i18n.t("devices.not_paused");
    pauseState.classList.toggle("is-paused", time !== null);
    resumeButton.hidden = time === null;
  }

  /**
   * The SUPLA channel of one extra: `null` when the choice is the profile's own.
   * @param {SuplaChannelChoice} choice
   * @param {HTMLInputElement} box
   */
  async function saveChannel(choice, box) {
    const enabled = box.checked;
    const name = i18n.functionName(choice.function);
    box.disabled = true;
    savingChannels.add(choice.function);
    const result = await ctx.api.post(`${base}/supla-channels`, {
      function: choice.function,
      enabled: enabled === choice.default ? null : enabled,
    });
    savingChannels.delete(choice.function);
    box.disabled = false;
    if (!result.ok) {
      box.checked = !enabled;
      say(i18n.error(result.code), true);
      updateChannels(device?.supla_channels ?? [], device?.supla_channel_room ?? null);
      return;
    }
    const saved = /** @type {Device | undefined} */ (result.data);
    if (saved?.supla_channels) {
      // at once; the device list follows from the stream
      updateChannels(saved.supla_channels, saved.supla_channel_room ?? null);
    }
    const text = i18n.t(enabled ? "devices.supla_channel_on" : "devices.supla_channel_off", { function: name });
    say(text);
    ctx.announce(text);
  }

  /**
   * @param {SuplaChannelChoice[]} choices
   * @param {SuplaChannelRoom | null} room
   */
  function updateChannels(choices, room) {
    channels.hidden = choices.length === 0;
    channelRoom.hidden = room === null;
    channelRoom.classList.toggle("is-full", room !== null && room.free === 0);
    channelRoom.textContent = room
      ? i18n.t(room.free === 0 ? "devices.supla_channel_room_full" : "devices.supla_channel_room", {
          free: String(room.free),
          total: String(room.total),
        })
      : "";
    const names = choices.map((choice) => choice.function).join("\n");
    if (names !== [...channelBoxes.keys()].join("\n")) {
      channelBoxes.clear();
      render(channelList, () =>
        choices.map((choice) => {
          const box = /** @type {HTMLInputElement} */ (
            h("input", {
              type: "checkbox",
              "data-testid": `settings-supla-${choice.function}`,
              "data-key": `supla-${choice.function}`,
            })
          );
          box.addEventListener("change", () => {
            const current = (device?.supla_channels ?? []).find((item) => item.function === choice.function);
            void saveChannel(current ?? choice, box);
          });
          channelBoxes.set(choice.function, box);
          return h(
            "label",
            { class: "checkbox settings-channel" },
            box,
            h(
              "span",
              { class: "settings-channel-text" },
              h("span", { class: "settings-channel-name", text: i18n.functionName(choice.function) }),
              h("span", { class: "field-hint settings-channel-default" }),
            ),
          );
        }),
      );
    }
    for (const choice of choices) {
      const box = channelBoxes.get(choice.function);
      if (!box) {
        continue;
      }
      if (savingChannels.has(choice.function)) {
        continue;
      }
      // A new channel needs a free place; a function that had one keeps it for good.
      const blocked = room !== null && room.free === 0 && !choice.enabled && !choice.has_channel;
      box.checked = choice.enabled;
      box.disabled = blocked;
      box.parentElement?.classList.toggle("is-blocked", blocked);
      const note = /** @type {HTMLElement} */ (box.parentElement?.querySelector(".settings-channel-default"));
      note.textContent = blocked
        ? i18n.t("devices.supla_channel_no_room")
        : choice.enabled === choice.default
          ? ""
          : i18n.t(choice.default ? "devices.supla_channel_default_on" : "devices.supla_channel_default_off");
    }
  }

  return {
    el,
    update(next) {
      device = next;
      heading.textContent = i18n.t("devices.settings_for", { name: next.name });
      if (!dirty || document.activeElement !== nameInput) {
        nameInput.value = next.name;
        dirty = false;
      }
      const fileName = next.file_name ?? null;
      restore.textContent = i18n.t("devices.restore_name");
      if (fileName) {
        restore.removeAttribute("hidden");
        nameHint.textContent = i18n.t("devices.name_from_file", { name: fileName });
      } else {
        restore.setAttribute("hidden", "");
        nameHint.textContent = i18n.t(next.origin === "panel" ? "devices.name_hint" : "devices.name_hint_yaml");
      }
      for (const item of pictures) {
        item.update(next);
      }
      updateChannels(next.supla_channels ?? [], next.supla_channel_room ?? null);
      updateQuiet(next.quiet_commands ?? null);
      room.update(next);
      updatePause(next.paused_until ?? null);
    },
    focus() {
      if (device) {
        heading.focus();
      }
    },
  };
}
