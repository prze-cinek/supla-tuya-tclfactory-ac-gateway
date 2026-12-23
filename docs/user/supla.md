# SUPLA

This guide connects the gateway to your SUPLA Cloud account and explains
what each channel does in the SUPLA app. The Polish version is
`docs/user/supla.pl.md` and has the same sections.

<!-- section: account -->
## 1. SUPLA Cloud account

1. Create an account at <https://cloud.supla.org> (or log in).
2. Note the address of your SUPLA server. SUPLA Cloud shows it for your
   account, in the form `svrNN.supla.org`.
3. **Enable the registration of new devices** in SUPLA Cloud (on the page
   with your devices). Without it SUPLA Cloud rejects the gateway. The switch
   can turn itself off after a while, so enable it right before the next
   step.

<!-- section: env -->
## 2. Account data in `.env`

In `.env` in the gateway folder:

```bash
SUPLA_EMAIL=<your SUPLA account e-mail>
SUPLA_SERVER=<svrNN.supla.org>
```

The gateway creates its SUPLA identity (GUID and AUTHKEY) once, at the first
start with both variables set, and keeps it in `data/supla/identity`. These
values never appear in the logs.

<!-- section: profile -->
## 3. Switch the device to its working profile

A device on `diagnostic-only` gets no SUPLA channels. When the air
conditioner has a working profile, switch it to that profile.

**A device added in the panel** (as in the quick start): open **New device**
for this air conditioner, click **Use the profile …** and confirm **Switch**. No
restart is needed.

**A device written in `config/gateway.yaml`**: change the profile in the file:

```yaml
devices:
  - id: test-ac-1
    name: Living room AC
    profile: AC-like-Fresh
```

`AC-like-Fresh` is the profile of family B (Fresh, protocol 3.3) and
`AC-like-Teta` of family A (Teta, protocol 3.5). The channel numbers stay the same when you change the profile.

Then restart with the new configuration:

```bash
docker compose up -d --force-recreate
docker exec supla-tuya-gateway gateway status --lang pl
```

`gateway status` shows the SUPLA process as `running` and, after a few
seconds, the registration as `registered`. The log shows the line
`.../supla/identity: new identity created` at the first registration. In the
SUPLA app a new device "SUPLA Tuya AC gateway" appears; each air conditioner
is a subdevice of it.

When you later add an air conditioner or a profile adds a channel, enable
the registration of new devices again before the restart. Whether SUPLA
Cloud needs it for new channels of a known device is `UNVERIFIED`.

<!-- section: channels -->
## 4. Channels and their names

Every air conditioner gets its channels with these default names (the device
`name` from `config/gateway.yaml` and a Polish label). SUPLA Cloud uses them
only for a channel that has no name yet; you can rename any channel in the
app.

| Channel | Default name | Kind in SUPLA |
|---|---|---|
| Thermostat | `<name>` | HVAC, heat/cool thermostat |
| Thermometer | `<name> - temperatura` | thermometer |
| Fan speed | `<name> - wentylator` | slider (dimmer) |
| Swing | `<name> - nawiew (swing)` | slider (dimmer) |
| Fresh-air fan | `<name> - świeże powietrze` | slider (dimmer) |
| Humidity | `<name> - wilgotność` | humidity sensor |

Fresh has all the channels of the table. Teta has the thermostat, thermometer,
fan speed and swing, plus an eco switch and a quiet slider. Other functions
(for example gentle wind) can get a channel in the panel: **Devices**,
**Settings**, "Channels in SUPLA".

<!-- section: app -->
## 5. What each channel does in the SUPLA app

Every channel shows only what the air conditioner confirmed. A change that
the device does not confirm goes back in the app after a few seconds. If you
change a channel again while the gateway still waits for the result of your
previous change, the newer value is kept and sent right after that result.

On Fresh and Teta units the gateway wrote these and they were checked: on/off,
temperature, mode, fan speed and swing; on Fresh also fresh air, on Teta eco
and quiet (README, section "Checked on a real device"). On your own unit, try
each function once and watch the air conditioner.

