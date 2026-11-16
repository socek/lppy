"""OBS actions for touch keys and round buttons.

Each action is a class with its state (`read_state`) and what it does (`run`); `key` and
`button` turn it into a touch key and a round button, which show that state the same way.
"""

import re
from datetime import datetime
from os import environ
from os.path import expanduser
from os.path import isdir
from os.path import join
from time import monotonic

from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.graphics import parse_color
from lppy.plugins.obs.models import format_ms
from lppy.plugins.obs.models import format_timecode
from lppy.plugins.obs.models import obs
from lppy.plugins.obs.suggestions import suggest_filters
from lppy.plugins.obs.suggestions import suggest_hotkeys
from lppy.plugins.obs.suggestions import suggest_inputs
from lppy.plugins.obs.suggestions import suggest_media_inputs
from lppy.plugins.obs.suggestions import suggest_scene_items
from lppy.plugins.obs.suggestions import suggest_scenes
from lppy.plugins.obs.suggestions import suggest_sources

GREEN = "#1e6b2e"
RED = "#a01818"
ORANGE = "#b06a00"
BLUE = "#0a3a6a"
OFFLINE = "#444444"
# Color of a round button whose action is off (black would look like OBS is not running).
BUTTON_OFF = [30, 30, 30]
# How long a key shows the result of a one-off action ("saved", ...).
FLASH_TIME = 1.5

SCENE_FIELD = ConfigField("scene", "Scene", help="OBS scene name", suggestions=suggest_scenes)
TARGET_FIELD = ConfigField(
    "target", "Switch", choices=("program", "preview"), optional=True,
    help="preview: in studio mode, put the scene in the preview and switch with a transition key",
)


class ObsAction:
    """State and action of one OBS thing. `active` is None when it is unknown (OBS is off, no
    such source, ...); one-off actions (`stateless`) only show whether OBS is connected."""

    configuration: dict | None
    state_interval = 0.25
    on_color = GREEN
    stateless = False

    def init_obs(self):
        self.connected = False
        self.active: bool | None = None
        self.text = ""
        self._flash: tuple[float, str] = (0.0, "")

    def setting(self, key: str, default: str = "") -> str:
        return str((self.configuration or {}).get(key) or default)

    async def update_state(self):
        active, text = await self.read_state()
        self.connected = obs.is_connected
        self.active, self.text = (active, text) if self.connected else (None, "")

    async def read_state(self) -> tuple[bool | None, str]:
        """(active, text shown on the key)."""
        if self.stateless:
            await obs.query("GetVersion", ttl=1.0)  # only to know whether OBS is there
            return False, ""
        return None, ""

    async def run(self):
        pass

    def flash(self, text: str):
        self._flash = (monotonic() + FLASH_TIME, text)

    def shown_text(self) -> str:
        if not self.connected:
            return "(off)"
        until, text = self._flash
        return text if monotonic() < until else self.text

    def color(self) -> str | None:
        """Background of the key, None for black."""
        if not self.connected or (self.active is None and not self.stateless):
            return OFFLINE
        return self.on_color if self.active else None


class ObsKey(ObsAction, ScreenKey):
    def __init__(self):
        super().__init__()
        self.init_obs()

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        color = self.color()
        # Keep the blue touch highlight of ScreenKey.
        if color and config["background"] == "black":
            config["background"] = color
        if text := self.shown_text():
            config["text"] = text
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.run()


class ObsButton(ObsAction, Button):
    def __init__(self):
        super().__init__()
        self.init_obs()

    def get_color(self):
        if not self.connected:
            return [0, 0, 0]
        color = self.color()
        if color is None:
            return list(parse_color(BLUE)) if self.stateless else BUTTON_OFF
        return BUTTON_OFF if color == OFFLINE else list(parse_color(color))

    async def press(self):
        await self.run()

    async def unpress(self):
        pass


def key(action: type[ObsAction]) -> type[ObsKey]:
    return type(f"{action.__name__}SK", (action, ObsKey), {})


