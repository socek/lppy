"""Home Assistant knobs: a number of an entity that turning changes."""

from colorsys import hsv_to_rgb

from lppy.driver.action_resolvers import CircleKnob
from lppy.driver.action_resolvers import Knob
from lppy.driver.graphics import to_float
from lppy.plugins.homeassistant.common import ON_COLOR
from lppy.plugins.homeassistant.common import EntityMixin
from lppy.plugins.homeassistant.common import entity_field
from lppy.plugins.homeassistant.common import format_number
from lppy.plugins.homeassistant.common import number
from lppy.plugins.homeassistant.common import step_field

OFFLINE_CONFIGURATION = {
    "draw_circle": False,
    "percentage": "(off)",
    "first_circle": 0,
    "second_circle": 0,
    "background": "black",
    "backbox_color": "#4444",
}
MUTED_COLOR = "#a01818"


class EntityKnob(EntityMixin, CircleKnob):
    """Turning moves `value()` by `step` within `bounds()` and sends it with `set_value`;
    pressing toggles the entity."""

    default_step = 5.0
    wraps = False  # past the end, start again from the other end (hue)

    def __init__(self):
        super().__init__()
        self.init_entity()

    def value(self) -> float | None:
        return None

    def bounds(self) -> tuple[float, float]:
        return 0.0, 100.0

    def label(self, value: float) -> str:
        return f"{value:.0f}%"

    def extra_text(self) -> str | None:
        return None

    def backbox(self) -> str | None:
        return None

    def step(self) -> float:
        return to_float(self.configuration.get("step"), self.default_step)

    async def set_value(self, value: float):
        pass

    def get_paint_configuration(self):
        if self.entity is None:
            return dict(OFFLINE_CONFIGURATION)
        value = self.pending_or(self.value())
        if value is None:
            return {**OFFLINE_CONFIGURATION, "percentage": str(self.state)[:8], "backbox_color": None}
        low, high = self.bounds()
        percent = min(100.0, max(0.0, (value - low) * 100 / ((high - low) or 1)))
        config = {
            "draw_circle": True,
            "percentage": self.label(value),
            "first_circle": percent,
            "second_circle": 0,
            "background": "black",
        }
        if extra := self.extra_text():
            config["additional_text"] = extra
        if backbox := self.backbox():
            config["backbox_color"] = backbox
        return config

    async def rotate(self, right: bool):
        value = self.pending_or(self.value())
        if value is None:
            return
        low, high = self.bounds()
        new = value + (self.step() if right else -self.step())
        if self.wraps:
            new = low + (new - low) % (high - low)
        else:
            new = min(high, max(low, new))
        if new != value:
            self.set_pending(new)
            await self.set_value(new)

    async def press(self):
        await self.toggle()


class BrightnessCK(EntityKnob):
    """Dims a light: turning changes the brightness, pressing toggles it."""

    config_fields = (entity_field(("light",), help="Light entity id, e.g. light.desk"), step_field("5"))

    def value(self):
        if not self.is_on:
            return 0.0
        return (self.attributes.get("brightness") or 0) * 100 / 255

    async def set_value(self, value):
        if value <= 0:
            await self.service("turn_off")
        else:
            await self.service("turn_on", brightness_pct=round(value))


class ColorTempCK(EntityKnob):
    """White color temperature of a light, in kelvin."""

    config_fields = (entity_field(("light",), help="Light entity id, e.g. light.desk"), step_field("100", "kelvin"))
    default_step = 100.0

    def value(self):
        return number(self.attributes.get("color_temp_kelvin")) if self.is_on else None

    def bounds(self):
        return (
            to_float(self.attributes.get("min_color_temp_kelvin"), 2000),
            to_float(self.attributes.get("max_color_temp_kelvin"), 6500),
        )

    def label(self, value):
        return f"{value:.0f}K"

    async def set_value(self, value):
        await self.service("turn_on", color_temp_kelvin=round(value))


class HueCK(EntityKnob):
    """Color of a light: turning goes around the color wheel, shown behind the knob."""

    config_fields = (entity_field(("light",), help="Light entity id, e.g. light.desk"), step_field("10", "degrees"))
    default_step = 10.0
    wraps = True

    def value(self):
        hs = self.attributes.get("hs_color") if self.is_on else None
        return number(hs[0]) if hs else (0.0 if self.is_on else None)

    def saturation(self) -> float:
        hs = self.attributes.get("hs_color")
        return number(hs[1], 100) if hs else 100.0  # type: ignore[return-value]

    def bounds(self):
        return 0.0, 360.0

    def label(self, value):
        return f"{value:.0f}°"

    def backbox(self):
        value = self.pending_or(self.value())
        if value is None:
            return None
        red, green, blue = hsv_to_rgb(value / 360, max(self.saturation(), 30) / 100, 0.6)
        return f"#{int(red * 255):02x}{int(green * 255):02x}{int(blue * 255):02x}"

    async def set_value(self, value):
        await self.service("turn_on", hs_color=[round(value), round(self.saturation() or 100)])


