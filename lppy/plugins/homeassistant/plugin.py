from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import CircleKnob
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.action_resolvers import Suggestion
from lppy.driver.graphics import parse_color
from lppy.driver.graphics import to_float
from lppy.driver.plugin import LDPlugin
from lppy.plugins.homeassistant.api import HomeAssistant
from lppy.plugins.homeassistant.api import connection_settings
from lppy.plugins.homeassistant.api import read_connection_settings

TOGGLE_DOMAINS = ("light", "switch", "fan", "input_boolean", "automation", "scene", "script", "cover", "media_player")
ON_STATES = ("on", "open", "playing", "home")
ON_COLOR = "#c58b00"
OFF_LINE_COLOR = "#444444"


def suggest_entities(domains: tuple[str, ...] | None = None):
    def suggest(values) -> list[Suggestion]:
        url, token = read_connection_settings()
        states = HomeAssistant(url, token).get_states_now()
        return sorted(
            (
                Suggestion(state["entity_id"], str(state.get("attributes", {}).get("friendly_name", "")))
                for state in states
                if domains is None or state["entity_id"].split(".")[0] in domains
            ),
            key=lambda suggestion: suggestion.value,
        )

    return suggest


def entity_field(domains=None, help="Entity id, e.g. light.desk"):
    return ConfigField("entity_id", "Entity", help=help, suggestions=suggest_entities(domains))


class EntityMixin:
    """State of one entity, shared through the plugin's Home Assistant client."""

    configuration: dict
    state_interval = 1.0

    def init_entity(self):
        self.entity: dict | None = None

    @property
    def client(self) -> HomeAssistant:
        return self.plugin.client  # type: ignore[attr-defined]

    @property
    def entity_id(self) -> str:
        return str(self.configuration.get("entity_id", ""))

    async def update_state(self):
        self.entity = await self.client.state(self.entity_id)

    @property
    def is_on(self) -> bool:
        return bool(self.entity) and self.entity["state"] in ON_STATES

    @property
    def attributes(self) -> dict:
        return (self.entity or {}).get("attributes", {})

    async def toggle(self):
        domain = self.entity_id.split(".")[0]
        if domain in ("scene", "script"):
            await self.client.call_service(domain, "turn_on", entity_id=self.entity_id)
        else:
            await self.client.call_service("homeassistant", "toggle", entity_id=self.entity_id)


class ToggleSK(EntityMixin, ScreenKey):
    config_fields = (entity_field(TOGGLE_DOMAINS),)

    def __init__(self):
        super().__init__()
        self.init_entity()

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        if config["background"] == "black":
            if self.entity is None:
                config["background"] = OFF_LINE_COLOR
            elif self.is_on:
                config["background"] = ON_COLOR
        config["text"] = self.entity["state"] if self.entity else "(off)"
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await self.toggle()


class StateSK(EntityMixin, ScreenKey):
    """Shows the state of any entity, such as a temperature sensor."""

    config_fields = (entity_field(help="Entity id, e.g. sensor.living_room_temperature"),)

    def __init__(self):
        super().__init__()
        self.init_entity()

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        if self.entity is None:
            config["background"] = OFF_LINE_COLOR
            config["text"] = "(off)"
        else:
            unit = self.attributes.get("unit_of_measurement", "")
            config["text"] = f"{self.entity['state']}{unit}"
        return config


class ToggleButton(EntityMixin, Button):
    config_fields = (entity_field(TOGGLE_DOMAINS),)

    def __init__(self):
        super().__init__()
        self.init_entity()

    def get_color(self):
        if self.entity is None:
            return [0, 0, 0]
        return list(parse_color(ON_COLOR if self.is_on else "#202020"))

    async def press(self):
        await self.toggle()

    async def unpress(self):
        pass


class BrightnessCK(EntityMixin, CircleKnob):
    """Dims a light: turning changes the brightness by `step` percent, pressing toggles it."""

    config_fields = (
        entity_field(("light",), help="Light entity id, e.g. light.desk"),
        ConfigField("step", "Step", optional=True, help="Percent per knob step (default 5)"),
    )

    def __init__(self):
        super().__init__()
        self.init_entity()

    def get_paint_configuration(self):
        if self.entity is None:
            return {
                "draw_circle": False,
                "percentage": "(off)",
                "first_circle": 0,
                "second_circle": 0,
                "background": "black",
                "backbox_color": "#4444",
            }
        percent = round((self.attributes.get("brightness") or 0) * 100 / 255) if self.is_on else 0
        return {
            "draw_circle": True,
            "percentage": percent,
            "first_circle": percent,
            "second_circle": 0,
            "background": "black",
        }

    async def rotate(self, right: bool):
        step = to_float(self.configuration.get("step"), 5)
        await self.client.call_service(
            "light", "turn_on", entity_id=self.entity_id, brightness_step_pct=step if right else -step
        )

    async def press(self):
        await self.toggle()


class HomeAssistantPlugin(LDPlugin):
    """Home Assistant entities. Settings: `[plugins.homeassistant]` with `url` (such as
    http://homeassistant.local:8123) and `token` (a long-lived access token)."""

    name = "homeassistant"
    settings_fields = (
        ConfigField("url", "Address", help="e.g. http://homeassistant.local:8123"),
        ConfigField("token", "Token", help="Long-lived access token (your profile in Home Assistant, Security)"),
    )

    def __init__(self):
        super().__init__()
        self.client = HomeAssistant(None, None)

    def setUp(self, app, configuration):
        super().setUp(app, configuration)
        self.client = HomeAssistant(*connection_settings(configuration))

    def get_action_resolvers(self):
        return {
            "toggle": ToggleSK,
            "state": StateSK,
            "toggle_button": ToggleButton,
            "brightness": BrightnessCK,
        }
