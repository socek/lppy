"""Drawing helpers shared by the action resolvers: icons, labels and small charts."""

from collections.abc import Sequence
from functools import lru_cache
from glob import glob
from os import environ
from os.path import exists
from os.path import expanduser
from os.path import isfile
from os.path import join

from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont

FONT_PATH = "/usr/share/fonts/TTF/Consolas-Regular.ttf"
ICON_EXTENSIONS = (".svg", ".png")
ICON_THEMES = ("Papirus-Dark", "Papirus", "breeze-dark", "breeze", "Adwaita", "hicolor")
USER_ICON_DIR = expanduser("~/.config/lppy/icons")


@lru_cache
def get_font(size: int = 12):
    return ImageFont.truetype(FONT_PATH, size)


def _icon_dirs() -> list[str]:
    data_dirs = environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")
    roots = [expanduser("~/.local/share/icons"), expanduser("~/.icons")]
    roots += [join(data_dir, "icons") for data_dir in data_dirs]
    return [root for root in roots if exists(root)]


@lru_cache(maxsize=256)
def find_icon(name: str) -> str | None:
    """Path of an icon given as a file path, a file in ~/.config/lppy/icons or a theme icon name.

    Theme icons are looked up in common themes, preferring scalable (SVG) and then the largest
    PNG.
    """
    path = expanduser(name)
    if isfile(path):
        return path
    for extension in ("",) + ICON_EXTENSIONS:
        candidate = join(USER_ICON_DIR, name + extension)
        if isfile(candidate):
            return candidate
    for root in _icon_dirs():
        for theme in ICON_THEMES:
            base = join(root, theme)
            if not exists(base):
                continue
            svgs = glob(join(base, "**", f"{name}.svg"), recursive=True)
            if svgs:
                return sorted(svgs, key=lambda found: ("scalable" not in found, found))[0]
            pngs = glob(join(base, "**", f"{name}.png"), recursive=True)
            if pngs:
                return max(pngs, key=_png_size)
    pixmap = f"/usr/share/pixmaps/{name}.png"
    return pixmap if isfile(pixmap) else None


def _png_size(path: str) -> int:
    for part in path.split("/"):
        size = part.split("x")[0].split("@")[0]
        if size.isdigit():
            return int(size)
    return 0


def _render_svg(path: str, size: int) -> Image.Image:
    import cairo
    import gi

    gi.require_version("Rsvg", "2.0")
    from gi.repository import Rsvg

    handle = Rsvg.Handle.new_from_file(path)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    context = cairo.Context(surface)
    viewport = Rsvg.Rectangle()
    viewport.x, viewport.y, viewport.width, viewport.height = 0, 0, size, size
    handle.render_document(context, viewport)
    surface.flush()
    # cairo keeps premultiplied BGRA in native (little endian) order.
    image = Image.frombuffer("RGBA", (size, size), bytes(surface.get_data()), "raw", "BGRa", 0, 1)
    return image.copy()


@lru_cache(maxsize=128)
def load_icon(name: str, size: int, color: str | None = None) -> Image.Image | None:
    """The icon as an RGBA image of `size`×`size`, or None when it cannot be found or read.

    Symbolic icons (`*-symbolic`) are drawn dark for light themes, so they are recolored to
    `color` (white by default); `color` recolors any icon when given.
    """
    path = find_icon(name)
    if path is None:
        return None
    try:
        if path.endswith(".svg"):
            image = _render_svg(path, size)
        else:
            image = Image.open(path).convert("RGBA")
            image.thumbnail((size, size), Image.LANCZOS)
    except Exception as error:
        print(f"[icon {name!r} could not be read: {error}]")
        return None
    if color is None and "-symbolic" in path:
        color = "white"
    if color is not None:
        solid = Image.new("RGBA", image.size, color)
        solid.putalpha(image.getchannel("A"))
        image = solid
    return image


def draw_label(
    image: Image.Image,
    text: str,
    icon: str | None = None,
    fill: str = "white",
    font_size: int = 12,
    icon_color: str | None = None,
):
    """Draw `text` centered on `image`, with `icon` above it when given."""
    draw = ImageDraw.Draw(image)
    font = get_font(font_size)
    width, height = image.size
    text_box = draw.multiline_textbbox((0, 0), text, font=font, align="center") if text else None
    text_width = text_box[2] - text_box[0] if text_box else 0
    text_height = text_box[3] - text_box[1] if text_box else 0

    picture = None
    if icon:
        icon_size = int(min(width, height) * (0.5 if text else 0.75))
        picture = load_icon(icon, icon_size, icon_color)

    gap = 4 if picture and text else 0
    total = (picture.height if picture else 0) + gap + text_height
    top = (height - total) / 2
    if picture:
        image.paste(picture, (int((width - picture.width) / 2), int(top)), picture)
        top += picture.height + gap
    if text:
        draw.multiline_text(
            ((width - text_width) / 2 - text_box[0], top - text_box[1]),
            text,
            font=font,
            fill=fill,
            align="center",
        )


def draw_sparkline(
    image: Image.Image,
    values: Sequence[float],
    box: tuple[int, int, int, int],
    maximum: float = 100.0,
    color: str = "#3fa9f5",
    fill: str = "#163a57",
):
    """A filled chart of `values` (oldest first) inside `box` = (left, top, right, bottom)."""
    if len(values) < 2:
        return
    left, top, right, bottom = box
    draw = ImageDraw.Draw(image)
    step = (right - left) / (len(values) - 1)
    points = [
        (left + index * step, bottom - min(max(value / maximum, 0), 1) * (bottom - top))
        for index, value in enumerate(values)
    ]
    draw.polygon([(left, bottom)] + points + [(right, bottom)], fill=fill)
    draw.line(points, fill=color, width=1)


def parse_color(value, default: str = "black") -> tuple[int, int, int]:
    """An RGB tuple from a color name, "#rrggbb" or a list of three numbers."""
    from PIL import ImageColor

    if isinstance(value, (list, tuple)) and len(value) == 3:
        return tuple(int(part) for part in value)  # type: ignore[return-value]
    try:
        return ImageColor.getrgb(str(value))[:3]  # type: ignore[return-value]
    except (ValueError, TypeError):
        return ImageColor.getrgb(default)[:3]  # type: ignore[return-value]


def to_float(value, default: float) -> float:
    """A number from a setting, which the editor may have stored as text."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