class CoverPositionCK(EntityKnob):
    """Position of blinds or a cover; pressing opens or closes it."""

    config_fields = (entity_field(("cover",), help="Cover entity id, e.g. cover.bedroom_blinds"), step_field("10"))
    default_step = 10.0

    def value(self):
        return number(self.attributes.get("current_position"))

    def extra_text(self):
        return str(self.state) if self.state in ("opening", "closing") else None

    async def set_value(self, value):
        await self.service("set_cover_position", position=round(value))


class ClimateCK(EntityKnob):
    """Target temperature of a thermostat, with the current one; pressing turns it on and off."""

    config_fields = (
        entity_field(("climate",), help="Climate entity id, e.g. climate.living_room"),
        step_field("the thermostat's step, or 0.5", "degrees"),
    )

    def value(self):
        return number(self.attributes.get("temperature"))

    def step(self):
        return to_float(self.configuration.get("step"), to_float(self.attributes.get("target_temp_step"), 0.5))

    def bounds(self):
        return to_float(self.attributes.get("min_temp"), 7), to_float(self.attributes.get("max_temp"), 35)

    def label(self, value):
        return f"{format_number(value)}°"

    def extra_text(self):
        if self.state == "off":
            return "off"
        current = number(self.attributes.get("current_temperature"))
        return f"now {format_number(current)}°" if current is not None else None

    def backbox(self):
        action = self.attributes.get("hvac_action")
        if action == "heating":
            return ON_COLOR
        if action == "cooling":
            return "#1f5f9e"
        return None

    async def set_value(self, value):
        await self.service("set_temperature", temperature=value)

    async def press(self):
        await self.service("turn_on" if self.state == "off" else "turn_off")


class MediaVolumeCK(EntityKnob):
    """Volume of a media player; pressing mutes it."""

    config_fields = (entity_field(("media_player",), help="e.g. media_player.living_room"), step_field("5"))

    def value(self):
        level = number(self.attributes.get("volume_level"))
        return None if level is None else level * 100

    def backbox(self):
        return MUTED_COLOR if self.attributes.get("is_volume_muted") else None

    def extra_text(self):
        return "MUTED" if self.attributes.get("is_volume_muted") else None

    async def set_value(self, value):
        await self.service("volume_set", volume_level=round(value / 100, 2))

    async def press(self):
        await self.service("volume_mute", is_volume_muted=not self.attributes.get("is_volume_muted", False))


class FanSpeedCK(EntityKnob):
    """Speed of a fan in percent; pressing toggles it."""

    config_fields = (entity_field(("fan",), help="Fan entity id, e.g. fan.bedroom"), step_field("the fan's step"))

    def value(self):
        return number(self.attributes.get("percentage"), 0.0 if self.entity else None)

    def step(self):
        return to_float(self.configuration.get("step"), to_float(self.attributes.get("percentage_step"), 10))

    async def set_value(self, value):
        await self.service("set_percentage", percentage=round(value))


class NumberCK(EntityKnob):
    """An input_number or number entity, within its minimum and maximum."""

    config_fields = (
        entity_field(("input_number", "number"), help="e.g. input_number.target_humidity"),
        step_field("the entity's step", "units"),
    )

    def value(self):
        return number(self.state)

    def step(self):
        return to_float(self.configuration.get("step"), to_float(self.attributes.get("step"), 1))

    def bounds(self):
        return to_float(self.attributes.get("min"), 0), to_float(self.attributes.get("max"), 100)

    def label(self, value):
        return f"{format_number(value)}{self.attributes.get('unit_of_measurement', '')}"

    async def set_value(self, value):
        await self.service("set_value", value=value)

    async def press(self):
        pass


class SelectCK(EntityMixin, Knob):
    """Turning goes through the options of an input_select or select."""

    config_fields = (entity_field(("input_select", "select"), help="e.g. input_select.house_mode"),)

    def __init__(self):
        super().__init__()
        self.init_entity()

    def get_paint_configuration(self):
        if self.entity is None:
            return {"background": "#444444", "text": "(off)"}
        # The knob display is only 60 pixels wide.
        return {"background": "black", "text": str(self.state).replace(" ", "\n")}

    async def rotate(self, right: bool):
        if self.entity is not None:
            await self.service("select_next" if right else "select_previous", cycle=True)

    async def touch(self, x_axis: int, y_axis: int):
        pass

    async def touch_end(self, x_axis: int, y_axis: int):
        pass
