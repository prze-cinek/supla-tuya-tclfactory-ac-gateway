---
inclusion: fileMatch
fileMatchPattern: "gateway/panel/**"
---

# Panel (server and UI)

User guide: `docs/user/panel.md`; technical: `docs/panel.md`; API:
`contracts/panel-openapi.yaml` (C4, version "1", additive changes only).

## UI rules (`gateway/panel/static/`, no build step)

How a screen is laid out and how to check its look (screenshots at 1280 and
390 px before saying done): `panel-design.md`.


- Plain JavaScript modules with JSDoc types; `tsc --checkJs --strict` must
  pass (`make panel-js`).
- CSP is `default-src 'self'; frame-ancestors 'none'; base-uri 'none';
  form-action 'self'`: no inline `<script>`, no `style=` attribute, no
  `on*=` attributes, no `eval`, no `new Function`, no string timers.
- Put data into the DOM only with `textContent` and `setAttribute` (the `h()`
  helper in `js/components/dom.js`). Never `innerHTML`, `outerHTML`,
  `insertAdjacentHTML`, `document.write`, or `setAttribute` of `style` or
  `on*`. `tools/check_panel_js.py` enforces this.
- i18n: the languages are listed only in `js/services/languages.js` (recipe:
  `docs/dev/how-to.md`); never compare `i18n.lang` with a code, use
  `localeOf()`. Every key in Polish and English, no empty text
  (`tests/panel_js/i18n.test.mjs`). The core `i18n/<lang>.json` holds what
  the eager modules use; a lazy screen's texts go into its part
  `i18n/<lang>/<part>.json`, listed in `SCREEN_TEXTS` in `js/app.js`. Feature
  labels are `feature.<name>` (core).
- Accessibility: WCAG 2.1 A/AA, labelled controls, visible focus, no
  information by colour only, `aria-live` only for meaningful changes. axe-core
  in `tests/panel_browser/test_accessibility.py` must find zero
  `critical`/`serious` issues.
- Look: colours, spacing and radii only from the tokens at the top of
  `css/app.css` (`--surface`, `--border-soft`, `--surface-selected`, ...),
  in both themes. A screen section is a `.card`; a state is a badge with a
  text, never a colour alone (`.badge-ok`, `-warn`, `-danger`, `-info`,
  `-muted`). One primary button per view; a destructive action is
  `.btn-outline-danger`, kept apart.
- S3 places a feature by its name, from the `FEATURES` table in
  `js/screens/device.js`, never by its type, access or evidence level (rule
  and cards: `panel-design.md`, "One function, one place, one look").
- Texts: sentence case (no all-caps states), Polish texts fully Polish
  (English only for proper names and Tuya terms in brackets, e.g. "Klucz
  lokalny (local key)"); a new key in both dictionaries; a profile value
  without a text is shown readable by `optionText` ("medium_low" ->
  "Medium low"), never as a raw code, but every value of the shipped
  profiles has its own text. Screen names:
  Sterowanie / Control, Status, Urządzenia / Devices, Diagnostyka /
  Diagnostics.
- The capture wizard: one card "Co teraz zrobić" per step with one big
  instruction; while it watches (baseline, a window) only "Przerwij i
  zapisz" is offered; the "Done" value is read when clicked (`doneValue`).
- The SUPLA schedule card in S3 (`components/schedule.js`) is read only:
  never add a control that changes the schedule; it is changed in the SUPLA
  app. Colours come from `data-accent` / `data-program` in CSS, never from
  inline styles.
- Keys typed in the add-device wizard stay masked and in the closure only;
  never store them in `localStorage` or logs.

## Server rules (`gateway/panel/*.py`)

- The panel controls devices only through the core API (C7) with
  confirmation. Never use `raw_write`; never write a function that is not
  confirmed writable (`422 unconfirmed_function`). The only write of the
  capture driver is "Verify the writing": `submit_command` (source `panel`)
  after the user presses Send, then a yes / no / unsure confirmation.
- Rate limits (`gateway/panel/ratelimit.py`): at most 10 commands per device
  in 10 s and one power change per device every 3 s (`429` with
  `Retry-After`). Do not loosen them.
- Changes (`POST`, `DELETE`) need `X-Requested-With: gateway-panel` and a
  matching `Origin` (`GATEWAY_PANEL_PUBLIC_ORIGIN` for a reverse proxy).
- Password from `GATEWAY_PANEL_PASSWORD` or `_FILE`; without it mode `open`
  refuses add/remove/diagnostics/capture (`password_required`).
  S7 settings that rebuild a device's channels (channel choices, "Quiet
  commands" `POST /devices/{id}/quiet-commands`) are password only too.
- Everything returned or logged goes through redaction; never log a
  password, token, `local_key` or `device_id`.
- A panel failure never stops the core or the SUPLA process and never
  changes the health check; it goes into `problems` of `gateway status`.
- The only admin call the panel has is `discover` (S8, UDP listen, read
  only, one at a time: `409 busy`); NFR3.19 still forbids `raw_write` and
  any other C5 call (`tests/panel/test_api.py`). The new-device wizard
  never writes a DP; saving a profile and switching a device need a
  password (`PASSWORD_ONLY`) and follow the level 1-3 write rule.
- S9 device health (`device-health.js`, all routes in `PASSWORD_ONLY`) uses
  no C5 call: the connection check is a C7 read of an online device or
  `reset_device`; a new `local_key` goes only to the secret store and is
  never returned. The support bundle passes `anonymize` and the redaction
  list. Status badges in tables must keep 4.5:1 on `--surface-raised` in
  both themes (axe runs S9 at 320 px).
- A device picture is shown only with `createDevicePicture` (an `img`,
  never inline SVG); uploads go through `ApiClient.upload` as
  `application/octet-stream`. Never make the gateway trust an uploaded SVG:
  `gateway/media.py` checks it and the picture route keeps its own sandbox
  CSP (`security_headers` uses `setdefault`).

## Tests

```bash
make panel-js
make panel-browser
uv run --locked pytest tests/panel tests/test_runtime_panel.py -m "not browser" -q
make cov-python
```

`make cov-python` also enforces ≥ 80% coverage of `gateway/panel/*` alone.
