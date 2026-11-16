from lppy.driver.plugin import LDPlugin
from lppy.plugins.discord.keys import DeafenButton
from lppy.plugins.discord.keys import DeafenSK
from lppy.plugins.discord.keys import MuteButton
from lppy.plugins.discord.keys import MuteSK
from lppy.plugins.discord.keys import SpeakingSK
from lppy.plugins.discord.keys import UserVolumeCK
from lppy.plugins.discord.keys import send_sync
from lppy.plugins.discord.keys import state_name


class DiscordPlugin(LDPlugin):
    """Mute, deafen and voice channel of Discord, through the MuteControl Vencord plugin in Vesktop."""

    name = "discord"

    @classmethod
    def check_connection(cls, configuration):
        try:
            state = send_sync("status")
        except OSError as error:
            raise RuntimeError(f"Vesktop with the MuteControl plugin is not running ({error})") from error
        voice = "in a voice channel" if state.get("inVoice") else "not in a voice channel"
        return f"Vesktop: {state_name(state)}, {voice}"

    def get_action_resolvers(self):
        return {
            "mute": MuteSK,
            "deafen": DeafenSK,
            "mute_button": MuteButton,
            "deafen_button": DeafenButton,
            "speaking": SpeakingSK,
            "user_volume": UserVolumeCK,
        }
