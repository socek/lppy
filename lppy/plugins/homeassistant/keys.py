"""Home Assistant touch keys and round buttons."""

from time import monotonic
from time import time

from PIL import Image

from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.graphics import draw_label
from lppy.driver.graphics import draw_sparkline
from lppy.driver.graphics import parse_color
from lppy.driver.graphics import to_float
from lppy.plugins.homeassistant.api import resample
from lppy.plugins.homeassistant.common import BUTTON_OFF
from lppy.plugins.homeassistant.common import OFF_LINE_COLOR
from lppy.plugins.homeassistant.common import ON_COLOR
from lppy.plugins.homeassistant.common import READY_COLOR
from lppy.plugins.homeassistant.common import TOGGLE_DOMAINS
from lppy.plugins.homeassistant.common import EntityMixin
from lppy.plugins.homeassistant.common import entity_field
from lppy.plugins.homeassistant.common import format_number
from lppy.plugins.homeassistant.common import number
from lppy.plugins.homeassistant.common import parse_data
from lppy.plugins.homeassistant.common import suggest_services


class EntityKey(EntityMixin, ScreenKey):
    """A key colored by the state of its entity, with `text()` under the name."""

    def __init__(self):
        super().__init__()
        self.init_entity()

    def color(self) -> str | None:
        return self.state_color()

    def text(self) -> str:
        return self.state_text()

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        color = self.color()
        # Keep the blue touch highlight of ScreenKey.
        if color and config["background"] == "black":
            config["background"] = color
        config["text"] = self.flash_text() or self.text()
        return config


class EntityButton(EntityMixin, Button):
    def __init__(self):
        super().__init__()
        self.init_entity()

    def color(self) -> str | None:
        return self.state_color()

    def get_color(self):
        if self.entity is None and self.entity_id:
            return [0, 0, 0]
        return list(parse_color(self.color() or BUTTON_OFF))

    async def unpress(self):
        pass


class ToggleSK(EntityKey):
    """Toggles an entity: lights, switches, ... ; scenes and scripts run, buttons are pressed,
    locks lock and unlock."""

    config_fields = (entity_field(TOGGLE_DOMAINS),)

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.toggle()


class ToggleButton(EntityButton):
    config_fields = (entity_field(TOGGLE_DOMAINS),)

    async def press(self):
        await self.toggle()


class StateSK(EntityKey):
    """Shows the state of any entity, such as a temperature sensor; colored while it is on."""

    config_fields = (entity_field(help="Entity id, e.g. sensor.living_room_temperature"),)


SERVICE_FIELDS = (
    ConfigField("service", "Service", help="domain.service, e.g. light.turn_on", suggestions=suggest_services),
    entity_field(optional=True, help="Entity the service acts on; its state is shown on the key"),
    ConfigField("data", "Data", optional=True, help='Service data as JSON, e.g. {"brightness_pct": 30}'),
)


class ServiceMixin(EntityMixin):
    """Calls any service, e.g. light.turn_on with a brightness or notify.mobile_app_phone."""

    def color(self) -> str | None:
        return self.state_color() if self.entity_id else None

    async def call(self):
        domain, _, service = str(self.configuration.get("service", "")).partition(".")
        if not service:
            print(f"[homeassistant: service {self.configuration.get('service')!r} is not domain.service]")
            return
        data = parse_data(self.configuration.get("data"))
        if self.entity_id:
            data.setdefault("entity_id", self.entity_id)
        self.flash("OK" if await self.client.call_service(domain, service, **data) else "error")


class ServiceSK(ServiceMixin, EntityKey):
    config_fields = SERVICE_FIELDS

    def text(self) -> str:
        return self.state_text() if self.entity_id else ""

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.call()


class ServiceButton(ServiceMixin, EntityButton):
    config_fields = SERVICE_FIELDS

    def get_color(self):
        if not self.entity_id:  # nothing to show: lit to show it does something
            return list(parse_color(READY_COLOR))
        return super().get_color()

    async def press(self):
        await self.call()


COVER_FIELDS = (
    entity_field(("cover",), help="Cover entity id, e.g. cover.living_room_blinds"),
    ConfigField("action", "Action", choices=("toggle", "open", "close", "stop"), optional=True, help="Default toggle"),
)


class CoverMixin(EntityMixin):
    async def move(self):
        action = self.configuration.get("action") or "toggle"
        await self.service(f"{action}_cover" if action != "toggle" else "toggle")


