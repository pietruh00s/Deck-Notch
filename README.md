# Deck Notch

![Deck Notch](assets/banner.png)

[![License](https://img.shields.io/badge/license-BSD--3--Clause-0a7bd8?style=for-the-badge&labelColor=555)](LICENSE)
[![Release](https://img.shields.io/github/v/release/pietruh00s/Deck-Notch?style=for-the-badge&label=release&color=0a7bd8&labelColor=555)](https://github.com/pietruh00s/Deck-Notch/releases/latest)
[![Buy me a coffee](https://img.shields.io/badge/buy%20me%20a%20coffee-ffdd00?style=for-the-badge&logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/piotrosika)

A [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin for the Steam Deck. It shows a
floating "notch" bar at the top of the screen while you play:

- **FPS**, optionally split into base FPS and frame-generation FPS (FSR 3 / DLSS FG / Lossless Scaling),
  plus an `FSR` badge when gamescope upscaling is active
- **TDP**: current APU power draw, optionally with the power limit
- **Battery**: percentage, a charging bolt, and time left (until empty or until full)
- **Clock** (24h / 12h)

Everything is configured from the Quick Access Menu with native SteamOS controls: opacity, corner radius,
size, position, background / text / accent colours, colour-coded section labels, which values to show,
and whether the bar stays visible outside games.

## Installation

1. Download `deck-notch.zip` from [Releases](../../releases).
2. On the Deck: Decky → Settings → Developer → **Install plugin from ZIP**.

## How it works

| Part | Source |
|---|---|
| Bar | `notch_overlay.py` runs as a separate process (system `python3`). It opens an X11 window tagged `GAMESCOPE_EXTERNAL_OVERLAY` (the same mechanism MangoHud uses) and draws with cairo through `ctypes`. Nothing outside stock SteamOS is needed. |
| FPS | Frame times that gamescope sends to mangoapp over a SysV message queue, including per-display streams. |
| TDP | amdgpu `hwmon`: `power1_average` / `power1_input`, limit from `power1_cap` / `power2_cap`. |
| Battery | `/sys/class/power_supply/BAT*`, with the time estimate smoothed by a moving average. |
| Frame gen (Auto) | `/proc/<game pid>/maps` (is the lsfg-vk layer loaded) + `LSFGVK_CONFIG` / `SteamAppId` from the game's environment, matched against `[[profile]] active_in` in lsfg-vk's `conf.toml`. |
| Game-only mode | The frontend tracks running apps (`SteamClient.GameSessions`) and passes the state to the overlay. |

The backend (`main.py`) stores the settings and restarts the overlay if it crashes.

### Limitations

- Frame generation: the measured FPS already includes generated frames. With
  [decky-lsfg-vk](https://github.com/xXJSONDeruloXx/decky-lsfg-vk), the **Auto** mode checks whether the
  lsfg-vk layer is loaded in the focused game and reads that game's multiplier from `conf.toml`.
  In-game FSR 3 / DLSS frame generation can't be detected, so set the multiplier manually for those games.
- When the Steam performance overlay is on at the same time, both read the same gamescope messages.
  The FPS in the bar stays correct, but Steam's frame-time graph gets fewer data points.

## Building

Requires Node.js 20+.

```sh
npm ci
npm run build
```

On Windows, `./package.ps1` builds and packs `out/deck-notch.zip`. GitHub Actions builds the package on
every push and attaches it to a release when a `v*` tag is pushed.

Logs on the Deck: `~/homebrew/logs/deck-notch/`.

## Support

If Deck Notch makes your sessions on the Deck nicer, you can buy me a coffee ☕

<a href="https://buymeacoffee.com/piotrosika"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy me a coffee" height="48"></a>

## License

BSD-3-Clause, based on [decky-plugin-template](https://github.com/SteamDeckHomebrew/decky-plugin-template).
