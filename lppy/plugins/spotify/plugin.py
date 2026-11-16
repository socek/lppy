from lppy.driver.plugin import LDPlugin
from lppy.plugins.spotify.keys import NextSK
from lppy.plugins.spotify.keys import PlayPauseSK
from lppy.plugins.spotify.keys import PreviousSK
from lppy.plugins.spotify.now_playing import NowPlayingSK
from lppy.plugins.spotify.now_playing import SeekCK


class SpotifyPlugin(LDPlugin):
    """Spotify over D-Bus: playback, the album cover and seeking."""

    name = "spotify"

    def get_action_resolvers(self):
        return {
            "play_pause": PlayPauseSK,
            "next": NextSK,
            "previous": PreviousSK,
            "now_playing": NowPlayingSK,
            "seek": SeekCK,
        }
