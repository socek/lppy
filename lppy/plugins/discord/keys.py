"""Discord mute and deafen keys.

They talk to the MuteControl Vencord plugin in Vesktop over its Unix socket
(`$XDG_RUNTIME_DIR/vesktop-mute.sock`). The protocol is one command per line and one JSON line
per answer: `{"mute": bool, "deaf": bool, "inVoice": bool}` or `{"error": "..."}`.
"""

import json
from asyncio import open_unix_connection
from asyncio import wait_for
from os import environ
from os import getuid
from os.path import join
from time import monotonic

from PIL import Image
from PIL import ImageDraw

from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.action_resolvers import get_font

SOCKET_PATH = join(environ.get("XDG_RUNTIME_DIR", f"/run/user/{getuid()}"), "vesktop-mute.sock")
TIMEOUT = 1
# All Discord keys share one state, so it is fetched once per this many seconds.
STATE_TTL = 0.2

COLORS = {
    "live": "#1e6b2e",
    "muted": "#a01818",
    "deafened": "#6a1b9a",
    "offline": "#444444",
}

_state_cache: tuple[float, dict | None] = (0.0, None)


async def send(command: str) -> dict | None:
    """Send a command to Vesktop and return its state, or None when it cannot be reached."""
    try:
        reader, writer = await wait_for(open_unix_connection(SOCKET_PATH), timeout=TIMEOUT)
    except (OSError, TimeoutError):
        # Vesktop is not running: not worth a log line on every state update.
        return None
    try:
        writer.write(command.encode() + b"\n")
        writer.write_eof()
        line = await wait_for(reader.readline(), timeout=TIMEOUT)
    except (OSError, TimeoutError) as error:
        print(f"[discord {command!r} failed: {error!r}]")
        return None
    finally:
        writer.close()

    try:
        state = json.loads(line)
    except json.JSONDecodeError:
        print(f"[discord {command!r}: invalid answer {line!r}]")
        return None
    if "error" in state:
        print(f"[discord {command!r}: {state['error']}]")
        return None
    return state


async def get_state() -> dict | None:
    global _state_cache
    now = monotonic()
    if _state_cache[0] > now:
        return _state_cache[1]
    state = await send("status")
    _state_cache = (now + STATE_TTL, state)
    return state


def state_name(state: dict | None) -> str:
    if state is None:
        return "offline"
    if state["deaf"]:
        return "deafened"
    return "muted" if state["mute"] else "live"


class DiscordSK(ScreenKey):
    state_interval = 0.25
    command: str
    labels: dict[str, str]

    def __init__(self):
        super().__init__()
        self.state: dict | None = None

    async def update_state(self):
        self.state = await get_state()

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        name = state_name(self.state)
        # Keep the blue touch highlight of ScreenKey.
        if config["background"] == "black":
            config["background"] = COLORS[name]
        config["status"] = self.labels[name]
        return config

    def paint_image(self, image: Image, conf: dict):
        assert self.configuration
        draw = ImageDraw.Draw(image)
        _, _, width, height = self._get_display_box()
        text = f"{self.configuration['name']}\n{conf['status']}"
        _, _, text_width, text_height = draw.textbbox((0, 0), text, font=get_font())
        draw.text(
            ((width - text_width) / 2, (height - text_height) / 2),
            text,
            font=get_font(),
            fill="white",
            align="center",
        )

    async def touch(self, x_axis: int, y_axis: int):
        global _state_cache
        await super().touch(x_axis, y_axis)
        state = await send(self.command)
        if state is not None:
            self.state = state
            _state_cache = (monotonic() + STATE_TTL, state)


class MuteSK(DiscordSK):
    command = "toggle"
    labels = {"live": "LIVE", "muted": "MUTED", "deafened": "DEAF", "offline": "(off)"}


class DeafenSK(DiscordSK):
    command = "toggle-deafen"
    labels = {"live": "ON", "muted": "ON", "deafened": "DEAF", "offline": "(off)"}

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        # Muting the mic alone does not matter for this key.
        if config["background"] == COLORS["muted"]:
            config["background"] = COLORS["live"]
        return config
