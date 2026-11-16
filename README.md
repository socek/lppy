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
- `lppy/plugins/` – actions you can bind to keys, knobs and buttons (see [Plugins](#plugins)).
- `lppy/gui/` – the configuration editor; `lppy/tests/` – tests (`poetry run pytest`).

Each connected device runs three tasks:

- `communicate` reads button presses, knob turns and touches and passes them to the resolvers.
- `repaint_task` builds a frame every 0.1 s from `get_paint_configuration()` of every resolver
  and sends the parts that changed.
- `state_task` fetches external state (volume, player status, OBS scene, ...). A resolver that
  shows such state sets `state_interval` and fetches it in `async def update_state()`; the task
  calls it at most once per interval and right after an action on that resolver. This works for
  keys, knobs and round buttons alike.

`get_paint_configuration()` runs on every frame, so it should only read state stored by
`update_state()`. Waiting on a program or service there blocks the event loop, which also delays
button presses. The same holds for `get_color()` of round buttons: the repaint task reads the
colors on every frame and sends only those that changed, so a button can show state too (red
while muted, ...).

A plugin can also run a task of its own next to the device tasks by overriding `async def run()`
(the Hyprland plugin follows Hyprland events this way); it has to return soon after
`self.app.running` turns false. A resolver reaches its plugin as `self.plugin`, and the plugin's
`[plugins.<name>]` table as `self.settings`.

## Configuration

`~/.config/ldpy.toml` lists the devices, and for each device a configuration with its pages and the
plugin action bound to every key and knob. Device configuration options handled by the driver:

| Option | Default | Meaning |
|---|---|---|
| `brightness` | not set | screen brightness sent on connect |
| `partial_repaint` | `true` | send only changed screen areas; `false` sends the whole screen on every change |
| `connection` | `{}` | extra arguments for the serial connection, such as `baudrate` |
| `vibration` | off | vibrate when a screen key with an action is touched: `short`, `medium`, `long`, `low`, `short_low`, `short_lower`, `lower`, `lowest`, `buzz` |
| `idle_timeout` | off | seconds without input before the screen dims to `idle_brightness` and the buttons go dark; the touch that wakes the device does not run an action |
| `idle_brightness` | `0` | brightness while idle |

### Actions

Every action has `plugin`, `type` and `name` (the label), and the settings of its type. Screen keys
also take `icon`: an image file (PNG or SVG), a file in `~/.config/lppy/icons`, or an icon theme
name such as `audio-input-microphone` (looked up in Papirus, Breeze, Adwaita and hicolor;
`*-symbolic` icons are drawn white).

A key, knob or button can run other actions when it is held (½ s) or tapped twice:

```toml
[configs.main.pages.1.action_resolvers.key1]
name = "Mic"
plugin = "discord"
type = "mute"
hold = {plugin = "discord", type = "deafen_button"}
double_tap = {plugin = "runscript", type = "exec_button", cmd = "pavucontrol"}
```

A gesture can run a key or a button action. Controls without gestures react at once; with a
`double_tap`, a single tap waits 0.3 s to tell the two apart.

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

- **Layout** shows the device: six knobs, twelve touch keys and eight round buttons. Keys and
  knobs are drawn by the same code as on the device (before any state is known, so a volume knob
  shows "(off)"). Click a control to choose its plugin, then one of its actions, and the label,
  icon, settings and gestures. Only plugins and actions that fit the control are offered
  (screen key, knob or button); a plugin with one such action binds it at once, otherwise the
  control keeps its old action until a new one is chosen. Pages and
  configurations can be added and removed.
- The lists of actions, gestures and suggested values (scenes, entities, sinks, ...) have a
  fuzzy search: words in any order, letters in order (`lvol` finds "living_room volume"), case
  and accents ignored (`wieczor` finds "Wieczór"); descriptions are searched by whole words.
  Enter picks the first match, Down goes into the list.
- **Plugins** lists every plugin with a switch to turn it off and its settings in
  `[plugins.<name>]` (such as the OBS host and password, or the Home Assistant address and
  token): those a plugin declares in `settings_fields` are always shown, and their table is added
  to the file once a value is set. **Test** connects with the settings as they are in the editor
  (before saving) and shows the version of OBS / Home Assistant or why it failed. A plugin that
  is turned off gets `enabled = false`: lppy does not load it, its controls stay in the file but
  are left empty, and its actions are not offered in the Layout tab.
- **Settings** edits the devices (serial port and configuration), brightness, partial repaint,
  vibration and dimming.
- **Save** (Ctrl+S) writes the file and keeps the previous one as `ldpy.toml.bak` on the first
  save. While lppy runs, a notification offers to restart it so it reads the new configuration.
- The header shows whether `lppy.service` (systemd user service) runs, with a switch to start
  or stop it and a button to restart it. If it is not running when the editor starts, the editor
  starts it.
- While the editor runs it has a tray icon (StatusNotifierItem, e.g. waybar or KDE). The dot on
  the icon shows the state of lppy. Left click shows or hides the window; the menu also starts,
  stops and restarts lppy. Closing the window only hides it to the tray, keeping unsaved
  changes; the editor quits from **Quit** in the tray menu, which asks about unsaved changes
  first. Without a tray, closing the window quits.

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

A field holding several values, such as a comma separated list, sets `separator=", "`; choosing a
suggestion then adds it to the list instead of replacing the text.

## Plugins

| Plugin | Type | Control | What it does |
|---|---|---|---|
| `pulseaudio` | `volume` | knob | volume of a sink, source or stream; press mutes |
| | `mute`, `mute_button` | key, button | mute of a sink, source or stream, shown red / green |
| | `default_sink` | key | makes a sink the default output; highlighted while it is |
| | `cycle_sinks` | key | switches the default output through `sinks` (comma separated); shows the current one |
| `spotify` | `play_pause`, `next`, `previous` | key | Spotify over D-Bus (MPRIS) |
| | `now_playing` | key | album cover and title; touch plays or pauses |
| | `seek` | knob | position in the song; turning seeks by `step` seconds, press plays or pauses |
| `playerctl` | `play_pause`, `next`, `previous` | key | any MPRIS player through playerctl |
| `obs` | `set_scene` | key, button | switches to `scene`; green on air, orange in the studio mode preview; `target = "preview"` puts it in the preview |
| | `transition`, `studio_mode` | key, button | studio mode: transition the preview on air; studio mode on/off |
| | `record`, `pause_record`, `stream` | key, button | starts and stops recording and streaming (red, with the time); orange while paused or reconnecting |
| | `replay_buffer`, `save_replay`, `virtual_cam` | key, button | replay buffer on/off and saving it; virtual camera on/off |
| | `input_mute` | key, button | mutes an audio input (`input_name`) |
| | `source_visibility` | key, button | shows / hides `source` in `scene` (default: the scene on air) |
| | `filter` | key, button | turns `filter` of `source` on and off |
| | `media` | key, button | media source: `play_pause` (default), `restart`, `stop`, `next`, `previous`; shows the position |
| | `hotkey` | key, button | presses an OBS hotkey by name (`OBSBasic.Screenshot`, ...) |
| | `screenshot` | key, button | PNG of `source` (default: the scene on air) into `folder` (default: your pictures folder) |
| | `stats` | key | CPU, FPS and dropped frames; orange when new frames were dropped |
| | `input_volume` | knob | volume of an audio input (`step` percent per step); press mutes |
| | `scenes` | knob | turning picks a scene, pressing switches to it |
| `runscript` | `exec`, `exec_button` | key, button | runs `cmd`; with `state_cmd` shows its result: exit code 0 is on (`on_color`), otherwise `off_color`, the first output line is shown on keys; checked every `interval` seconds |
| `page` | `choose` | button | switches to `page` |
| `discord` | `mute`, `deafen`, `mute_button`, `deafen_button` | key, button | mute and deafen in Vesktop, with the state as color |
| | `speaking` | key | who speaks in your voice channel |
| | `user_volume` | knob | local volume of one person (`user`: name or id) |
| `hyprland` | `workspace` | key | switches to a workspace (`3`, `name:web`); highlighted while active |
| `homeassistant` | `toggle`, `toggle_button` | key, button | toggles an entity (light, switch, ...); runs scenes and scripts, presses `button`s, locks and unlocks locks (green locked, red unlocked) |
| | `state` | key | state of any entity with its unit; colored while on |
| | `service`, `service_button` | key, button | calls any `service` (`light.turn_on`, `notify.phone`, ...) with `data` (JSON or a TOML table), optionally on `entity_id` whose state it shows |
| | `cover`, `cover_button` | key, button | blinds / garage door: `toggle` (default), `open`, `close`, `stop`; shows the position |
| | `media`, `media_button` | key, button | media player: `play_pause` (default), `next`, `previous`, `mute`, `power`; shows the title |
| | `select` | key | next option of an `input_select` / `select` |
| | `chart` | key | numeric sensor with a chart of the last `hours` (default 24) from the history |
| | `brightness`, `color_temp`, `hue` | knob | light brightness, white temperature (K) and color; press toggles it |
| | `cover_position` | knob | position of a cover |
| | `climate` | knob | target temperature, with the current one; press turns the thermostat on / off |
| | `media_volume` | knob | volume of a media player; press mutes |
| | `fan_speed`, `number` | knob | fan speed in percent; value of an `input_number` / `number` |
| | `select_knob` | knob | turning goes through the options of a select |
| `sysmon` | `monitor`, `monitor_knob` | key, knob | `cpu`, `memory`, `temperature` (`sensor`), `gpu` (amdgpu or nvidia-smi) or `load`, with a chart on keys |

Plugin settings (also on the Plugins tab of the editor):

```toml
[plugins.discord]
enabled = false        # any plugin: do not load it

[plugins.homeassistant]
url = "http://homeassistant.local:8123"
token = "..."          # a long-lived access token

[plugins.obs]            # OBS: Tools, WebSocket Server Settings
host = "localhost"
port = 4455
secret = "..."         # the server password

[plugins.hyprland.auto_pages]
# window class (regular expression for the whole class) = page
"com\\.obsproject\\.Studio" = "2"
"steam_app_.*" = "3"
```

With `auto_pages` every device shows the page of the focused window, and goes back to the page it
showed before when focus moves to a window without a page (unless the page was changed by hand).

`discord` talks to the MuteControl Vencord plugin in Vesktop through its Unix socket
`$XDG_RUNTIME_DIR/vesktop-mute.sock` (commands `status`, `toggle`, `toggle-deafen`, `voice`,
`volume <user id> <change>`, ...). The Hyprland plugin finds the running instance itself, so it
also works when lppy runs as a systemd service without `HYPRLAND_INSTANCE_SIGNATURE`.

The OBS button actions are named `<action>_button` (`record_button`, `set_scene_button`, ...).
Stopping a stream by a stray touch is easy, so `stream` fits the `hold` gesture better than a tap.
OBS state is fetched once per 0.2 s for all keys together, and a request waits at most 2 s, so a
hanging OBS does not stop the deck.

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
| `0x1B` | `SET_VIBRATION` | host → device | 1 byte pattern (see `VIBRATIONS` in `devices.py`; values from other drivers, not verified on every firmware) |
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
