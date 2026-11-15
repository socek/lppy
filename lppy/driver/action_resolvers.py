from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from traceback import print_exc
from typing import Any
from typing import NamedTuple

from PIL import Image
from PIL import ImageDraw

from lppy.driver.consts import DISPLAY_IMAGE_MODE
from lppy.driver.graphics import FONT_PATH  # noqa: F401  (kept for plugins importing it here)
from lppy.driver.graphics import draw_label
from lppy.driver.graphics import get_font


class NothingToPaint(Exception): pass


class Suggestion(NamedTuple):
    """A value offered for a `ConfigField`, with an optional description shown next to it."""

    value: str
    description: str = ""


@dataclass(frozen=True)
class ConfigField:
    """A setting of an action resolver, besides `name`, `plugin` and `type`.

    The configuration editor (lppy.gui) builds its form from these.

    `choices` is a fixed list: the editor shows a drop-down and nothing else can be chosen.
    `suggestions` is for values that exist only at run time, such as the PulseAudio sinks: the
    field stays free text, and the editor lists what the function returns next to it. The
    function gets the current settings of the action (so it can depend on another field) and
    returns `Suggestion`s or plain strings. The editor calls it each time the list is opened,
    so it should be quick; an exception is shown in the list instead of the values.
    """

    key: str
    label: str
    choices: tuple[str, ...] | None = None
    optional: bool = False
    help: str = ""
    suggestions: Callable[[Mapping[str, Any]], Iterable[Suggestion | str]] | None = None
    # For a field holding several values (e.g. "a, b"): choosing a suggestion adds it with
    # this separator instead of replacing the text.
    separator: str | None = None

    def get_suggestions(self, values: Mapping[str, Any]) -> list[Suggestion]:
        """The suggestions for `values`, without duplicates, in the order the function gave."""
        if self.suggestions is None:
            return []
        result: dict[str, Suggestion] = {}
        for item in self.suggestions(values):
            suggestion = Suggestion(item) if isinstance(item, str) else Suggestion(*item)
            result.setdefault(suggestion.value, suggestion)
        return list(result.values())


ICON_FIELD = ConfigField(
    "icon",
    "Icon",
    optional=True,
    help="Image file, file name in ~/.config/lppy/icons or icon theme name, e.g. audio-input-microphone",
)


class ActionResolver:
    """An action bound to a control.

    A resolver that shows external state (volume, player status, ...) sets `state_interval` and
    fetches that state in `update_state`; the device's state task calls it at most once per
    `state_interval` seconds and right after any action on the resolver. Painting and button
    colors must only read the state stored there, never wait on programs or services.

    `config_fields` are the settings of this action; `common_config_fields` are settings every
    action of its kind has (such as the icon of a screen key). The editor shows both.
    """

    can_be_painted = False
    config_fields: tuple[ConfigField, ...] = ()
    common_config_fields: tuple[ConfigField, ...] = ()
    state_interval: float | None = None

    def __init__(self):
        self.page = None
        self.name: str | None = None
        self.configuration = None
        self.plugin = None  # the LDPlugin that provides this resolver, set by the page
        self._next_state_update = 0.0

    def setUp(self, page, name, configuration):
        self.page = page
        self.name = name
        self.configuration = configuration

    @property
    def settings(self) -> dict:
        """The `[plugins.<name>]` settings of the plugin of this resolver."""
        return getattr(self.plugin, "settings", None) or {}

    async def reset(self):
        pass

    async def update_state(self):
        pass

    async def refresh_state(self, now: float):
        if self.state_interval is None or now < self._next_state_update:
            return
        self._next_state_update = now + self.state_interval
        try:
            await self.update_state()
        except Exception:
            print(f"[{self.name}: state update failed]")
            print_exc()

    def invalidate_state(self):
        """Fetch the state again on the next state task tick."""
        self._next_state_update = 0.0


class Button(ActionResolver):
    """A round button with an RGB backlight.

    `get_color` is read on every frame and the device sends the color only when it changed, so
    a button can show state (fetched in `update_state`) as its color.
    """

    def get_active_color(self):
        return [0, 102, 255]

    def get_inactive_color(self):
        return [255, 102, 0]

    def get_color(self):
        assert self.page
        assert self.page.device
        assert self.name
        page_number = self.name[6:]
        if page_number == self.page.device.current_page:
            return self.get_active_color()
        else:
            return self.get_inactive_color()

    def get_index(self):
        assert self.page
        assert self.page.device
        return self.page.device.get_index(self.name)

    async def press(self):
        ic("press", self.name)

    async def unpress(self):
        ic("unpress", self.name)