def button(action: type[ObsAction]) -> type[ObsButton]:
    return type(f"{action.__name__}Button", (action, ObsButton), {})


class Scene(ObsAction):
    """Switches to a scene; green when it is on air, orange when it is in the preview."""

    config_fields = (SCENE_FIELD, TARGET_FIELD)
    preview = False

    async def read_state(self):
        scene = self.setting("scene")
        program = await obs.program_scene()
        self.preview = False
        if program is None:
            return None, ""
        if program != scene and await obs.studio_mode():
            preview = await obs.value("GetCurrentPreviewScene", "currentPreviewSceneName")
            self.preview = preview == scene
        return program == scene, ""

    def color(self):
        if self.connected and self.preview and not self.active:
            return ORANGE
        return super().color()

    async def run(self):
        scene = self.setting("scene")
        if self.setting("target") == "preview" and await obs.studio_mode():
            await obs.request("SetCurrentPreviewScene", sceneName=scene)
        else:
            await obs.request("SetCurrentProgramScene", sceneName=scene)


class Transition(ObsAction):
    """Studio mode: puts the preview on air with the current transition."""

    stateless = True

    async def read_state(self):
        studio = await obs.studio_mode()
        return False, "" if studio else "studio off"

    async def run(self):
        await obs.request("TriggerStudioModeTransition")


class StudioMode(ObsAction):
    on_color = ORANGE

    async def read_state(self):
        return await obs.value("GetStudioModeEnabled", "studioModeEnabled"), ""

    async def run(self):
        if self.active is not None:
            await obs.request("SetStudioModeEnabled", studioModeEnabled=not self.active)


class Output(ObsAction):
    """An output that is started and stopped: shows how long it has been running."""

    status_request: str
    toggle_request: str
    on_color = RED

    async def read_state(self):
        status = await obs.query(self.status_request)
        if status is None:
            return None, ""
        active = bool(status.get("outputActive"))
        return active, format_timecode(status.get("outputTimecode")) if active else ""

    async def run(self):
        await obs.request(self.toggle_request)


class Record(Output):
    status_request = "GetRecordStatus"
    toggle_request = "ToggleRecord"
    paused = False

    async def read_state(self):
        active, text = await super().read_state()
        self.paused = bool(active) and bool(await obs.value(self.status_request, "outputPaused"))
        return active, f"‖ {text}" if self.paused else text

    def color(self):
        if self.connected and self.paused:
            return ORANGE
        return super().color()


class PauseRecord(ObsAction):
    """Pauses and resumes the recording; orange while paused."""

    on_color = ORANGE

    async def read_state(self):
        status = await obs.query("GetRecordStatus")
        if status is None:
            return None, ""
        if not status.get("outputActive"):
            return False, "not rec."
        return bool(status.get("outputPaused")), format_timecode(status.get("outputTimecode"))

    async def run(self):
        if self.text != "not rec.":
            await obs.request("ToggleRecordPause")


class Stream(Output):
    status_request = "GetStreamStatus"
    toggle_request = "ToggleStream"
    reconnecting = False

    async def read_state(self):
        active, text = await super().read_state()
        self.reconnecting = bool(active) and bool(await obs.value(self.status_request, "outputReconnecting"))
        return active, "reconnecting" if self.reconnecting else text

    def color(self):
        if self.connected and self.reconnecting:
            return ORANGE
        return super().color()


class ReplayBuffer(Output):
    status_request = "GetReplayBufferStatus"
    toggle_request = "ToggleReplayBuffer"

    async def read_state(self):
        status = await obs.query(self.status_request)
        return (None if status is None else bool(status.get("outputActive"))), ""


class SaveReplay(ObsAction):
    """Saves the replay buffer; grey while the buffer is off."""

    stateless = True

    async def read_state(self):
        active = await obs.value("GetReplayBufferStatus", "outputActive")
        return (None, "") if active is None else (False, "" if active else "buffer off")

    def color(self):
        if self.connected and self.text == "buffer off":
            return OFFLINE
        return super().color()

    async def run(self):
        if await obs.request("SaveReplayBuffer") is not None:
            self.flash("saved")


