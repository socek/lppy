from gi.repository import GLib
from pydbus import SessionBus

from lppy.driver.action_resolvers import ScreenKey

_bus = None
_player = None


def get_spotify():
    """Spotify's MPRIS player interface, or None when Spotify is not running.

    The bus connection and the proxy are kept between calls, because creating them costs
    several D-Bus round trips. Call `forget_spotify` when a call on the proxy fails.
    """
    global _bus, _player
    if _player is not None:
        return _player
    try:
        if _bus is None:
            _bus = SessionBus()
        proxy = _bus.get("org.mpris.MediaPlayer2.spotify", "/org/mpris/MediaPlayer2")
        _player = proxy["org.mpris.MediaPlayer2.Player"]
    except GLib.GError:
        return None
    return _player


def forget_spotify():
    global _player
    _player = None


def call_spotify(method: str):
    spotify = get_spotify()
    if not spotify:
        return
    try:
        getattr(spotify, method)()
    except GLib.GError:
        forget_spotify()


class SpotifySK(ScreenKey):
    state_interval = 0.5
    spotify_method: str

    def __init__(self):
        super().__init__()
        self.available = False
        self.playing = False

    async def update_state(self):
        spotify = get_spotify()
        try:
            self.playing = bool(spotify) and spotify.PlaybackStatus == "Playing"
            self.available = bool(spotify)
        except GLib.GError:
            forget_spotify()
            self.available = self.playing = False

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        if not self.available:
            config["background"] = "grey"
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        call_spotify(self.spotify_method)


class PlayPauseSK(SpotifySK):
    spotify_method = "PlayPause"

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        if self.available and self.playing:
            config["background"] = "green"
        return config


class PreviousSK(SpotifySK):
    spotify_method = "Previous"


class NextSK(SpotifySK):
    spotify_method = "Next"
