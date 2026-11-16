def plugin_enabled(configuration: dict, name: str) -> bool:
    """Whether `[plugins.<name>] enabled` is not false (plugins are on unless turned off)."""
    return configuration.get("plugins", {}).get(name, {}).get("enabled", True) is not False


class LDPlugin:
    """A source of actions.

    `settings` is the `[plugins.<name>]` table of the configuration file. A plugin that has
    to follow something on its own (events of another program, ...) overrides `run`; the
    application runs it next to the device tasks, and it has to return soon after
    `self.app.running` turns false (at exit or on a configuration reload).
    """

    name: str
    # Settings of `[plugins.<name>]` shown by the editor.
    settings_fields: tuple = ()

    def __init__(self):
        self.app = None
        self.configuration = {}
        self.settings = {}

    def setUp(self, app, configuration):
        self.app = app
        self.configuration = configuration.get(self.name, {})
        self.settings = configuration.get("plugins", {}).get(self.name, {})

    def get_action_resolvers(self):
        return {}

    async def run(self):
        pass

    @classmethod
    def check_connection(cls, configuration: dict) -> str:
        """For the editor's "Test" button: connect to the service of the plugin with the
        settings in `configuration` (the whole file) and describe it, or raise with the reason.
        Plugins without a service do not override it."""
        raise NotImplementedError

    @classmethod
    def can_check_connection(cls) -> bool:
        return cls.check_connection.__func__ is not LDPlugin.check_connection.__func__

    @property
    def has_task(self) -> bool:
        return type(self).run is not LDPlugin.run
