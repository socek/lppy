from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.plugins.obs.models import ObsConnection


class SetScene(ScreenKey):
    state_interval = 0.5
    config_fields = (ConfigField("scene", "Scene", help="OBS scene name"),)

    def __init__(self):
        super().__init__()
        self.connected = False
        self.current_scene = None

    async def update_state(self):
        self.connected = ObsConnection.validate_connection()
        self.current_scene = ObsConnection.get_scene() if self.connected else None

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        assert self.configuration
        scene_name = self.configuration.get("scene", "")
        ObsConnection.set_scene(scene_name)


    def get_paint_configuration(self):
        conf = super().get_paint_configuration()
        assert self.configuration
        if not self.connected:
            conf["background"] = "grey"
            return conf
        if self.current_scene == self.configuration.get("scene", ""):
            conf["background"] = "green"

        return conf
