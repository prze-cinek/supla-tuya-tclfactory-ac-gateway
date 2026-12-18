// ApiClient: fetch to /api/v1 (BR2.3, BR8.1). POST and DELETE carry
// `X-Requested-With: gateway-panel`; the browser adds `Origin`. Every answer
// becomes an ApiResult; a network failure is status 0 with code "network".
// A 401 (except on login) goes to the session manager.

/** @typedef {import("../types.js").ApiResult} ApiResult */
/**
 * @typedef {(url: string, init: RequestInit) => Promise<Response>} FetchLike
 */

export const API_BASE = "/api/v1";
export const CSRF_HEADER = "X-Requested-With";
export const CSRF_VALUE = "gateway-panel";

/**
 * @param {Response} response
 * @returns {Promise<any>}
 */
async function readJson(response) {
  if (response.status === 204) {
    return null;
  }
  try {
    return await response.json();
  } catch {
    return null;
  }
}

export class ApiClient {
  /**
   * @param {{ fetch: FetchLike, onUnauthorized?: (path: string) => void, base?: string }} options
   */
  constructor(options) {
    this.fetchImpl = options.fetch;
    this.onUnauthorized = options.onUnauthorized ?? (() => {});
    this.base = options.base ?? API_BASE;
  }

  /**
   * @param {string} method
   * @param {string} path
   * @param {unknown} [body]
   * @param {Record<string, string>} [headers]
   * @returns {Promise<ApiResult>}
   */
  async request(method, path, body, headers) {
    /** @type {Record<string, string>} */
    const sent = { Accept: "application/json", ...(headers ?? {}) };
    if (method !== "GET") {
      sent[CSRF_HEADER] = CSRF_VALUE;
    }
    /** @type {RequestInit} */
    const init = { method, credentials: "same-origin", headers: sent };
    if (body instanceof Blob) {
      sent["Content-Type"] = "application/octet-stream";
      init.body = body;
    } else if (body !== undefined) {
      sent["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await this.fetchImpl(this.base + path, init);
    } catch {
      return { ok: false, status: 0, data: null, code: "network", field: null, retryAfter: null };
    }
    const data = await readJson(response);
    if (response.ok) {
      return { ok: true, status: response.status, data, code: null, field: null, retryAfter: null };
    }
    if (response.status === 401 && path !== "/auth/login") {
      this.onUnauthorized(path);
    }
    const retry = Number(response.headers.get("Retry-After"));
    return {
      ok: false,
      status: response.status,
      data: null,
      code: typeof data?.code === "string" ? data.code : "generic",
      field: typeof data?.field === "string" ? data.field : null,
      retryAfter: Number.isFinite(retry) && retry > 0 ? retry : null,
    };
  }

  /** @param {string} path */
  get(path) {
    return this.request("GET", path);
  }

  /**
   * @param {string} path
   * @param {unknown} [body]
   * @param {Record<string, string>} [headers]
   */
  post(path, body, headers) {
    return this.request("POST", path, body, headers);
  }

  /**
   * A file as the raw body (`application/octet-stream`), e.g. a device picture.
   * @param {string} path
   * @param {Blob} file
   */
  upload(path, file) {
    return this.request("POST", path, file);
  }

  /**
   * @param {string} path
   * @param {Record<string, string>} [headers]
   */
  del(path, headers) {
    return this.request("DELETE", path, undefined, headers);
  }
}

/**
 * A path segment for a device id or capture id.
 * @param {string} value
 * @returns {string}
 */
export function segment(value) {
  return encodeURIComponent(value);
}
