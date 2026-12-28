`lite.svg`, `lite-large.svg` and the action SVGs are original vector artwork for MCU Lite.
The icon follows the owner's MCU Flasher icon family sheet. `lite-large.svg` is the full
drawing, used from 128 px up in the PNG and the multi-resolution Windows ICO. Smaller sizes
have simpler drawings of their own; `lite.svg` is the one the window shows.
`ai.svg` is the main app's mark for its AI assistant (`src/assets/icons/actions/ai.svg`), in white.
`sun.svg` and `moon.svg` are original vector controls for Light/Dark mode.

`boards.json` is the official PlatformIO board catalog retrieved on 2026-11-13
from https://api.platformio.org/v2/boards (1,656 catalog entries). It supplies
exact picker identities, not hardware detection or toolchain readiness. Installed
native board manifests take precedence. No board is automatically selected.

GUI framework API: egui/eframe 0.33.3, https://github.com/emilk/egui/tree/0.33.3.
Package installation follows PlatformIO 6.2's documented `pio pkg install` API:
https://docs.platformio.org/en/stable/core/userguide/pkg/cmd_install.html.
