class LDPlugin:
    """A source of actions.

    `settings` is the `[plugins.<name>]` table of the configuration file. A plugin that has
    to follow something on its own (events of another program, ...) overrides `run`; the
    application runs it next to the device tasks, and it has to return soon after
    `self.app.running` turns false (at exit or on a configuration reload).
    """

    name: str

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

    @property
    def has_task(self) -> bool:
        return type(self).run is not LDPlugin.run
