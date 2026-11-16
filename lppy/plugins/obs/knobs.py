from time import monotonic

from lppy.driver.action_resolvers import CircleKnob
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import Knob
from lppy.driver.graphics import to_float
from lppy.plugins.obs.converter import log_db_to_def
from lppy.plugins.obs.converter import log_def_to_db
from lppy.plugins.obs.keys import GREEN
from lppy.plugins.obs.keys import ORANGE
from lppy.plugins.obs.keys import TARGET_FIELD
from lppy.plugins.obs.models import obs
from lppy.plugins.obs.suggestions import suggest_inputs

OFFLINE_CONFIGURATION = {
    "draw_circle": False,
    "percentage": "(off)",
    "first_circle": 0,
    "second_circle": 0,
    "background": "black",
    "backbox_color": "#4444",
}


class InputVolume(CircleKnob):
    """Volume of an audio input: turning changes it, pressing mutes it."""

    state_interval = 0.25
    config_fields = (
        ConfigField("input_name", "Input", help="OBS audio input name", suggestions=suggest_inputs),
        ConfigField("step", "Step", optional=True, help="Percent of the fader per knob step (default 3)"),
    )

    def __init__(self):
        super().__init__()
        self.volume: float | None = None
        self.muted = False

    @property
    def input_name(self) -> str:
        assert self.configuration
        return str(self.configuration.get("input_name", ""))

    async def update_state(self):
        volume = await obs.query("GetInputVolume", inputName=self.input_name)
        self.volume = None if volume is None else log_db_to_def(volume["inputVolumeDb"])
        self.muted = bool(await obs.value("GetInputMute", "inputMuted", inputName=self.input_name))

    def get_paint_configuration(self):
        if self.volume is None:
            return dict(OFFLINE_CONFIGURATION)
        volume = round(self.volume)
        if self.muted:
            return {**OFFLINE_CONFIGURATION, "percentage": volume, "backbox_color": "red", "additional_text": "MUTED"}
        return {
            "draw_circle": True,
            "percentage": volume,
            "first_circle": volume,
            "second_circle": 0,
            "background": "black",
        }

    async def rotate(self, right: bool):
        if self.volume is None:
            return
        assert self.configuration
        step = to_float(self.configuration.get("step"), 3)
        self.volume = max(0.0, min(100.0, self.volume + (step if right else -step)))
        await obs.request("SetInputVolume", inputName=self.input_name, inputVolumeDb=log_def_to_db(self.volume))

    async def press(self):
        await obs.request("ToggleInputMute", inputName=self.input_name)


class SceneKnob(Knob):
    """Turning picks a scene, pressing switches to it. Green when the picked scene is on air,
    orange when it is in the preview; after a while it shows the scene on air again."""

    state_interval = 0.25
    config_fields = (TARGET_FIELD,)
    PICK_TIMEOUT = 5.0

    def __init__(self):
        super().__init__()
        self.scenes: list[str] = []
        self.program: str | None = None
        self.preview: str | None = None
        self.picked: str | None = None
        self.picked_until = 0.0

    async def update_state(self):
        scenes = await obs.value("GetSceneList", "scenes")
        # OBS lists the scenes from the bottom of its Scenes dock up.
        self.scenes = [scene["sceneName"] for scene in reversed(scenes or [])]
        self.program = await obs.program_scene()
        self.preview = None
        if self.program and await obs.studio_mode():
            self.preview = await obs.value("GetCurrentPreviewScene", "currentPreviewSceneName")

    @property
    def shown(self) -> str | None:
        if self.picked in self.scenes and monotonic() < self.picked_until:
            return self.picked
        return self.program

    def get_paint_configuration(self):
        shown = self.shown
        if not self.scenes or shown is None:
            return {"background": "black", "text": "(off)"}
        background = "black"
        if shown == self.program:
            background = GREEN
        elif shown == self.preview:
            background = ORANGE
        # Split long names: the knob display is only 60 pixels wide.
        return {"background": background, "text": shown.replace(" ", "\n")}

    async def rotate(self, right: bool):
        if not self.scenes:
            return
        current = self.shown
        index = self.scenes.index(current) if current in self.scenes else 0
        self.picked = self.scenes[(index + (1 if right else -1)) % len(self.scenes)]
        self.picked_until = monotonic() + self.PICK_TIMEOUT

    async def press(self):
        scene = self.shown
        if not scene:
            return
        assert self.configuration
        if self.configuration.get("target") == "preview" and await obs.studio_mode():
            await obs.request("SetCurrentPreviewScene", sceneName=scene)
        else:
            await obs.request("SetCurrentProgramScene", sceneName=scene)
        self.picked_until = 0.0

    async def touch(self, x_axis: int, y_axis: int):
        pass

    async def touch_end(self, x_axis: int, y_axis: int):
        pass
