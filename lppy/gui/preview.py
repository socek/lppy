"""Images of keys and knobs for the editor, drawn by the same code as on the device.

The editor does not fetch external state (volume, player status, ...), so a preview shows the
action as it looks before its state is known: the label, the icon and the colors that do not
depend on state.
"""

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk  # noqa: E402
from gi.repository import GLib  # noqa: E402

from lppy.driver.devices import LoupeDeckLive  # noqa: E402


class _PreviewPage:
    device = LoupeDeckLive()


def render_slot(action_type, settings, slot: str):
    """A Gdk.Texture of the slot as the device would show it, or None for buttons or on error."""
    if action_type is None or slot not in LoupeDeckLive.subdisplays:
        return None
    try:
        values = settings.unwrap() if hasattr(settings, "unwrap") else dict(settings)
        resolver = action_type.resolver()
        resolver.setUp(_PreviewPage(), slot, {"name": "", **values})
        image, _ = resolver.draw_image()
    except Exception as error:  # a plugin whose drawing needs its state, ...
        print(f"[preview of {slot}: {error!r}]")
        return None
    if image is None:
        return None
    image = image.convert("RGB")
    width, height = image.size
    return Gdk.MemoryTexture.new(
        width, height, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(image.tobytes()), width * 3
    )