class VirtualCam(Output):
    status_request = "GetVirtualCamStatus"
    toggle_request = "ToggleVirtualCam"
    on_color = GREEN

    async def read_state(self):
        status = await obs.query(self.status_request)
        return (None if status is None else bool(status.get("outputActive"))), ""


class InputMute(ObsAction):
    """Mutes an audio input; red while muted."""

    config_fields = (ConfigField("input_name", "Input", help="OBS audio input name", suggestions=suggest_inputs),)
    on_color = RED

    async def read_state(self):
        muted = await obs.value("GetInputMute", "inputMuted", inputName=self.setting("input_name"))
        return muted, "MUTED" if muted else ""

    async def run(self):
        await obs.request("ToggleInputMute", inputName=self.setting("input_name"))


class SourceVisibility(ObsAction):
    """Shows and hides a source of a scene; green while visible."""

    config_fields = (
        ConfigField("source", "Source", help="Source in the scene", suggestions=suggest_scene_items),
        ConfigField(
            "scene", "Scene", optional=True, suggestions=suggest_scenes,
            help="Scene holding the source (default: the scene on air)",
        ),
    )

    def init_obs(self):
        super().init_obs()
        self._item_ids: dict[tuple[str, str], int] = {}
        self.target: tuple[str, int] | None = None

    async def item(self) -> tuple[str, int] | None:
        scene = self.setting("scene") or await obs.program_scene()
        if not scene:
            return None
        source = self.setting("source")
        if (scene, source) not in self._item_ids:
            item_id = await obs.value("GetSceneItemId", "sceneItemId", sceneName=scene, sourceName=source)
            if item_id is None:
                return None
            self._item_ids[scene, source] = item_id
        return scene, self._item_ids[scene, source]

    async def read_state(self):
        self.target = await self.item()
        if self.target is None:
            return None, ""
        scene, item_id = self.target
        enabled = await obs.value("GetSceneItemEnabled", "sceneItemEnabled", sceneName=scene, sceneItemId=item_id)
        if enabled is None:
            self._item_ids.clear()  # the source was removed or moved: look it up again
        return enabled, ""

    async def run(self):
        if self.target is not None and self.active is not None:
            scene, item_id = self.target
            await obs.request("SetSceneItemEnabled", sceneName=scene, sceneItemId=item_id, sceneItemEnabled=not self.active)


class Filter(ObsAction):
    """Turns a filter of a source on and off; green while on."""

    config_fields = (
        ConfigField("source", "Source", help="Input or scene with the filter", suggestions=suggest_sources),
        ConfigField("filter", "Filter", help="Filter name", suggestions=suggest_filters),
    )

    async def read_state(self):
        enabled = await obs.value(
            "GetSourceFilter", "filterEnabled", sourceName=self.setting("source"), filterName=self.setting("filter")
        )
        return enabled, ""

    async def run(self):
        if self.active is not None:
            await obs.request(
                "SetSourceFilterEnabled", sourceName=self.setting("source"),
                filterName=self.setting("filter"), filterEnabled=not self.active,
            )


MEDIA_ACTIONS = {
    "restart": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART",
    "stop": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_STOP",
    "next": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_NEXT",
    "previous": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_PREVIOUS",
}


class Media(ObsAction):
    """Controls a media source (video, music); green while playing, shows the position."""

    config_fields = (
        ConfigField("input_name", "Media source", help="Media or VLC source", suggestions=suggest_media_inputs),
        ConfigField("action", "Action", choices=("play_pause", *MEDIA_ACTIONS), optional=True, help="Default play_pause"),
    )

    async def read_state(self):
        status = await obs.query("GetMediaInputStatus", inputName=self.setting("input_name"))
        if status is None:
            return None, ""
        playing = status.get("mediaState") == "OBS_MEDIA_STATE_PLAYING"
        if status.get("mediaDuration"):
            return playing, f"{format_ms(status.get('mediaCursor'))}/{format_ms(status['mediaDuration'])}"
        return playing, ""

    async def run(self):
        action = self.setting("action", "play_pause")
        if action == "play_pause":
            media_action = f"OBS_WEBSOCKET_MEDIA_INPUT_ACTION_{'PAUSE' if self.active else 'PLAY'}"
        else:
            media_action = MEDIA_ACTIONS.get(action, MEDIA_ACTIONS["restart"])
        await obs.request("TriggerMediaInputAction", inputName=self.setting("input_name"), mediaAction=media_action)


