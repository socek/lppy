from lppy.driver.action_resolvers import ConfigField
from lppy.driver.plugin import LDPlugin
from lppy.plugins.homeassistant.api import HomeAssistant
from lppy.plugins.homeassistant.api import HomeAssistantError
from lppy.plugins.homeassistant.api import connection_settings
from lppy.plugins.homeassistant.keys import ChartSK
from lppy.plugins.homeassistant.keys import CoverButton
from lppy.plugins.homeassistant.keys import CoverSK
from lppy.plugins.homeassistant.keys import MediaButton
from lppy.plugins.homeassistant.keys import MediaSK
from lppy.plugins.homeassistant.keys import SelectSK
from lppy.plugins.homeassistant.keys import ServiceButton
from lppy.plugins.homeassistant.keys import ServiceSK
from lppy.plugins.homeassistant.keys import StateSK
from lppy.plugins.homeassistant.keys import ToggleButton
from lppy.plugins.homeassistant.keys import ToggleSK
from lppy.plugins.homeassistant.knobs import BrightnessCK
from lppy.plugins.homeassistant.knobs import ClimateCK
from lppy.plugins.homeassistant.knobs import ColorTempCK
from lppy.plugins.homeassistant.knobs import CoverPositionCK
from lppy.plugins.homeassistant.knobs import FanSpeedCK
from lppy.plugins.homeassistant.knobs import HueCK
from lppy.plugins.homeassistant.knobs import MediaVolumeCK
from lppy.plugins.homeassistant.knobs import NumberCK
from lppy.plugins.homeassistant.knobs import SelectCK


class HomeAssistantPlugin(LDPlugin):
    """Lights, switches, covers, thermostats, media players and sensors of Home Assistant.

    Settings: `[plugins.homeassistant]` with `url` (such as http://homeassistant.local:8123)
    and `token` (a long-lived access token)."""

    name = "homeassistant"
    settings_fields = (
        ConfigField("url", "Address", help="e.g. http://homeassistant.local:8123"),
        ConfigField("token", "Token", help="Long-lived access token (your profile in Home Assistant, Security); "
            "while empty, the older plugins.rest.homeassistant auth_token is used"),
    )

    def __init__(self):
        super().__init__()
        self.client = HomeAssistant(None, None)

    @classmethod
    def check_connection(cls, configuration):
        client = HomeAssistant(*connection_settings(configuration))
        try:
            info = client._call("GET", "/api/config")
        except HomeAssistantError as error:
            if "HTTP 401" in str(error):
                raise HomeAssistantError("Home Assistant refused the token (HTTP 401)") from error
            raise
        return f"Home Assistant {info.get('version')} · {info.get('location_name')}"

    def setUp(self, app, configuration):
        super().setUp(app, configuration)
        self.client = HomeAssistant(*connection_settings(configuration))

    def get_action_resolvers(self):
        return {
            # keys
            "toggle": ToggleSK,
            "state": StateSK,
            "service": ServiceSK,
            "cover": CoverSK,
            "media": MediaSK,
            "select": SelectSK,
            "chart": ChartSK,
            # buttons
            "toggle_button": ToggleButton,
            "service_button": ServiceButton,
            "cover_button": CoverButton,
            "media_button": MediaButton,
            # knobs
            "brightness": BrightnessCK,
            "color_temp": ColorTempCK,
            "hue": HueCK,
            "cover_position": CoverPositionCK,
            "climate": ClimateCK,
            "media_volume": MediaVolumeCK,
            "fan_speed": FanSpeedCK,
            "number": NumberCK,
            "select_knob": SelectCK,
        }
