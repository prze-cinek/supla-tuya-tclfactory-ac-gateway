// DevicePicture: the picture the user gave a device (JPG, PNG, SVG; a DXF
// drawing arrives already turned into SVG). An `img` only: an SVG in an `img`
// runs no scripts, and the gateway serves it with a sandboxing CSP as well.

import { h } from "./dom.js";
import { segment } from "../services/api.js";

/** @typedef {import("../types.js").Device} Device */

/** Formats the settings accept; the extension picks the `format` of the upload. */
export const PICTURE_TYPES = /** @type {const} */ ({
  png: "png",
  jpg: "jpg",
  jpeg: "jpg",
  svg: "svg",
  dxf: "dxf",
});
export const PICTURE_ACCEPT = ".jpg,.jpeg,.png,.svg,.dxf";
/** Photos larger than this are scaled down in the browser before the upload. */
export const PHOTO_MAX_BYTES = 1536 * 1024;
export const PHOTO_MAX_SIDE = 1600;

/** @typedef {"image" | "image_off"} PictureSlot the main picture or the one for the unit turned off */
/** @typedef {Pick<Device, "id" | "image" | "image_off"> & { state?: Record<string, unknown> }} Pictured */

/**
 * The address of one picture of the device, with its version so a new picture is fetched.
 * @param {Pictured} device
 * @param {PictureSlot} [slot]
 * @returns {string | null}
 */
export function pictureUrl(device, slot = "image") {
  const image = device[slot];
  if (!image || typeof image.version !== "string") {
    return null;
  }
  const power = slot === "image_off" ? "power=off&" : "";
  return `/api/v1/devices/${segment(device.id)}/image?${power}v=${encodeURIComponent(image.version)}`;
}

/**
 * The address of the picture that fits the power of the device; the only
 * picture of a device is used in both states.
 * @param {Pictured} device
 * @returns {string | null}
 */
export function currentPictureUrl(device) {
  const on = pictureUrl(device);
  const off = pictureUrl(device, "image_off");
  return device.state?.power === false ? (off ?? on) : (on ?? off);
}

/**
 * The upload format for a file name, or `null` when the extension is not accepted.
 * @param {string} name
 * @returns {"png" | "jpg" | "svg" | "dxf" | null}
 */
export function pictureFormat(name) {
  const dot = name.lastIndexOf(".");
  if (dot < 0) {
    return null;
  }
  const extension = /** @type {keyof typeof PICTURE_TYPES} */ (name.slice(dot + 1).toLowerCase());
  return Object.hasOwn(PICTURE_TYPES, extension) ? PICTURE_TYPES[extension] : null;
}

/**
 * A device picture that shows itself only when the device has one: the one
 * for the power of the device, or always the one of `slot`.
 * @param {{ className: string, testid: string, alt?: string, slot?: PictureSlot }} options
 * @returns {{ el: HTMLElement, update: (device: Pictured | null | undefined) => void }}
 */
export function createDevicePicture(options) {
  const img = h("img", {
    alt: options.alt ?? "",
    decoding: "async",
    loading: "lazy",
    "data-testid": options.testid,
  });
  const el = h("div", { class: `device-picture ${options.className}`, hidden: true }, img);
  let shown = "";
  img.addEventListener("error", () => el.setAttribute("hidden", ""));
  return {
    el,
    update(device) {
      const url = !device ? null : options.slot ? pictureUrl(device, options.slot) : currentPictureUrl(device);
      if (url === shown) {
        return;
      }
      shown = url ?? "";
      if (url) {
        img.setAttribute("src", url);
        el.removeAttribute("hidden");
      } else {
        img.removeAttribute("src");
        el.setAttribute("hidden", "");
      }
    },
  };
}
