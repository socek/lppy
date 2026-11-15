from lppy.driver.plugin import LDPlugin
from lppy.plugins.discord.keys import DeafenButton
from lppy.plugins.discord.keys import DeafenSK
from lppy.plugins.discord.keys import MuteButton
from lppy.plugins.discord.keys import MuteSK
from lppy.plugins.discord.keys import SpeakingSK
from lppy.plugins.discord.keys import UserVolumeCK


class DiscordPlugin(LDPlugin):
    name = "discord"

    def get_action_resolvers(self):
        return {
            "mute": MuteSK,
            "deafen": DeafenSK,
            "mute_button": MuteButton,
            "deafen_button": DeafenButton,
            "speaking": SpeakingSK,
            "user_volume": UserVolumeCK,
        }
