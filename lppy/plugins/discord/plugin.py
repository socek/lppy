from lppy.driver.plugin import LDPlugin
from lppy.plugins.discord.keys import DeafenSK
from lppy.plugins.discord.keys import MuteSK


class DiscordPlugin(LDPlugin):
    name = "discord"

    def get_action_resolvers(self):
        return {
            "mute": MuteSK,
            "deafen": DeafenSK,
        }
