// Shared JSDoc types of the panel interface (C4 shapes, contracts/panel-openapi.yaml).
// The module has no code; `tsc --checkJs` reads the typedefs.

/**
 * @typedef {"open" | "protected" | "misconfigured" | "unknown" | "unreachable"} PanelMode
 * @typedef {"Connecting" | "Syncing" | "Live" | "Reconnecting" | "Lost" | "LoginRequired" | "Stopped"} StreamState
 * @typedef {string} Lang a code from services/languages.js
 * @typedef {"C" | "F"} Unit
 * @typedef {"dark" | "light"} Theme
 * @typedef {{ lang: Lang, unit: Unit, theme: Theme }} Prefs
 *
 * @typedef {{
 *   access?: string, type?: string, values?: string[], minimum?: number, maximum?: number, step?: number,
 *   local_only?: boolean, unconfirmed?: boolean
 * }} Capability
 * @typedef {{ command_id: string, source?: string, changes?: Record<string, unknown> }} PendingCommand
 * @typedef {{ field: string, value: string, expected: string }} ConfigError
 * @typedef {{ type: string, version: string, source: string }} DeviceImage
 * @typedef {{ function: string, enabled: boolean, default: boolean, has_channel?: boolean }} SuplaChannelChoice
 * @typedef {{ total: number, used: number, free: number }} SuplaChannelRoom
 * @typedef {{
 *   since: string, baseline_since: string, protocol_before: string | null, protocol_now: string | null,
 *   added: string[], missing: string[], missing_functions: string[], unknown_added: string[]
 * }} DpChange
 * @typedef {{
 *   id: string,
 *   name: string,
 *   profile_id?: string | null,
 *   address?: string | null,
 *   origin?: string,
 *   connection_state: string,
 *   config_error?: ConfigError | null,
 *   capabilities: Record<string, Capability>,
 *   state: Record<string, unknown>,
 *   held?: Record<string, unknown>,
 *   state_revision: number,
 *   diagnostic_only?: boolean,
 *   protocol_version?: string | null,
 *   pending?: PendingCommand | null,
 *   pending_commands?: PendingCommand[],
 *   last_change_source?: string,
 *   last_change_at?: string | null,
 *   image?: DeviceImage | null,
 *   image_off?: DeviceImage | null,
 *   file_name?: string | null,
 *   supla_channels?: SuplaChannelChoice[],
 *   supla_channel_room?: SuplaChannelRoom | null,
 *   quiet_commands?: boolean | null,
 *   room_sensor?: RoomSensor | null,
 *   paused_until?: string | null,
 *   dp_change?: DpChange | null,
 *   energy?: EnergyUse | null
 * }} Device
 * @typedef {{
 *   channel_id: number, via: "server" | "lan", mode: "heat" | "cool", start_at: number, stop_at: number,
 *   access: string, temperature: number | null, at: string | null, advice: "heat" | "cool" | "wait" | null,
 *   control: boolean, phase: "running" | "idle" | "paused" | null,
 *   paused_by: "manual" | "no_answer" | "refused" | null, sent_target: number | null,
 *   stale: boolean, resting: boolean, long_run: boolean
 * }} RoomSensor
 * @typedef {{
 *   since: string | null, today_kwh: number | null, yesterday_kwh: number | null,
 *   last_30_days_kwh: number | null, power_w: number | null, unconfirmed: boolean
 * }} EnergyUse
 *
 * @typedef {{
 *   device_id: string, name: string, origin?: string, connection_state: string,
 *   protocol_version?: string | null, last_read_at?: string | null, next_retry_at?: string | null,
 *   error_kind?: string | null, hint?: string | null, validation_error?: string | null
 * }} DeviceStatus
 * @typedef {{ at: string, scope: string, kind: string, message: string }} RecentError
 * @typedef {{
 *   state: "available" | "up_to_date" | "unknown" | "error" | "off",
 *   latest: string | null,
 *   checked_at: string | null,
 *   changelog_url: string
 * }} UpdateStatus
 * @typedef {{
 *   version?: string,
 *   password_set?: boolean,
 *   panel_mode?: PanelMode,
 *   panel_warnings?: string[],
 *   problems?: string[],
 *   command_confirm_s?: number | null,
 *   supla?: Record<string, string>,
 *   secret_store?: string,
 *   devices?: DeviceStatus[],
 *   recent_errors?: RecentError[],
 *   update?: UpdateStatus | null
 * }} Status
 *
 * @typedef {{ value: unknown, commandId: string | null }} PendingField
 * @typedef {{ key: string, params?: Record<string, string | number>, until: number }} DeviceMessage
 *
 * @typedef {{
 *   mode: PanelMode,
 *   loggedIn: boolean,
 *   expired: boolean,
 *   warnings: string[],
 *   status: Status | null,
 *   stream: StreamState,
 *   lastDataAt: number | null,
 *   devices: Device[],
 *   devicesLoaded: boolean,
 *   pending: Record<string, Record<string, PendingField>>,
 *   messages: Record<string, DeviceMessage>,
 *   prefs: Prefs,
 *   commandConfirmS: number,
 *   capture: Record<string, unknown> | null
 * }} AppState
 *
 * @typedef {{ ok: boolean, status: number, data: any, code: string | null, field: string | null, retryAfter: number | null }} ApiResult
 */

export {};
