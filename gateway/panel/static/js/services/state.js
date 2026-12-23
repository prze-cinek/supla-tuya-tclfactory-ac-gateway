// Pure state helpers: the initial state, the device list and the SSE events
// applied to it (BR4.4, BR4.6, BR5.1, BR5.4, BR5.5). No DOM, no timers.

/** @typedef {import("../types.js").AppState} AppState */
/** @typedef {import("../types.js").Device} Device */
/** @typedef {import("../types.js").Prefs} Prefs */

export const FEATURES = "features";
export const DEFAULT_CONFIRM_S = 10;

/**
 * @param {Prefs} prefs
 * @returns {AppState}
 */
export function initialState(prefs) {
  return {
    mode: "unknown",
    loggedIn: false,
    expired: false,
    warnings: [],
    status: null,
    stream: "Stopped",
    lastDataAt: null,
    devices: [],
    devicesLoaded: false,
    pending: {},
    messages: {},
    prefs,
    commandConfirmS: DEFAULT_CONFIRM_S,
    capture: null,
  };
}

/**
 * The flat field names of a nested HvacState (`features.eco`).
 * @param {Record<string, unknown> | null | undefined} nested
 * @returns {Record<string, unknown>}
 */
export function flatten(nested) {
  /** @type {Record<string, unknown>} */
  const flat = {};
  for (const [key, value] of Object.entries(nested ?? {})) {
    if (key === FEATURES && value && typeof value === "object" && !Array.isArray(value)) {
      for (const [name, item] of Object.entries(value)) {
        flat[`${FEATURES}.${name}`] = item;
      }
    } else {
      flat[key] = value;
    }
  }
  return flat;
}

/**
 * Merge the fields of `update` into `state` (both nested); fields missing
 * from the update stay as they are (BR5.4).
 * @param {Record<string, unknown>} state
 * @param {Record<string, unknown>} update
 * @returns {Record<string, unknown>}
 */
export function mergeState(state, update) {
  const merged = { ...state };
  for (const [key, value] of Object.entries(update)) {
    const current = merged[key];
    if (key === FEATURES && isObject(value) && isObject(current)) {
      merged[key] = { ...current, ...value };
    } else {
      merged[key] = value;
    }
  }
  return merged;
}

/**
 * @param {unknown} value
 * @returns {value is Record<string, unknown>}
 */
function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * The confirmed value of one flat field.
 * @param {Device} device
 * @param {string} field
 * @returns {unknown}
 */
export function confirmedValue(device, field) {
  return flatten(device.state)[field];
}

/**
 * The shown value of a field: own pending, server pending, held for a unit
 * that is off, else confirmed (BR4.4).
 * @param {AppState} state
 * @param {Device} device
 * @param {string} field
 * @returns {{ value: unknown, pending: boolean, held: boolean }}
 */
export function shownValue(state, device, field) {
  const own = state.pending[device.id]?.[field];
  if (own !== undefined) {
    return { value: own.value, pending: true, held: false };
  }
  for (const command of device.pending_commands ?? []) {
    const changes = flatten(/** @type {Record<string, unknown>} */ (command.changes ?? {}));
    if (field in changes) {
      return { value: changes[field], pending: true, held: false };
    }
  }
  const held = flatten(device.held);
  if (field in held) {
    return { value: held[field], pending: false, held: true };
  }
  return { value: confirmedValue(device, field), pending: false, held: false };
}

/**
 * BR4.6: controls work only for an online device, a live stream and a usable panel.
 * @param {AppState} state
 * @param {Device} device
 * @returns {boolean}
 */
export function controlsEnabled(state, device) {
  return (
    device.connection_state === "online" &&
    state.stream === "Live" &&
    state.mode !== "misconfigured" &&
    !device.config_error
  );
}

/**
 * @param {AppState} state
 * @param {string} id
 * @returns {Device | undefined}
 */
export function findDevice(state, id) {
  return state.devices.find((device) => device.id === id);
}

/**
 * @param {AppState} state
 * @param {string} id
 * @param {(device: Device) => Device} change
 * @returns {AppState}
 */
function withDevice(state, id, change) {
  let changed = false;
  const devices = state.devices.map((device) => {
    if (device.id !== id) {
      return device;
    }
    const next = change(device);
    changed = changed || next !== device;
    return next;
  });
  return changed ? { ...state, devices } : state;
}

/**
 * The REST snapshot of WF3 step 3 replaces the device list.
 * @param {AppState} state
 * @param {Device[]} devices
 * @returns {AppState}
 */
export function applySnapshot(state, devices) {
  const known = new Set(devices.map((device) => device.id));
  /** @type {AppState["pending"]} */
  const pending = {};
  for (const [id, fields] of Object.entries(state.pending)) {
    if (known.has(id)) {
      pending[id] = fields;
    }
  }
  return { ...state, devices, devicesLoaded: true, pending };
}

/**
 * `state_update`: skipped when its revision is not newer (BR5.1).
 * @param {Device} device
 * @param {Record<string, any>} data
 * @returns {Device}
 */
function applyStateUpdate(device, data) {
  if (typeof data.state_revision !== "number" || data.state_revision <= device.state_revision) {
    return device;
  }
  const update = isObject(data.state) ? data.state : {};
  const before = flatten(device.state);
  const state = mergeState(device.state, update);
  const after = flatten(state);
  const valuesChanged = Object.keys(after).some((key) => after[key] !== before[key]);
  /** @type {Device} */
  const next = {
    ...device,
    state,
    state_revision: data.state_revision,
    connection_state:
      typeof data.connection_state === "string" ? data.connection_state : device.connection_state,
  };
  if (isObject(data.held)) {
    next.held = data.held;
  }
  const source = typeof data.source === "string" ? data.source : "unknown";
  if (source !== "unknown" || valuesChanged) {
    next.last_change_source = source;
    next.last_change_at = typeof data.last_change_at === "string" ? data.last_change_at : null;
  }
  return next;
}

/**
 * `command_result`: the command is no longer pending on the server side (BR4.4).
 * @param {Device} device
 * @param {Record<string, any>} data
 * @returns {Device}
 */
function applyCommandResult(device, data) {
  const pending = (device.pending_commands ?? []).filter(
    (command) => command.command_id !== data.command_id,
  );
  if (pending.length === (device.pending_commands ?? []).length) {
    return device;
  }
  return { ...device, pending_commands: pending, pending: pending.at(-1) ?? null };
}

/**
 * Apply one SSE event (name and data) to the state.
 * @param {AppState} state
 * @param {string} name
 * @param {any} data
 * @returns {AppState}
 */
export function applyEvent(state, name, data) {
  if (!isObject(data)) {
    return state;
  }
  const id = typeof data.device_id === "string" ? data.device_id : "";
  switch (name) {
    case "state_update":
      return withDevice(state, id, (device) => applyStateUpdate(device, data));
    case "command_result":
      return withDevice(state, id, (device) => applyCommandResult(device, data));
    case "connection":
      return withDevice(state, id, (device) =>
        typeof data.connection_state === "string" &&
        data.connection_state !== device.connection_state
          ? { ...device, connection_state: data.connection_state }
          : device,
      );
    case "device_list":
      return Array.isArray(data.devices) ? applySnapshot(state, data.devices) : state;
    case "capture":
      return { ...state, capture: data };
    default:
      return state;
  }
}
