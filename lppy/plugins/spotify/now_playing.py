"""Now playing in Spotify: the album cover on a key and a knob that seeks."""

from asyncio import to_thread
from io import BytesIO
from urllib.request import urlopen

from gi.repository import GLib
from PIL import Image
from PIL import ImageDraw

from lppy.driver.action_resolvers import CircleKnob
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.graphics import get_font
from lppy.driver.graphics import to_float
from lppy.plugins.spotify.keys import call_spotify
from lppy.plugins.spotify.keys import forget_spotify
from lppy.plugins.spotify.keys import get_spotify

ART_TIMEOUT = 5
_covers: dict[str, Image.Image | None] = {}


async def get_cover(url: str) -> Image.Image | None:
    """The album cover, downloaded once per URL (None when it cannot be downloaded)."""
    if url in _covers:
        return _covers[url]

    def download():
        with urlopen(url, timeout=ART_TIMEOUT) as response:
            return Image.open(BytesIO(response.read())).convert("RGB")

    try:
        cover = await to_thread(download)
    except Exception as error:
        print(f"[spotify cover {url!r}: {error}]")
        cover = None
    if len(_covers) > 32:
        _covers.clear()
    _covers[url] = cover
    return cover


def read_player() -> dict | None:
    """Status, metadata and position of Spotify, or None when it is not running."""
    spotify = get_spotify()
    if spotify is None:
        return None
    try:
        metadata = dict(spotify.Metadata)
        return {
            "status": spotify.PlaybackStatus,
            "title": str(metadata.get("xesam:title", "")),
            "artist": ", ".join(metadata.get("xesam:artist", []) or []),
            "art_url": str(metadata.get("mpris:artUrl", "")),
            "length": int(metadata.get("mpris:length", 0) or 0),
            "position": int(spotify.Position or 0),
        }
    except GLib.GError:
        forget_spotify()
        return None


def format_time(microseconds: int) -> str:
    seconds = max(microseconds, 0) // 1_000_000
    return f"{seconds // 60}:{seconds % 60:02d}"


class NowPlayingSK(ScreenKey):
    """The album cover with the title; touching it plays or pauses."""

    state_interval = 1.0

    def __init__(self):
        super().__init__()
        self.player: dict | None = None
        self.cover: Image.Image | None = None

    async def update_state(self):
        self.player = read_player()
        url = self.player["art_url"] if self.player else ""
        self.cover = await get_cover(url) if url else None

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        config["cover"] = id(self.cover) if self.cover else None
        if self.player is None:
            config["background"] = "#444444"
            config["text"] = "(off)"
        else:
            config["title"] = self.player["title"]
            config["paused"] = self.player["status"] != "Playing"
        return config

    def paint_image(self, image: Image.Image, conf: dict):
        if self.player is None or self.cover is None:
            super().paint_image(image, conf)
            return
        width, height = image.size
        image.paste(self.cover.resize((width, height), Image.LANCZOS))
        draw = ImageDraw.Draw(image)
        font = get_font(11)
        title = conf.get("title", "")[:12]
        draw.rectangle((0, height - 16, width, height), fill="black")
        draw.text((3, height - 15), title, font=font, fill="white")
        if conf.get("paused"):
            draw.rectangle((width - 18, 4, width - 13, 18), fill="white")
            draw.rectangle((width - 9, 4, width - 4, 18), fill="white")

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        call_spotify("PlayPause")


class SeekCK(CircleKnob):
    """Shows how far the song has played; turning seeks, pressing plays or pauses."""

    state_interval = 0.5
    config_fields = (ConfigField("step", "Step", optional=True, help="Seconds per knob step (default 5)"),)

    def __init__(self):
        super().__init__()
        self.player: dict | None = None

    async def update_state(self):
        self.player = read_player()

    def get_paint_configuration(self):
        if not self.player or not self.player["length"]:
            return {
                "draw_circle": False,
                "percentage": "(off)",
                "first_circle": 0,
                "second_circle": 0,
                "background": "black",
                "backbox_color": "#4444",
            }
        percent = min(100, int(self.player["position"] * 100 / self.player["length"]))
        return {
            "draw_circle": True,
            "percentage": format_time(self.player["position"]),
            "first_circle": percent,
            "second_circle": 0,
            "background": "black",
        }

    async def rotate(self, right: bool):
        assert self.configuration
        step = to_float(self.configuration.get("step"), 5) * 1_000_000
        spotify = get_spotify()
        if spotify is None:
            return
        try:
            spotify.Seek(int(step if right else -step))
        except GLib.GError:
            forget_spotify()

    async def press(self):
        call_spotify("PlayPause")
