from lppy.driver.action_resolvers import ConfigField
from lppy.driver.plugin import LDPlugin
from lppy.plugins.obs.keys import BUTTONS
from lppy.plugins.obs.keys import KEYS
from lppy.plugins.obs.keys import Stats
from lppy.plugins.obs.knobs import InputVolume
from lppy.plugins.obs.knobs import SceneKnob
from lppy.plugins.obs.models import ObsClient
from lppy.plugins.obs.models import obs


class ObsPlugin(LDPlugin):
    """OBS Studio over obs-websocket (OBS: Tools, WebSocket Server Settings)."""

    name = "obs"
    settings_fields = (
        ConfigField("host", "Host", optional=True, help="Default localhost"),
        ConfigField("port", "Port", optional=True, help="Default 4455"),
        ConfigField("secret", "Password", optional=True, help="Server password from the WebSocket Server Settings"),
    )

    @classmethod
    def check_connection(cls, configuration):
        client = ObsClient(configuration.get("plugins", {}).get("obs", {}))
        try:
            version = client.call_or_raise("GetVersion")
        finally:
            client.disconnect()
        return f"OBS {version.get('obsVersion')}, obs-websocket {version.get('obsWebSocketVersion')}"

    def setUp(self, app, configuration):
        super().setUp(app, configuration)
        obs.configure(self.settings)

    def get_action_resolvers(self):
        return {
            **KEYS,
            "stats": Stats,
            **BUTTONS,
            "input_volume": InputVolume,
            "scenes": SceneKnob,
        }
