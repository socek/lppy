"""What the Home Assistant actions share: the entity state, colors and editor suggestions."""

import json
from time import monotonic

from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import Suggestion
from lppy.plugins.homeassistant.api import HomeAssistant
from lppy.plugins.homeassistant.api import read_connection_settings

TOGGLE_DOMAINS = (
    "light", "switch", "fan", "input_boolean", "automation", "scene", "script", "cover",
    "media_player", "lock", "button", "input_button", "siren", "humidifier",
)
ON_STATES = ("on", "open", "playing", "home", "unlocked")
ON_COLOR = "#c58b00"
OFF_LINE_COLOR = "#444444"
LOCKED_COLOR = "#1e6b2e"
UNLOCKED_COLOR = "#a01818"
BUTTON_OFF = "#202020"
READY_COLOR = "#0a3a6a"
# How long a knob shows the value it set before Home Assistant reports it.
PENDING_TIME = 1.5
FLASH_TIME = 1.5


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


def suggest_services(values) -> list[Suggestion]:
    url, token = read_connection_settings()
    return sorted(
        (
            Suggestion(f"{domain['domain']}.{name}", str(info.get("name") or ""))
            for domain in HomeAssistant(url, token).get_services_now()
            for name, info in domain.get("services", {}).items()
        ),
        key=lambda suggestion: suggestion.value,
    )


def entity_field(domains=None, help="Entity id, e.g. light.desk", optional=False):
    return ConfigField("entity_id", "Entity", help=help, optional=optional, suggestions=suggest_entities(domains))


def step_field(default: str, unit: str = "percent"):
    return ConfigField("step", "Step", optional=True, help=f"{unit.capitalize()} per knob step (default {default})")


def number(value, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def format_number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def parse_data(value) -> dict:
    """Service data from the configuration: a TOML table, or JSON text from the editor."""
    if not value:
        return {}
    if isinstance(value, dict):
        return dict(value)
    try:
        data = json.loads(value)
    except json.JSONDecodeError as error:
        print(f"[homeassistant: service data is not JSON: {error}]")
        return {}
    return data if isinstance(data, dict) else {}


class EntityMixin:
    """State of one entity, shared through the plugin's Home Assistant client."""

    configuration: dict
    state_interval = 1.0

    def init_entity(self):
        self.entity: dict | None = None
        self._pending: tuple[float, float | None] = (0.0, None)
        self._flash: tuple[float, str] = (0.0, "")

    @property
    def client(self) -> HomeAssistant:
        return self.plugin.client  # type: ignore[attr-defined]

    @property
    def entity_id(self) -> str:
        return str(self.configuration.get("entity_id", ""))

    @property
    def domain(self) -> str:
        return self.entity_id.split(".")[0]

    async def update_state(self):
        self.entity = await self.client.state(self.entity_id) if self.entity_id else None

    @property
    def state(self) -> str | None:
        return self.entity["state"] if self.entity else None

    @property
    def is_on(self) -> bool:
        return self.state in ON_STATES

    @property
    def attributes(self) -> dict:
        return (self.entity or {}).get("attributes", {})

    def state_text(self) -> str:
        if self.entity is None:
            return "(off)"
        return f"{self.state}{self.attributes.get('unit_of_measurement', '')}"

    def state_color(self) -> str | None:
        """The color for the state of the entity; None for black."""
        if self.entity is None:
            return OFF_LINE_COLOR
        if self.domain == "lock":
            return LOCKED_COLOR if self.state == "locked" else UNLOCKED_COLOR
        return ON_COLOR if self.is_on else None

    async def service(self, service: str, **data) -> bool:
        """Call `service` of the entity's domain on the entity."""
        return await self.client.call_service(self.domain, service, entity_id=self.entity_id, **data)

    async def toggle(self):
        if self.domain in ("scene", "script"):
            await self.service("turn_on")
        elif self.domain in ("button", "input_button"):
            await self.service("press")
        elif self.domain == "lock":
            await self.service("lock" if self.state == "unlocked" else "unlock")
        else:
            await self.client.call_service("homeassistant", "toggle", entity_id=self.entity_id)

    # A knob sets a value at once and shows it until Home Assistant reports the new state,
    # so quick turns add up instead of starting from the old state each time.

    def set_pending(self, value: float):
        self._pending = (monotonic() + PENDING_TIME, value)

    def pending_or(self, value: float | None) -> float | None:
        until, pending = self._pending
        return pending if monotonic() < until else value

    def flash(self, text: str):
        self._flash = (monotonic() + FLASH_TIME, text)

    def flash_text(self) -> str | None:
        until, text = self._flash
        return text if monotonic() < until else None