- **Thermostat.** On/off, mode cool (`COOL`), heat (`HEAT`) or auto (shown
  as `HEAT_COOL` with two set points; the gateway sends their middle), and
  the target temperature 16–31 °C: 0.5 °C steps on Fresh, 1 °C steps on Teta.
  The app gets this range from the profile. A weekly schedule program outside it (for
  example 10 °C) runs at the nearest limit. Dry and fan-only modes show as `OFF` (see section 7).
- **Thermometer.** Room temperature from the air conditioner. It is the main
  thermometer of the thermostat.
- **Fan speed.** Eight positions of the slider, from left to right: auto,
  silent, low, medium-low, medium, medium-high, high, turbo. Turbo and quiet
  of the remote control are these fan speeds. There is no "off": the slider
  at 0 % picks auto.
- **Swing.** Slider off = swing off, middle = horizontal, full = vertical.
- **Fresh-air fan** (Fresh). Slider off = fresh air off; 25 % low, 50 % medium,
  75 % high, 100 % auto. It is also off while the unit is off.
- **Eco** (Teta). The switch of the eco mode.
- **Quiet** (Teta). Slider off = normal, on = quiet mode.
- **Humidity** (Fresh). Room humidity as the unit reports it (read only). The tested
  unit reported 0, so the value may be missing on some models.

For the sliders, the value `off` in the profile means "slider turned off".
A slider position between two steps goes to the nearest step.

A temperature or slider changed while the air conditioner is off stays as you
set it, but the gateway writes it only after the unit is turned on. The panel
shows what waits and can cancel it.

<!-- section: schedule -->
## 6. Weekly schedule

The thermostat channel supports the weekly schedule of SUPLA.

- While the channel is in schedule mode, **the program wins**: a change with
  the remote control or the Smart Life app is put back to the program, at
  most once per 60 seconds per device.
- To let the remote control win again, switch the channel to manual mode in
  the SUPLA app. In manual mode the channel always shows what the air
  conditioner confirmed.
- The schedule uses the time zone of the container: `TZ` in `.env`
  (`Europe/Warsaw` by default). Use the same zone as your SUPLA account.
- The panel shows the schedule in the device details (card "SUPLA
  schedule"): whether it is running, the program now and the whole week.
  The panel only shows it; you change it in the SUPLA app. It appears once
  the gateway is connected to SUPLA Cloud.
- A countdown ("cool for one hour") ends when its time is up, or earlier when
  the remote control turns the unit off or picks another mode. A countdown
  set over the schedule always returns to the schedule. A restart of the
  gateway ends the countdown: the unit then stays as it is, or follows the
  schedule if that was on.
- The schedule stays on after a restart of the gateway. A set point changed
  only until the next program goes back to the program then.
- The behaviour on a real air conditioner is `UNVERIFIED`.

<!-- section: modes -->
## 7. Dry and fan-only modes

The `supla-device` library does not support the dry and fan-only modes yet.
When the air conditioner runs in one of them (set with the remote control or
the panel), the thermostat in SUPLA shows `OFF` while the unit runs. This
`OFF` sends no command. To turn the unit off from SUPLA, first choose
another mode (for example `COOL`), then `OFF`; or use the remote control or
the panel. `gateway status` also shows this limitation.

<!-- section: reset -->
## 8. Identity reset (register again)

When SUPLA Cloud rejects the gateway (you removed the device in SUPLA Cloud,
or registration was disabled at the first start), the gateway stops
connecting, also after a restart. `gateway status` then shows a
registration state starting with `rejected_` and what to do.

1. Enable the registration of new devices in SUPLA Cloud.
2. Run, with the exact `gateway.name` from `config/gateway.yaml`:

   ```bash
   docker exec -it supla-tuya-gateway gateway supla-identity reset --confirm "Home gateway" --lang pl
   ```

3. The gateway moves the old SUPLA files to
   `data/supla/identity-backup-<time>/`, restarts its SUPLA process (at most
   about 20 s, the container stays `healthy`) and registers as a **new**
   device. Set the channel names and the schedule again.

Use it only after a rejection. It refuses without changing anything when
the name does not match (`confirm_mismatch`), when SUPLA Cloud did not
reject the gateway (`supla_not_rejected`), or when the SUPLA process is
restarting (`device_busy`, try again in a minute).
