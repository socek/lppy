from PIL import Image

from lppy.driver.action_resolvers import CircleKnob
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.action_resolvers import Suggestion
from lppy.driver.graphics import draw_label
from lppy.driver.graphics import draw_sparkline
from lppy.driver.plugin import LDPlugin
from lppy.plugins.sysmon.sensors import METRICS
from lppy.plugins.sysmon.sensors import get_metric
from lppy.plugins.sysmon.sensors import temperature_sensors


def suggest_sensors(values) -> list[Suggestion]:
    sensors = temperature_sensors()
    suggestions = []
    for name, path in sensors.items():
        try:
            with open(path) as file:
                suggestions.append(Suggestion(name, f"{int(file.read()) / 1000:.0f}°"))
        except (OSError, ValueError):
            suggestions.append(Suggestion(name))
    return suggestions


FIELDS = (
    ConfigField("metric", "Reading", choices=tuple(METRICS)),
    ConfigField(
        "sensor",
        "Sensor",
        optional=True,
        help="For temperature: chip/label; empty picks the CPU package",
        suggestions=suggest_sensors,
    ),
)


class MetricMixin:
    configuration: dict
    state_interval = 1.0

    @property
    def metric(self):
        return get_metric(self.configuration.get("metric", "cpu"), self.configuration.get("sensor") or None)

    async def update_state(self):
        await self.metric.sample()


class MonitorSK(MetricMixin, ScreenKey):
    """The current value with a chart of the last 40 seconds."""

    config_fields = FIELDS

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        metric = self.metric
        config["value"] = metric.format(metric.value) if metric.value is not None else "-"
        config["history"] = tuple(round(value, 1) for value in metric.history)
        return config

    def paint_image(self, image: Image.Image, conf: dict):
        assert self.configuration
        width, height = image.size
        metric = self.metric
        draw_sparkline(image, conf["history"], (0, height // 2, width - 1, height - 1), metric.maximum)
        label = self.configuration.get("name") or metric.label
        top = Image.new("RGBA", (width, height // 2 + 8), (0, 0, 0, 0))
        draw_label(top, f"{label}\n{conf['value']}", icon=None)
        image.paste(top, (0, 0), top)


class MonitorCK(MetricMixin, CircleKnob):
    config_fields = FIELDS

    def get_paint_configuration(self):
        metric = self.metric
        if metric.value is None:
            return {"draw_circle": False, "percentage": "-", "first_circle": 0, "second_circle": 0, "background": "black"}
        percent = min(100, metric.value * 100 / metric.maximum)
        return {
            "draw_circle": True,
            "percentage": metric.format(metric.value),
            "first_circle": percent,
            "second_circle": 0,
            "background": "black",
        }


class SysmonPlugin(LDPlugin):
    """CPU, memory, temperature, GPU and load of this computer."""

    name = "sysmon"

    def get_action_resolvers(self):
        return {"monitor": MonitorSK, "monitor_knob": MonitorCK}