class CoverSK(CoverMixin, EntityKey):
    """Opens, closes or stops a cover (blinds, garage door); shows its position."""

    config_fields = COVER_FIELDS

    def text(self) -> str:
        position = self.attributes.get("current_position")
        if self.entity is not None and position is not None and self.state not in ("opening", "closing"):
            return f"{position}%"
        return self.state_text()

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.move()


class CoverButton(CoverMixin, EntityButton):
    config_fields = COVER_FIELDS

    async def press(self):
        await self.move()


MEDIA_FIELDS = (
    entity_field(("media_player",), help="Media player entity id, e.g. media_player.living_room"),
    ConfigField(
        "action", "Action", choices=("play_pause", "next", "previous", "mute", "power"),
        optional=True, help="Default play_pause",
    ),
)
MEDIA_SERVICES = {"play_pause": "media_play_pause", "next": "media_next_track", "previous": "media_previous_track"}


class MediaMixin(EntityMixin):
    async def media_action(self):
        action = self.configuration.get("action") or "play_pause"
        if action == "mute":
            await self.service("volume_mute", is_volume_muted=not self.attributes.get("is_volume_muted", False))
        elif action == "power":
            await self.service("turn_on" if self.state == "off" else "turn_off")
        else:
            await self.service(MEDIA_SERVICES.get(action, "media_play_pause"))

    def color(self) -> str | None:
        if self.configuration.get("action") == "mute" and self.entity is not None:
            return "#a01818" if self.attributes.get("is_volume_muted") else None
        return self.state_color()


class MediaSK(MediaMixin, EntityKey):
    """A media player (speaker, TV, ...): play / pause, tracks, mute or power; shows the title."""

    config_fields = MEDIA_FIELDS

    def text(self) -> str:
        if self.entity is None:
            return "(off)"
        title = self.attributes.get("media_title")
        return str(title)[:22] if title and self.state in ("playing", "paused") else str(self.state)

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.media_action()


class MediaButton(MediaMixin, EntityButton):
    config_fields = MEDIA_FIELDS

    async def press(self):
        await self.media_action()


class SelectSK(EntityKey):
    """Goes to the next option of an input_select or select; shows the current one."""

    config_fields = (entity_field(("input_select", "select"), help="e.g. input_select.house_mode"),)

    def color(self) -> str | None:
        return OFF_LINE_COLOR if self.entity is None else None

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.service("select_next", cycle=True)


class ChartSK(EntityKey):
    """A numeric sensor with a chart of the last `hours` (from the Home Assistant history)."""

    config_fields = (
        entity_field(("sensor", "input_number", "number"), help="Numeric sensor, e.g. sensor.outside_temperature"),
        ConfigField("hours", "Hours", optional=True, help="Time shown by the chart (default 24)"),
    )
    POINTS = 42
    HISTORY_INTERVAL = 300.0

    def __init__(self):
        super().__init__()
        self.history: list[tuple[float, float]] = []
        self._history_until = 0.0

    @property
    def hours(self) -> float:
        return to_float(self.configuration.get("hours"), 24)

    async def update_state(self):
        await super().update_state()
        if monotonic() >= self._history_until:
            self._history_until = monotonic() + self.HISTORY_INTERVAL
            self.history = await self.client.history(self.entity_id, self.hours)

    def chart(self) -> tuple[float, ...]:
        points = list(self.history)
        if (value := number(self.state)) is not None:
            points.append((time(), value))
        return tuple(resample(points, time() - self.hours * 3600, time(), self.POINTS))

    def color(self) -> str | None:
        return OFF_LINE_COLOR if self.entity is None else None

    def text(self) -> str:
        if (value := number(self.state)) is None:
            return self.state_text()
        return f"{format_number(value)}{self.attributes.get('unit_of_measurement', '')}"

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        config["chart"] = self.chart() if self.entity is not None else ()
        return config

    def paint_image(self, image: Image.Image, conf: dict):
        values = conf.get("chart") or ()
        width, height = image.size
        if values:
            low, high = min(values), max(values)
            draw_sparkline(
                image, [value - low for value in values], (0, height // 2, width - 1, height - 1),
                maximum=(high - low) or 1, color=ON_COLOR, fill="#4a3500",
            )
        top = Image.new("RGBA", (width, height // 2 + 8), (0, 0, 0, 0))
        draw_label(top, "\n".join(filter(None, [str(self.configuration.get("name", "")), conf.get("text", "")])))
        image.paste(top, (0, 0), top)
