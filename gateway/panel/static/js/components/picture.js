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

/**
 * The address of the device's picture, with its version so a new picture is fetched.
 * @param {Pick<Device, "id" | "image">} device
 * @returns {string | null}
 */
export function pictureUrl(device) {
  const image = device.image;
  if (!image || typeof image.version !== "string") {
    return null;
  }
  return `/api/v1/devices/${segment(device.id)}/image?v=${encodeURIComponent(image.version)}`;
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
 * A device picture that shows itself only when the device has one.
 * @param {{ className: string, testid: string, alt?: string }} options
 * @returns {{ el: HTMLElement, update: (device: Pick<Device, "id" | "image"> | null | undefined) => void }}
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
      const url = device ? pictureUrl(device) : null;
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