class GraphicActionResolver(ActionResolver):
    """Resolver drawn on the screen.

    `get_paint_configuration` runs on every frame (every 0.1 s), so it must be cheap; see
    `ActionResolver` for fetching external state.
    """

    can_be_painted = True

    def __init__(self):
        super().__init__()
        self._old_configuration = None

    def get_paint_configuration(self):
        return {
            "background": "black",
        }

    def invalidate_image(self):
        """Paint the resolver again on the next frame, even if its configuration is the same."""
        self._old_configuration = None

    def paint_image(self, image: Image, conf: dict):
        """Draw the label (and the icon, when set); `conf["text"]` adds lines under the label."""
        assert self.configuration
        lines = [str(self.configuration.get("name", ""))]
        if conf.get("text"):
            lines.append(str(conf["text"]))
        draw_label(
            image,
            "\n".join(line for line in lines if line),
            icon=self.configuration.get("icon"),
            fill=conf.get("foreground", "white"),
        )

    def _get_display_box(self):
        assert self.page
        display = self.page.device.subdisplays.get(self.name)
        if display:
            x, y, width, height = display["x"], display["y"], display["width"], display["height"]
        else:
            x, y = 0, 0
            width, height = self.page.device.width, self.page.device.height
        return x, y, width, height

    def draw_image(self):
        conf = self.get_paint_configuration()

        x, y, width, height = self._get_display_box()
        if conf == self._old_configuration:
            return None, (x, y, x + width, y + height)

        image = Image.new(DISPLAY_IMAGE_MODE, (width, height), color=conf["background"])
        self.paint_image(image, conf)
        self._old_configuration = conf
        return image, (x, y, x + width, y + height)


class Knob(GraphicActionResolver):
    async def press(self):
        ...

    async def unpress(self):
        ...

    async def rotate(self, right: bool):
        ...


class CircleKnob(Knob):
    def get_paint_configuration(self):
        return {
            "draw_circle": True,
            "percentage": 75,
            "first_circle": 75,
            "second_circle": 50,
            "background": "black",
        }

    def paint_image(self, image: Image, conf: dict):
        assert self.configuration
        draw = ImageDraw.Draw(image)
        font = get_font()
        x, y, width, height = self._get_display_box()
        margin = 10
        stroke_width = int(width / 2) - margin
        shape_size = int(min(width, height) * 0.8)

        shape = [(margin, margin), (shape_size, shape_size)]

        if conf.get("backbox_color"):
            backbox_shape = [(0, 0), (shape_size + margin, shape_size + margin)]
            draw.rectangle(backbox_shape, fill=conf.get("backbox_color"))

        if conf["draw_circle"]:
            start = 270
            draw.arc(shape, start=0, end=360, fill="blue", width=stroke_width)
            draw.arc(
                shape,
                start=start,
                end=start + (360 * conf["first_circle"] / 100),
                fill="green",
                width=stroke_width,
            )
            if conf.get("second_circle"):
                draw.arc(
                    shape,
                    start=start,
                    end=start + (360 * conf["second_circle"] / 100),
                    fill="red",
                    width=stroke_width,
                )
        texts = [
            self.configuration["name"],
            f"{conf['percentage']}",
        ]
        if isinstance(conf["percentage"], int):
            texts[1] += "%"

        if conf.get("additional_text"):
            texts.append(conf.get("additional_text"))

        text = "\n".join(texts)
        _, _, text_width, text_height = draw.textbbox((0, 0), text, font=font)

        draw.text(
            ((width - text_width) / 2, ((height - text_height) / 2) - 15),
            text,
            font=font,
            fill="white",
            align="center",
        )

    async def touch(self, x_axis: int, y_axis: int):
        pass

    async def touch_end(self, x_axis: int, y_axis: int):
        pass


class ScreenKey(GraphicActionResolver):
    common_config_fields = (ICON_FIELD,)
    HOVER_TIMOUT = 0.1
    HOVER_FAIL_TIMEOUT = 3

    def __init__(self):
        super().__init__()
        self.last_touch = None
        self.last_touch_end = None

    def get_paint_configuration(self):
        first_touch = self.last_touch and self.last_touch_end is None
        touching = (
            self.last_touch and self.last_touch_end and self.last_touch > self.last_touch_end
        )
        cooldown = self.last_touch_end and self.last_touch_end > datetime.utcnow() - timedelta(
            seconds=self.HOVER_TIMOUT
        )

        if first_touch or touching or cooldown:
            return {
                "background": "blue",
            }
        return {
            "background": "black",
        }

    async def touch(self, x_axis: int, y_axis: int):
        self.last_touch = datetime.utcnow()

    async def touch_end(self, x_axis: int, y_axis: int):
        self.last_touch_end = datetime.utcnow()

    async def reset(self):
        self.last_touch = None
        self.last_touch_end = None
