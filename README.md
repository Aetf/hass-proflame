# SIT Proflame Fireplace for Home Assistant

[![CI](https://github.com/Aetf/hass-proflame/actions/workflows/ci.yml/badge.svg)](https://github.com/Aetf/hass-proflame/actions/workflows/ci.yml)
[![HACS](https://img.shields.io/badge/HACS-custom-41BDF5)](https://hacs.xyz/)

Control a gas fireplace driven by the SIT Proflame 2 remote system from Home
Assistant: fire, flame level, blower, accent light, pilot mode, an optional
thermostat regulating from any temperature sensor you have, and an auto-off
timer. Home Assistant follows the physical handset too, so using one never
confuses the other.

It works over **any `radio_frequency` OOK transmitter** — for example
[hass-hackrf-proxy](https://github.com/Aetf/hass-hackrf-proxy) — rather than
one specific radio dongle. The protocol lives in the
[proflame](https://github.com/Aetf/proflame) library, which the manifest
pip-installs.

## Requirements

- Home Assistant **2026.9 or later**.
- A `radio_frequency` transmitter entity that can reach 315 MHz (FCC) or
  433.92 MHz (CE) — whichever variant your appliance uses.
- For setup's listen step and for following the handset: a radio that
  *receives*. Any `radio_frequency` receiver entity that tunes to the band
  will do; hass-hackrf-proxy radios without one are reached as described
  under [Roadmap](#roadmap). It need not be the radio that transmits.

## Installing

[![Open this repository inside HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Aetf&repository=hass-proflame&category=integration)

In [HACS](https://hacs.xyz/), search for **SIT Proflame Fireplace**, download it, and
restart Home Assistant. The button above opens the same page directly.

Until the integration is listed in the HACS default catalog, add
`https://github.com/Aetf/hass-proflame` as a custom repository (category:
integration) first. Without HACS, copy `custom_components/proflame/` into
your config's `custom_components/` and restart.

## Setting up

[![Start the config flow in your Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=proflame)

Add **SIT Proflame Fireplace** from Settings → Devices & services. The flow
asks for a band, a transmitter and a receiver (the radio behind the
transmitter is preselected when it can hear), then listens for **one button
press on your handset** and learns everything from that frame: the handset's
identity and both of its checksum constants. Nobody types in hex — and, more
to the point, those constants are *per handset*, so hardcoding anyone's would
be wrong for every other remote. The flame, blower, light and pilot settings
in that frame become the fireplace's starting state, so the first command from
Home Assistant does not reset them; the fire itself always starts as off.

Afterward:

- **Options**: the temperature sensor (adding one creates the thermostat;
  removing it removes the thermostat), and the opt-in state re-send: its
  interval (0, the default, disables it) and whether it also covers a
  continuous pilot.
- **Reconfigure**: the transmitter, the receiver and the band — separate from
  options because they change how the appliance is *reached*, and the radios
  may move without the handset changing. Leaving the receiver empty gives a
  transmit-only setup: Home Assistant still controls the fireplace but no
  longer follows the handset.

## What you get

| Entity | Field |
|--------|-------|
| `switch` (the device's main entity) | fire on/off |
| `number`, 0–6 | flame level |
| `fan`, six speeds | blower |
| `light`, six levels | accent light |
| `select`, configuration category | pilot — continuous (CPI) or intermittent (IPI) |
| `select` | auto-off timer |
| `climate` | thermostat, once a temperature sensor is configured; carries the blower as its fan mode |
| `sensor`, diagnostic | who controls the fire: nobody, the handset's thermostat (ON or SMART), or the Home Assistant thermostat |
| `sensor` ×3, diagnostic | when the radio last succeeded, when it last failed and why, and how many transmissions have failed |

## Worth knowing before relying on it

- **Commands are sent, not confirmed.** The appliance answers no questions,
  so Home Assistant holds a belief. If you opt in, it re-sends that belief
  after a quiet interval, but only for a fireplace that is off: the re-send never
  lights the fire, and never runs at startup. The diagnostic sensors say when the
  radio last managed to speak, and when it last failed.
- **The handset keeps working.** Home Assistant decodes what the receiver
  hears and follows it. The reverse is impossible — the handset has no
  receiver — so after a command from Home Assistant the handset is stale
  until its next press, which will re-assert its own state.
- **While the handset's own thermostat is running, it has the fire.** It
  repeats its state every eleven minutes or so and the appliance obeys, so
  Home Assistant only follows: switching the fire, changing its level and
  starting the Home Assistant thermostat are refused. A refused "off",
  including the auto-off timer's, also raises an issue under Settings →
  Repairs. Set the handset's thermostat to OFF to control the fire from Home
  Assistant. A handset that has gone quiet for 22 minutes no longer blocks
  anything.
- **The auto-off timer is the only built-in safety feature, deliberately.**
  Presence, schedules and open windows belong in automations, which can see
  the rest of your house; the timer needs nothing but the fire, survives
  restarts, and stops the Home Assistant thermostat before extinguishing. It
  cannot stop the handset's thermostat, and says so when it runs into it.
- The design rationale behind all of this is written down in
  [docs/DESIGN.md](docs/DESIGN.md), and the integration's full state machine
  in [docs/STATE.md](docs/STATE.md).

## Troubleshooting

When the transmitter or receiver a fireplace was set up with is gone — its
entity deleted, its integration removed — Settings → Repairs says so, and
**Reconfigure** picks another. Without a transmitter the fireplace stays
unloaded; without a receiver it still obeys Home Assistant but no longer
follows the handset.

Turn on debug logging from the integration's page (Settings → Devices &
services → SIT Proflame Fireplace → Enable debug logging), press a button
on the handset, then turn it off again to download the log. It holds every
burst a receiver handed over, in full, as signed microseconds (positive is
carrier on), along with what came of it: when listening started or
stopped, bursts with no Proflame frame in them, frames from another
handset, and each state followed. That is enough to reproduce a reception
problem without any other tool, so attach it when reporting one.

## Roadmap

- **Receivers without an entity are reached through a legacy layer, to be
  retired.** The receiver is a `radio_frequency` receiver entity, heard
  through Home Assistant's own subscription. Home Assistant before 2026.11
  has no such entities, and
  [hass-hackrf-proxy](https://github.com/Aetf/hass-hackrf-proxy) before its
  receiver entity has none; for those radios
  `custom_components/proflame/receiver_legacy.py` listens on the dispatcher
  signal hass-hackrf-proxy re-broadcasts the daemon's frames on
  (`hackrf_proxy_rx_frame_{entry_id}`). A radio that offers a receiver entity
  is listed only as that entity, and a fireplace set up on a legacy receiver
  moves onto the radio's entity by itself: at the first restart or reload
  after that entity appears. The layer goes once the minimum Home Assistant
  is 2026.12.
- **Upstreaming.** The intended path is the protocol encoder into Home
  Assistant's `rf-protocols` library first, then this integration into core
  once it meets the quality-scale bar.

## Related work

- [HACS-Proflame2](https://github.com/jeffgregx2/HACS-Proflame2) by
  jeffgregx2 (GPL-3.0, actively developed) — the closest neighbor: a Home
  Assistant integration for the same appliances that drives its own radio
  hardware directly (a LilyGO T-Embed CC1101 over Wi-Fi, or a YardStick One
  on USB), with guided learning, saved profiles, and live listening on the
  LilyGO. Choose it if you want a dedicated, purpose-built dongle path. This
  integration bets on Home Assistant's `radio_frequency` platform instead —
  any OOK transmitter entity works, present or future — and keeps the
  protocol in a reusable library.
- [smartfire](https://github.com/johnellinwood/smartfire) (GPL-3.0, 2020) —
  the original public Proflame 2 reverse engineering, credited in detail in
  the [protocol notes](https://github.com/Aetf/proflame/blob/main/docs/PROTOCOL.md).
- [rtl_433](https://github.com/merbanan/rtl_433) carries a receive-only
  Proflame 2 decoder — handy for watching frames with an RTL-SDR,
  independent of Home Assistant entirely.

## Trademarks

Independent and unofficial: not affiliated with, endorsed by, or sponsored by
SIT S.p.A. "SIT" and "Proflame" are their trademarks, used here only to name
the appliances this integration controls. See [NOTICE](NOTICE).

## License

MIT OR Apache-2.0, at your option.
