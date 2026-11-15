# lppy

Python driver and daemon for the **Loupedeck Live** controller on Linux. It replaces the
official Loupedeck software: it talks to the device over its USB serial port, renders images on
its touch screen and maps buttons, knobs and touches to actions provided by plugins.

## Overview

- `lppy/daemon/app.py` – the daemon. Reads `~/.config/ldpy.toml`, loads plugins, detects devices
  (hot-plug, checked every second) and runs the async tasks. `SIGUSR1` reloads the configuration,
  `SIGINT`/`SIGTERM` exit.
- `lppy/driver/` – the device protocol (`devices.py`), communication, state and repaint tasks
  (`tasks.py`), command codes (`consts.py`), pages and action resolvers.
- `lppy/plugins/` – actions you can bind to keys and knobs: `pulseaudio`, `spotify`,
  `playerctl`, `obs`, `runscript`, `pages`, `discord` (and an unfinished `rest`).
  `discord` mutes and deafens in Vesktop through the MuteControl Vencord plugin and its Unix
  socket `$XDG_RUNTIME_DIR/vesktop-mute.sock`.

Each connected device runs three tasks:

- `communicate` reads button presses, knob turns and touches and passes them to the resolvers.
- `repaint_task` builds a frame every 0.1 s from `get_paint_configuration()` of every resolver
  and sends the parts that changed.
- `state_task` fetches external state (volume, player status, OBS scene, ...). A resolver that
  shows such state sets `state_interval` and fetches it in `async def update_state()`; the task
  calls it at most once per interval and right after an action on that resolver.

`get_paint_configuration()` runs on every frame, so it should only read state stored by
`update_state()`. Waiting on a program or service there blocks the event loop, which also delays
button presses.

## Configuration

`~/.config/ldpy.toml` lists the devices, and for each device a configuration with its pages and the
plugin action bound to every key and knob. Device configuration options handled by the driver:

| Option | Default | Meaning |
|---|---|---|
| `brightness` | not set | screen brightness sent on connect |
| `partial_repaint` | `true` | send only changed screen areas; `false` sends the whole screen on every change |
| `connection` | `{}` | extra arguments for the serial connection, such as `baudrate` |

## Configuration editor

`lppy/gui/` is a GTK 4 / libadwaita editor for `~/.config/ldpy.toml`:

```
poetry run python -m lppy.gui            # or: poetry run lppy-config (after poetry install)
poetry run python -m lppy.gui other.toml # edit another file
poetry run python -m lppy.gui --hidden   # start in the tray, e.g. from autostart
```

With `--hidden` only the tray icon appears; click it to open the window. If no tray shows the
icon within a few seconds, the window opens anyway. Starting the editor again while it runs
shows the window of the running one. For Hyprland autostart:

```
exec-once = cd ~/projects/lppy && poetry run python -m lppy.gui --hidden
```

- **Layout** shows the device: six knobs, twelve touch keys and eight round buttons. Click a
  control to choose its action, label and settings. Only actions that fit the control are
  offered (screen key, knob or button). Pages and configurations can be added and removed.
- **Settings** edits the devices (serial port and configuration), brightness, partial repaint
  and the plugin settings in `[plugins]`.
- **Save** (Ctrl+S) writes the file and keeps the previous one as `ldpy.toml.bak` on the first
  save. While lppy runs, a notification offers to restart it so it reads the new configuration.
- The header shows whether `lppy.service` (systemd user service) runs, with a switch to start
  or stop it and a button to restart it. If it is not running when the editor starts, the editor
  starts it.
- While the editor runs it has a tray icon (StatusNotifierItem, e.g. waybar or KDE). The dot on
  the icon shows the state of lppy. Left click shows or hides the window; the menu also starts,
  stops and restarts lppy. The arrow button in the header hides the window to the tray.

The file is edited with tomlkit, so comments and the layout of unchanged parts stay as they were.
The form for each action comes from the `config_fields` of its resolver class, so a new plugin
shows up in the editor by declaring its fields:

```python
class ExecSK(ScreenKey):
    config_fields = (ConfigField("cmd", "Command", help="Run by the shell when the key is touched"),)
```

`choices` gives a fixed list shown as a drop-down. For values known only at run time, a field
can give `suggestions`: a function that gets the current settings of the action and returns
`Suggestion(value, description)`s or strings. The field stays free text, and a button next to it
lists the suggestions, built again each time it opens. The PulseAudio volume knob uses it to list
the sinks, sources or streams of the chosen type:

```python
ConfigField("sink_name", "Name", suggestions=suggest_sink_names)
```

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
- `x`, `y`, `width` and `height` in `FRAMEBUFF` select the area to update, so a part of the screen
  can be sent on its own. The device shows the new pixels without a separate `DRAW` command.
- lppy sends the whole screen on the first frame and after a page change. After that it sends
  only the areas of the keys and knobs whose image changed (a key is 84×84, about 14 KB, against
  about 259 KB for the whole screen), and nothing when nothing changed. Set
  `partial_repaint = false` in the device configuration to send the whole screen on every change
  instead.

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
