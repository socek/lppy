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
import socket
from time import monotonic

from PIL import ImageColor

from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import CircleKnob
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.action_resolvers import Suggestion
from lppy.driver.graphics import to_float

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
_voice_cache: tuple[float, dict | None] = (0.0, None)
VOICE_TTL = 0.15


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


async def get_voice() -> dict | None:
    """Members of your voice channel: {"inVoice", "channel", "members": [{"id", "name",
    "self", "speaking", "mute", "deaf", "volume"}]}."""
    global _voice_cache
    now = monotonic()
    if _voice_cache[0] > now:
        return _voice_cache[1]
    voice = await send("voice")
    _voice_cache = (now + VOICE_TTL, voice)
    return voice


def send_sync(command: str) -> dict:
    """`send` for the editor, which is not async; raises when Vesktop cannot be reached."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(TIMEOUT)
        sock.connect(SOCKET_PATH)
        sock.sendall(command.encode() + b"\n")
        sock.shutdown(socket.SHUT_WR)
        answer = json.loads(sock.makefile().readline())
    if "error" in answer:
        raise RuntimeError(answer["error"])
    return answer


def suggest_members(values) -> list[Suggestion]:
    voice = send_sync("voice")
    if not voice.get("inVoice"):
        raise RuntimeError("join a voice channel in Discord to list its members")
    return [
        Suggestion(member["name"], f"{member['volume']}%" if member["volume"] is not None else "you")
        for member in voice["members"]
    ]


def rgb(color: str) -> list[int]:
    return list(ImageColor.getrgb(color)[:3])


class DiscordState:
    """Mute state shared by the keys and buttons."""

    def init_discord(self):
        self.state: dict | None = None

    async def update_state(self):
        self.state = await get_state()

    async def send_command(self, command: str):
        global _state_cache
        state = await send(command)
        if state is not None:
            self.state = state
            _state_cache = (monotonic() + STATE_TTL, state)


class DiscordSK(DiscordState, ScreenKey):
    state_interval = 0.25
    command: str
    labels: dict[str, str]

    def __init__(self):
        super().__init__()
        self.init_discord()

    def color_name(self) -> str:
        return state_name(self.state)

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        # Keep the blue touch highlight of ScreenKey.
        if config["background"] == "black":
            config["background"] = COLORS[self.color_name()]
        config["text"] = self.labels[state_name(self.state)]
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.send_command(self.command)


class MuteSK(DiscordSK):
    command = "toggle"
    labels = {"live": "LIVE", "muted": "MUTED", "deafened": "DEAF", "offline": "(off)"}


class DeafenSK(DiscordSK):
    command = "toggle-deafen"
    labels = {"live": "ON", "muted": "ON", "deafened": "DEAF", "offline": "(off)"}

    def color_name(self) -> str:
        # Muting the mic alone does not matter for this key.
        name = state_name(self.state)
        return "live" if name == "muted" else name


class DiscordButton(DiscordState, Button):
    state_interval = 0.25
    command: str

    def __init__(self):
        super().__init__()
        self.init_discord()

    def color_name(self) -> str:
        return state_name(self.state)

    def get_color(self):
        name = self.color_name()
        return [0, 0, 0] if name == "offline" else rgb(COLORS[name])

    async def press(self):
        await self.send_command(self.command)

    async def unpress(self):
        pass


class MuteButton(DiscordButton):
    command = "toggle"


class DeafenButton(DiscordButton):
    command = "toggle-deafen"

    def color_name(self) -> str:
        name = state_name(self.state)
        return "live" if name == "muted" else name


class SpeakingSK(ScreenKey):
    """Who is speaking in your voice channel; green while someone speaks."""

    state_interval = 0.15
    config_fields = (
        ConfigField(
            "include_self", "Include yourself", choices=("no", "yes"), optional=True,
            help="Show yourself when you speak",
        ),
    )

    def __init__(self):
        super().__init__()
        self.voice: dict | None = None

    async def update_state(self):
        self.voice = await get_voice()

    def speakers(self) -> list[str]:
        assert self.configuration
        include_self = self.configuration.get("include_self") == "yes"
        return [
            member["name"]
            for member in (self.voice or {}).get("members", [])
            if member["speaking"] and (include_self or not member["self"])
        ]

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        speakers = self.speakers()
        if self.voice is None or not self.voice.get("inVoice"):
            config["background"] = COLORS["offline"]
            config["text"] = "(off)"
        else:
            if speakers and config["background"] == "black":
                config["background"] = COLORS["live"]
            names = [name[:11] for name in speakers[:3]] + (["..."] if len(speakers) > 3 else [])
            config["text"] = "\n".join(names) if names else "-"
        return config


class UserVolumeCK(CircleKnob):
    """The local volume of one person in your voice channel; turning changes it."""

    state_interval = 0.2
    config_fields = (
        ConfigField("user", "Person", help="Name as shown in the voice channel, or user id", suggestions=suggest_members),
        ConfigField("step", "Step", optional=True, help="Percent per knob step (default 5)"),
    )

    def __init__(self):
        super().__init__()
        self.member: dict | None = None

    async def update_state(self):
        voice = await get_voice()
        assert self.configuration
        user = str(self.configuration.get("user", ""))
        members = (voice or {}).get("members", [])
        self.member = next((m for m in members if user in (m["name"], m["id"]) and not m["self"]), None)

    def get_paint_configuration(self):
        if self.member is None or self.member["volume"] is None:
            return {
                "draw_circle": False, "percentage": "(off)", "first_circle": 0,
                "second_circle": 0, "background": "black", "backbox_color": "#4444",
            }
        volume = round(self.member["volume"])
        config = {
            "draw_circle": True,
            "percentage": volume,
            "first_circle": volume if volume <= 100 else 100,
            "second_circle": max(volume - 100, 0),
            "background": "black",
        }
        if self.member["speaking"]:
            config["backbox_color"] = COLORS["live"]
        return config

    async def rotate(self, right: bool):
        if self.member is None:
            return
        assert self.configuration
        step = to_float(self.configuration.get("step"), 5)
        answer = await send(f"volume {self.member['id']} {step if right else -step}")
        if answer is not None:
            self.member["volume"] = answer["volume"]
