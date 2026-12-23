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
 * for the power of the device, or always the one of `slot`. Another picture of
 * the same device fades in.
 * @param {{ className: string, testid: string, alt?: string, slot?: PictureSlot }} options
 * @returns {{ el: HTMLElement, update: (device: Pictured | null | undefined) => void }}
 */
export function createDevicePicture(options) {
  /** @param {object} [attrs] */
  const image = (attrs) =>
    /** @type {HTMLImageElement} */ (h("img", { alt: options.alt ?? "", decoding: "async", ...attrs }));
  let img = image({ loading: "lazy", "data-testid": options.testid });
  const stack = h("div", { class: "device-picture-stack" }, img);
  const el = h("div", { class: `device-picture ${options.className}`, hidden: true }, stack);
  let shown = "";
  let shownDevice = "";
  /** @type {HTMLImageElement | null} the next picture while it loads; the old one stays until then */
  let loading = null;
  const hide = () => el.setAttribute("hidden", "");
  img.addEventListener("error", hide);

  /**
   * Fade from the picture on screen to the loaded one.
   * @param {HTMLImageElement} next
   */
  function fadeTo(next) {
    const old = img;
    img = next;
    old.removeAttribute("data-testid");
    next.setAttribute("data-testid", options.testid);
    old.className = "is-leaving";
    next.className = "is-entering";
    stack.append(next);
    // Without an animation (reduced motion, a hidden page part) there is nothing to wait for.
    void Promise.allSettled(old.getAnimations().map((animation) => animation.finished)).then(() => old.remove());
  }

  return {
    el,
    update(device) {
      const url =
        (!device ? null : options.slot ? pictureUrl(device, options.slot) : currentPictureUrl(device)) ?? "";
      if (url === shown) {
        return;
      }
      const sameDevice = device?.id === shownDevice;
      const visible = shown !== "" && !el.hasAttribute("hidden");
      shown = url;
      shownDevice = device?.id ?? "";
      loading = null;
      if (!url) {
        img.removeAttribute("src");
        hide();
      } else if (img.getAttribute("src") === url) {
        el.removeAttribute("hidden"); // back to the picture on screen before the other one loaded
      } else if (visible && sameDevice) {
        const next = image();
        loading = next;
        next.addEventListener("load", () => {
          if (loading === next) {
            loading = null;
            fadeTo(next);
          }
        });
        next.addEventListener("error", () => {
          if (loading === next || img === next) {
            hide();
          }
        });
        next.src = url;
      } else {
        img.setAttribute("src", url);
        el.removeAttribute("hidden");
      }
    },
  };
}