class Hotkey(ObsAction):
    """Presses an OBS hotkey by its name: anything OBS can do from the keyboard."""

    stateless = True
    config_fields = (
        ConfigField("hotkey", "Hotkey", help="e.g. OBSBasic.Screenshot", suggestions=suggest_hotkeys),
    )

    async def run(self):
        await obs.request("TriggerHotkeyByName", hotkeyName=self.setting("hotkey"))


def pictures_dir() -> str:
    """XDG_PICTURES_DIR from ~/.config/user-dirs.dirs, or ~/Pictures."""
    try:
        with open(expanduser("~/.config/user-dirs.dirs")) as dirs:
            if match := re.search(r'^XDG_PICTURES_DIR="(.*)"', dirs.read(), re.MULTILINE):
                path = match.group(1).replace("$HOME", environ.get("HOME", expanduser("~")))
                if isdir(path):
                    return path
    except OSError:
        pass
    return expanduser("~/Pictures")


class Screenshot(ObsAction):
    """Saves a PNG of a source or scene (default: the scene on air)."""

    stateless = True
    config_fields = (
        ConfigField("source", "Source", optional=True, suggestions=suggest_sources, help="Default: the scene on air"),
        ConfigField("folder", "Folder", optional=True, help="Where to save (default: your pictures folder)"),
    )

    async def run(self):
        source = self.setting("source") or await obs.program_scene()
        if not source:
            return
        folder = expanduser(self.setting("folder")) or pictures_dir()
        path = join(folder, f"obs-{datetime.now():%Y-%m-%d_%H-%M-%S}.png")
        answer = await obs.request("SaveSourceScreenshot", sourceName=source, imageFormat="png", imageFilePath=path)
        if answer is not None:
            self.flash("saved")


class Stats(ObsKey):
    """CPU, frame rate and dropped frames; orange when frames were dropped since the last look."""

    state_interval = 1.0

    def init_obs(self):
        super().init_obs()
        self._dropped: int | None = None
        self.dropping = False

    async def read_state(self):
        stats = await obs.query("GetStats", ttl=0.9)
        if stats is None:
            return None, ""
        dropped = int(stats.get("outputSkippedFrames", 0)) + int(stats.get("renderSkippedFrames", 0))
        self.dropping = self._dropped is not None and dropped > self._dropped
        self._dropped = dropped
        return False, f"CPU {stats.get('cpuUsage', 0):.0f}%\n{stats.get('activeFps', 0):.0f} fps\ndrop {dropped}"

    def color(self):
        if self.connected and self.dropping:
            return ORANGE
        return super().color()


ACTIONS: dict[str, type[ObsAction]] = {
    "set_scene": Scene,
    "transition": Transition,
    "studio_mode": StudioMode,
    "record": Record,
    "pause_record": PauseRecord,
    "stream": Stream,
    "replay_buffer": ReplayBuffer,
    "save_replay": SaveReplay,
    "virtual_cam": VirtualCam,
    "input_mute": InputMute,
    "source_visibility": SourceVisibility,
    "filter": Filter,
    "media": Media,
    "hotkey": Hotkey,
    "screenshot": Screenshot,
}

KEYS = {name: key(action) for name, action in ACTIONS.items()}
BUTTONS = {f"{name}_button": button(action) for name, action in ACTIONS.items()}
SetScene = KEYS["set_scene"]  # the name of the scene key before the other actions
