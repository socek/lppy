from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.action_resolvers import Suggestion
from lppy.plugins.pulseaudio.knobs import VolumeCK
from lppy.plugins.pulseaudio.knobs import pulse
from lppy.plugins.pulseaudio.knobs import sink_type_translator

DEFAULT_COLOR = "#1e5aa8"
MUTED_COLOR = "#a01818"
MISSING_COLOR = "#444444"


def suggest_sinks(values) -> list[Suggestion]:
    return sorted(
        (Suggestion(sink.name, sink.description) for sink in pulse.sink_list()),
        key=lambda suggestion: suggestion.value.lower(),
    )


def find_sink(name: str):
    return next((sink for sink in pulse.sink_list() if sink.name == name), None)


def short_description(sink) -> str:
    return (sink.description or sink.name)[:11]


class DefaultSinkSK(ScreenKey):
    """Makes a sink the default output; highlighted while it is the default."""

    state_interval = 0.5
    config_fields = (ConfigField("sink_name", "Output", help="Sink to make the default", suggestions=suggest_sinks),)

    def __init__(self):
        super().__init__()
        self.exists = False
        self.is_default = False

    async def update_state(self):
        assert self.configuration
        name = self.configuration.get("sink_name")
        self.exists = find_sink(name) is not None
        self.is_default = pulse.server_info().default_sink_name == name

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        if config["background"] == "black":
            if not self.exists:
                config["background"] = MISSING_COLOR
            elif self.is_default:
                config["background"] = DEFAULT_COLOR
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        assert self.configuration
        sink = find_sink(self.configuration.get("sink_name"))
        if sink is not None:
            pulse.default_set(sink)


class CycleSinksSK(ScreenKey):
    """Switches the default output to the next of the listed sinks; shows the current one."""

    state_interval = 0.5
    config_fields = (
        ConfigField(
            "sinks",
            "Outputs",
            help="Sink names separated by commas, in the order to switch through",
            suggestions=suggest_sinks,
            separator=", ",
        ),
    )

    def __init__(self):
        super().__init__()
        self.current = ""

    @property
    def sinks(self) -> list[str]:
        assert self.configuration
        return [name.strip() for name in str(self.configuration.get("sinks", "")).split(",") if name.strip()]

    async def update_state(self):
        default = pulse.server_info().default_sink_name
        sink = find_sink(default)
        self.current = short_description(sink) if sink else default

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        config["text"] = self.current
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        available = [name for name in self.sinks if find_sink(name) is not None]
        if not available:
            return
        default = pulse.server_info().default_sink_name
        index = available.index(default) + 1 if default in available else 0
        pulse.default_set(find_sink(available[index % len(available)]))


MUTE_FIELDS = VolumeCK.config_fields


class MuteMixin:
    """Mute of a sink, source or stream chosen like for the volume knob."""

    configuration: dict
    state_interval = 0.25

    def init_mute(self):
        self.muted: bool | None = None

    def objects(self):
        return list(sink_type_translator[self.configuration["sink_type"]](self.configuration["sink_name"]))

    async def update_state(self):
        objects = self.objects()
        self.muted = bool(objects[0].mute) if objects else None

    async def toggle_mute(self):
        for item in self.objects():
            pulse.mute(item, not item.mute)


class MuteSK(MuteMixin, ScreenKey):
    config_fields = MUTE_FIELDS

    def __init__(self):
        super().__init__()
        self.init_mute()

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        if config["background"] == "black":
            if self.muted is None:
                config["background"] = MISSING_COLOR
            elif self.muted:
                config["background"] = MUTED_COLOR
        config["text"] = {None: "(off)", True: "MUTED", False: "ON"}[self.muted]
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.toggle_mute()


class MuteButton(MuteMixin, Button):
    config_fields = MUTE_FIELDS

    def __init__(self):
        super().__init__()
        self.init_mute()

    def get_color(self):
        return {None: [0, 0, 0], True: [160, 24, 24], False: [30, 107, 46]}[self.muted]

    async def press(self):
        await self.toggle_mute()

    async def unpress(self):
        pass
