---
inclusion: fileMatch
fileMatchPattern: "gateway/panel/static/**"
---

# Panel look and layout

The panel must look tidy and consistent, not only work. The technical rules
(CSP, `h()`, i18n, WCAG, tokens) are in `panel-ui.md`; this file says how a
screen is laid out and how to check it. The author should never have to ask
for these again.

## Check it with your own eyes before you say "done"

Tests and axe do not see a hole in a layout. After every change to a screen:

1. Take screenshots at 1280 px and 390 px wide, with realistic data (a
   device with a picture and without, a profile with extras, an empty list).
   A throwaway test in `tests/panel_browser/` works: start the browser with
   `bash tools/panel_browser_server.sh start <PLAYWRIGHT_IMAGE> <port>` (values
   from the `Makefile`), use the `panel_server` and `login` fixtures, call
   `page.screenshot` / `locator.screenshot` into the scratchpad, stop the
   server, delete the test.
2. Look at both: alignment, empty space, what belongs to what, wrapping on
   the phone. The fixed navigation bar in a full-page screenshot is an
   artefact, not a bug.
3. Compare with the neighbouring screens (S1 Status is the reference for
   cards) and keep the same pattern.
4. Show the screenshots to the author when the change is visible.

## Layout

- **Cards like S1 Status.** A screen is an `h1`, then `section.card` blocks,
  each with an `h2` and, when useful, one short `.section-lead`. Never leave
  loose controls between cards.
- **Group by scope, the wider first.** What acts on the whole gateway
  (support bundle, backup) sits in its own card above what acts on one chosen
  device (picker, tools, DPS). A user must see at a glance what a button
  affects.
- **One function, one place, one look (S3).** The same function sits in the
  same card, in the same order, with the same icon, name and control for
  every profile. The place is a decision about the function, written once in
  the `FEATURES` table of `js/screens/device.js`; it never depends on how a
  unit stores the value (a bit, a text `"0"`/`"1"`, a boolean), on
  `writable` or on the evidence level, and it is never chosen again while a
  profile is edited. The cards:
  - "Settings" (`settings`): mode, fan speed, swing and features with a
    choice of several values (fresh air fan, louver positions);
  - "Functions" (`functions`): what is turned on or off (eco, quiet, gentle
    wind, anti-mould, light, UV, health, cleaning, sleep, beep), also when a
    profile can only read it;
  - "Readings" (`readings`): what the unit measures or reports (humidity,
    temperatures, filters, fault code), never a control.
  A plain on/off is always a switch (`isSwitch`: a boolean or exactly the
  values `off` and `on`), never two choice buttons. A new feature in a
  profile: first look whether the other profile already has it under the
  same name, then add one line to `FEATURES` and the `feature.<name>` texts;
  a test in `tests/panel_js/screens.test.mjs` fails without them. Moving a
  function to another card is a layout change for all profiles: ask the
  author. When "Functions" grows past "Settings", change how the tiles are
  laid out (read-only states go two in a row from 1240 px), never where a
  function is.
- **A choice in "Settings" is drawn, not only named:** every tile of a
  selector has a drawing above its text (`components/option-picture.js`: a
  propeller in a ring that fills for a speed, the stream of air in the room for swing and louvers) or the
  large icon of a mode. Pale is the range, `--accent-cool` the choice; light
  shapes that still read at 60 px wide (thin rays and heavy bars were both
  rejected by the author). The text stays. A new choice function gets a
  drawing there.
- **S3 columns:** "Settings" on the left; "Functions" and under it "Readings"
  on the right (`.detail-side`), so the right column is not left empty.
- **Heading levels follow the nesting:** `h1` screen, `h2` card, `h3`
  section inside a card, `h4` below that. A component that sits inside a
  card uses `h3`.
- **Sections inside a card stack in one column,** each with the same title
  style (`.settings-section` / `.settings-section-title`: a thin
  `--border-soft` line above, the title, then the content). Do not put
  unrelated blocks side by side in a two-column grid: the shorter one leaves
  a hole.
- **Side by side only for one thing and its controls,** e.g. a picture next
  to the file input and its hint (`flex-wrap`, so it stacks on a phone).
- **Empty states keep their size:** no picture is a dashed frame of the
  picture's size with a short text, not a missing box that shifts the
  layout.
- **Choices are tiles, not bare checkboxes in a row:** a bordered tile
  (`--radius-button`, padding, at least 44 px high) with the checkbox, the
  name and, under the name, a muted note; the chosen tile gets the
  `--accent-cool` border. Lay tiles out with
  `grid-template-columns: repeat(auto-fill, minmax(min(220px, 100%), 1fr))`.
- **Text width:** hints and leads at most about 72 characters wide; a hint
  sits under its control; the status line of a form comes last.
- **One primary button per view;** secondary actions `.btn-small`;
  destructive ones `.btn-outline-danger`, kept apart.
- **Spacing only from the tokens** (`--space-*`); the same distance between
  the same kinds of blocks on every screen.
- **Phone (390 px):** everything stacks, nothing scrolls sideways, touch
  targets 44 px, tables become the stacked card rows of `dataTable`.

## Before adding a style

Look for an existing class first (`.card`, `.section-lead`, `.field-label`,
`.field-hint`, `.settings-section`, `.tool-card`, `.device-chip`, `.badge-*`,
`.notice`, `.start-banner`). Add a new class only for a new pattern, name it
after the pattern, not after one screen, and keep the page-weight budget
(`test_first_load_weight_requests_and_reload` in
`tests/panel_browser/test_security_performance.py`).
