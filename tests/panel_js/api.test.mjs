// ApiClient (BR2.3, BR8.1): CSRF header on changes, JSON and file bodies,
// error codes and fields, Retry-After, 401 to the session manager and a
// network failure as status 0.

import assert from "node:assert/strict";
import { test } from "node:test";

import { ApiClient, CSRF_HEADER, CSRF_VALUE, segment } from "../../gateway/panel/static/js/services/api.js";

/**
 * A fetch that records the call and answers with `status` and `body`.
 * @param {number} status
 * @param {unknown} body
 * @param {Record<string, string>} [headers]
 */
function fakeFetch(status, body, headers = {}) {
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({ url, init });
    return new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json", ...headers },
    });
  };
  return { fetch, calls };
}

test("a GET has no CSRF header and no body; the JSON comes back", async () => {
  const { fetch, calls } = fakeFetch(200, { id: "ac-1" });
  const api = new ApiClient({ fetch });
  const result = await api.get("/devices/ac-1");
  assert.deepEqual(result, { ok: true, status: 200, data: { id: "ac-1" }, code: null, field: null, retryAfter: null });
  assert.equal(calls[0].url, "/api/v1/devices/ac-1");
  assert.equal(calls[0].init.headers[CSRF_HEADER], undefined);
  assert.equal(calls[0].init.body, undefined);
  assert.equal(calls[0].init.credentials, "same-origin");
});

test("a POST sends JSON with the CSRF header; a 204 has no data", async () => {
  const { fetch, calls } = fakeFetch(204, null);
  const api = new ApiClient({ fetch });
  const result = await api.post("/devices/ac-1/name", { name: "Salon" }, { "X-Confirm-Id": "ac-1" });
  assert.equal(result.ok, true);
  assert.equal(result.data, null);
  const { headers, body, method } = calls[0].init;
  assert.equal(method, "POST");
  assert.equal(headers[CSRF_HEADER], CSRF_VALUE);
  assert.equal(headers["Content-Type"], "application/json");
  assert.equal(headers["X-Confirm-Id"], "ac-1");
  assert.equal(body, JSON.stringify({ name: "Salon" }));
});

test("upload sends the file as it is, as application/octet-stream", async () => {
  const { fetch, calls } = fakeFetch(200, { id: "ac-1" });
  const api = new ApiClient({ fetch });
  const file = new Blob([new Uint8Array([0x89, 0x50, 0x4e, 0x47])]);
  await api.upload("/devices/ac-1/image?format=png", file);
  const { headers, body, method } = calls[0].init;
  assert.equal(method, "POST");
  assert.equal(headers["Content-Type"], "application/octet-stream");
  assert.equal(headers[CSRF_HEADER], CSRF_VALUE);
  assert.equal(body, file);
});

test("an error answer gives the code, the field and Retry-After", async () => {
  const { fetch } = fakeFetch(422, { code: "invalid_image", field: "unsafe_svg" }, { "Retry-After": "7" });
  const api = new ApiClient({ fetch });
  const result = await api.del("/devices/ac-1/image");
  assert.deepEqual(result, { ok: false, status: 422, data: null, code: "invalid_image", field: "unsafe_svg", retryAfter: 7 });
});

test("an answer without JSON is a generic error; a bad Retry-After is ignored", async () => {
  const fetch = async () => new Response("<html>proxy</html>", { status: 502, headers: { "Retry-After": "soon" } });
  const result = await new ApiClient({ fetch }).get("/status");
  assert.deepEqual(result, { ok: false, status: 502, data: null, code: "generic", field: null, retryAfter: null });
});

test("a 401 goes to the session manager, except for the login itself", async () => {
  const seen = [];
  const { fetch } = fakeFetch(401, { code: "unauthorized" });
  const api = new ApiClient({ fetch, onUnauthorized: (path) => seen.push(path) });
  await api.get("/devices");
  await api.post("/auth/login", { password: "x" });
  assert.deepEqual(seen, ["/devices"]);
});

test("a network failure is status 0 with the code network", async () => {
  const fetch = async () => {
    throw new TypeError("Failed to fetch");
  };
  const result = await new ApiClient({ fetch }).get("/status");
  assert.deepEqual(result, { ok: false, status: 0, data: null, code: "network", field: null, retryAfter: null });
});

test("segment encodes a path part", () => {
  assert.equal(segment("ac-1"), "ac-1");
  assert.equal(segment("a/b c"), "a%2Fb%20c");
});
