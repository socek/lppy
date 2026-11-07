# lppy

Python driver and daemon for the **Loupedeck Live** controller on Linux. It replaces the
official Loupedeck software: it talks to the device over its USB serial port, renders images on
its touch screen and maps buttons, knobs and touches to actions provided by plugins.

## Overview

- `lppy/daemon/app.py` – the daemon. Reads `~/.config/ldpy.toml`, loads plugins, detects devices
  (hot-plug, checked every second) and runs the async tasks. `SIGUSR1` reloads the configuration,
  `SIGINT`/`SIGTERM` exit.
- `lppy/driver/` – the device protocol (`devices.py`), communication and repaint tasks
  (`tasks.py`), command codes (`consts.py`), pages and action resolvers.
- `lppy/plugins/` – actions you can bind to keys and knobs: `pulseaudio`, `spotify`,
  `playerctl`, `obs`, `runscript`, `pages` (and an unfinished `rest`).

## Loupedeck Live protocol

This is the protocol as implemented in `lppy/driver/`. It was not taken from official
documentation, so command codes that are defined but unused are not verified.

### Connection

The device shows up as a USB serial port (for example `/dev/ttyACM0`). The default baud rate is
256000.

After opening the port the host sends a websocket-like HTTP upgrade request:

```
GET /index.html
HTTP/1.1
Connection: Upgrade
Upgrade: websocket
Sec-WebSocket-Key: xaxiscelo

```

The device answers with:

```
HTTP/1.1 101 Switching Protocols
Upgrade: websocket
Connection: Upgrade
Sec-WebSocket-Accept: EqLgCGt60oQVT7QwxrLOg5p16PA=

```

(lines end with `\r\n`). After that, both sides exchange websocket-style binary frames.

### Frames sent to the device

Every frame starts with a header:

| Payload size | Header |
|---|---|
| ≤ 255 bytes | 6 bytes: `0x82`, `0x80 + length`, `0x00 × 4` |
| > 255 bytes | 14 bytes: `0x82`, `0xFF`, `0x00 × 4`, length as big-endian `uint32` (bytes 6–9), `0x00 × 4` |

The header is followed by the message:

```
[length] [command] [transaction id] [payload ...]
```

- `length` – length of the whole message (length + command + transaction id + payload),
  capped at `0xFF`.
- `command` – command code (see below).
- `transaction id` – counter from 1 to 255 that wraps back to 1.

### Frames received from the device

```
[0x82] [length] [... length - 1 bytes ...]
```

The first byte of the remaining data is the command code, the rest is its payload.

### Commands

All multi-byte integers are big-endian.

| Code | Name | Direction | Payload |
|---|---|---|---|
| `0x00` | `BUTTON_PRESS` | device → host | `uint16` control index, then `0x00` = pressed, `0x01` = released |
| `0x01` | `KNOB_ROTATE` | device → host | `uint16` control index, then `0x01` = right, otherwise left |
| `0x4D` | `TOUCH` | device → host | `x` = `uint16` at bytes 2–3, `y` = `uint16` at bytes 4–5 |
| `0x6D` | `TOUCH_END` | device → host | same as `TOUCH` |
| `0x02` | `SET_COLOR` | host → device | `[index, R, G, B]` |
| `0x09` | `SET_BRIGHTNESS` | host → device | 1 byte brightness |
| `0x10` | `FRAMEBUFF` | both | host → device: display id, `x`, `y`, `width`, `height` (`uint16` each), then pixel data. The device's reply is ignored |
| `0x03` | `SERIAL` | – | defined, unused |
| `0x06` | `RESET` | – | defined, unused |
| `0x07` | `VERSION` | – | defined, unused |
| `0x0D` | `MCU` | – | defined, unused |
| `0x0F` | `DRAW` | – | defined, unused |
| `0x1B` | `SET_VIBRATION` | – | defined, unused |
| `0x52` | `TOUCH_CT` | – | defined, unused |
| `0x72` | `TOUCH_END_CT` | – | defined, unused |

### Display

- One 480×270 screen, display id `b"\x00M"`.
- Pixel format: `BGR;16` (16-bit RGB565, 2 bytes per pixel), so a full frame is
  480 × 270 × 2 bytes.
- lppy always sends the full screen (`x = 0`, `y = 0`, `width = 480`, `height = 270`). It keeps
  two buffers and skips the write when nothing changed.

Screen areas used to map touches to controls (`x`, `y`, `width`, `height`):

| Area | Columns / position |
|---|---|
| `knob1`–`knob3` | left strip, `x = 0`, 60 px wide, at `y = 0 / 91 / 181`, 90 px high |
| `knob4`–`knob6` | right strip, `x = 420`, 60 px wide, at `y = 0 / 91 / 181`, 90 px high |
| `key1`–`key12` | 4×3 grid of 84×84 keys, columns at `x = 64 / 155 / 245 / 325`, rows at `y = 0 / 90 / 180` |

### Control indexes

| Index | Control |
|---|---|
| 1–6 | `knob1`–`knob6` (rotation and press) |
| 7 | `main` |
| 8–14 | `button1`–`button7` (round buttons with RGB backlight, set with `SET_COLOR`) |

### Startup and shutdown

On connect lppy sets the configured brightness (`SET_BRIGHTNESS`) and the colors of all round
buttons (`SET_COLOR`). On exit it paints a black frame and sets brightness to 0.
