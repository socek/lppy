from pulsectl import Pulse

from lppy.driver.action_resolvers import CircleKnob
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import Suggestion

pulse = Pulse("ldpy")


def get_sink_input_by_name(name):
    for sink in pulse.sink_input_list():
        if sink.name == name:
            yield sink


def get_sink_by_name(name):
    for sink in pulse.sink_list():
        if sink.name == name:
            yield sink


def get_sink_by_application_name(name):
    for sink in pulse.sink_input_list():
        if sink.proplist.get("application.name") == name:
            yield sink


def get_source_by_name(name):
    for sink in pulse.source_list():
        if sink.name == name:
            yield sink


def get_stream_restore_by_name(name):
    for sink in pulse.stream_restore_list():
        if sink.name == name:
            yield sink


sink_type_translator = {
    "sink-input": get_sink_input_by_name,
    "sink": get_sink_by_name,
    "source": get_source_by_name,
    "stream-restore": get_stream_restore_by_name,
    "application": get_sink_by_application_name,
}


def _describe_stream(stream) -> str:
    application = stream.proplist.get("application.name", "")
    return f"{application}: {stream.proplist.get('media.name', '')}".strip(": ")


def suggest_sink_names(values) -> list[Suggestion]:
    """Names that exist now for the chosen `sink_type`, for the configuration editor."""
    sink_type = values.get("sink_type")
    if sink_type == "sink":
        items = [Suggestion(sink.name, sink.description) for sink in pulse.sink_list()]
    elif sink_type == "source":
        items = [Suggestion(source.name, source.description) for source in pulse.source_list()]
    elif sink_type == "sink-input":
        items = [Suggestion(stream.name, _describe_stream(stream)) for stream in pulse.sink_input_list()]
    elif sink_type == "application":
        items = [
            Suggestion(stream.proplist["application.name"], stream.proplist.get("media.name", ""))
            for stream in pulse.sink_input_list()
            if stream.proplist.get("application.name")
        ]
    elif sink_type == "stream-restore":
        items = [Suggestion(stream.name) for stream in pulse.stream_restore_list()]
    else:
        return []
    return sorted(items, key=lambda item: item.value.lower())


OFFLINE_CONFIGURATION = {
    "draw_circle": False,
    "percentage": "(off)",
    "first_circle": 0,
    "second_circle": 0,
    "background": "black",
    "backbox_color": "#4444",
}


class VolumeCK(CircleKnob):
    state_interval = 0.25
    config_fields = (
        ConfigField("sink_type", "Type", choices=tuple(sink_type_translator)),
        ConfigField(
            "sink_name",
            "Name",
            help="Sink, source or stream name; for the application type the application name",
            suggestions=suggest_sink_names,
        ),
    )

    def __init__(self):
        super().__init__()
        self._paint_configuration = OFFLINE_CONFIGURATION

    def get_sink_objects(self):
        assert self.configuration
        fun = sink_type_translator[self.configuration["sink_type"]]
        return fun(self.configuration["sink_name"])

    async def update_state(self):
        self._paint_configuration = self._read_paint_configuration()

    def get_paint_configuration(self):
        return self._paint_configuration

    def _read_paint_configuration(self):
        for sink in self.get_sink_objects():
            value = int(sink.volume.value_flat * 100)

            conf = {
                "draw_circle": True,
                "percentage": value,
                "first_circle": value if value >= 100 else value - 100,
                "second_circle": max([value - 100, 0]),
                "background": "black",
            }
            if sink.mute:
                conf["backbox_color"] = "red"
                conf["additional_text"] = "MUTED"
            return conf
        return OFFLINE_CONFIGURATION

    async def rotate(self, right: bool):
        for sink in self.get_sink_objects():
            volume = sink.volume
            if right:
                volume.value_flat += 0.05
            else:
                volume.value_flat -= 0.05
                if volume.value_flat < 0:
                    volume.value_flat = 0
            pulse.volume_set(sink, volume)

    async def press(self):
        for sink in self.get_sink_objects():
            pulse.mute(sink, not sink.mute)
