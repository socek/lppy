from asyncio import IncompleteReadError
from asyncio import StreamReader
from asyncio import StreamWriter
from asyncio import sleep
from asyncio import wait_for
from os.path import exists
from struct import pack
from struct import unpack
from time import monotonic

from PIL import Image
from serial.serialutil import SerialException
from serial_asyncio import open_serial_connection

from lppy.driver.action_resolvers import NothingToPaint
from lppy.driver.consts import DISPLAY_IMAGE_MODE
from lppy.driver.consts import Commands
from lppy.driver.page import Page

HANDSHAKE = b"""GET /index.html
HTTP/1.1
Connection: Upgrade
Upgrade: websocket
Sec-WebSocket-Key: xaxiscelo

"""

# Vibration patterns of SET_VIBRATION, as used by other Loupedeck drivers (not verified on all
# firmware versions).
VIBRATIONS = {
    "short": 0x01,
    "medium": 0x0A,
    "long": 0x0F,
    "low": 0x31,
    "short_low": 0x32,
    "short_lower": 0x33,
    "lower": 0x40,
    "lowest": 0x41,
    "buzz": 0x70,
}

# Events that wake the device from idle; the wake-up press itself does not reach the actions.
WAKE_RELEASE = {
    Commands.TOUCH: Commands.TOUCH_END,
    Commands.BUTTON_PRESS: Commands.BUTTON_PRESS,
}

HANDSHAKE_RESPONSE = b"""HTTP/1.1 101 Switching Protocols\r
Upgrade: websocket\r
Connection: Upgrade\r
Sec-WebSocket-Accept: EqLgCGt60oQVT7QwxrLOg5p16PA=\r
\r
"""


DEFAULT_BRIGHTNESS = 10
# The device drops frames sent right after the handshake, so the whole screen is painted again
# this many seconds after connecting.
RESYNC_DELAY = 1.5


class LPDevice:
    timeout = 1
    retries = 2
    state = True
    display_mode = None
    subdisplays = {}
    button_indexes = {}
    buttons: list[str] = []
    width: int
    height: int
    display_id: bytes
    conn_configuration: dict | None

    @property
    def name(self):
        assert self.url
        return self.url

    def __init__(self):
        self.application = None
        self.configuration = None
        self.conn_configuration = None
        self.reader: StreamReader | None = None
        self.writer: StreamWriter | None = None
        self.transaction_id = 0
        self.handlers = {
            Commands.BUTTON_PRESS: self.handle_button_press,
            Commands.KNOB_ROTATE: self.handle_knob_rotate,
            Commands.TOUCH: self.handle_touch,
            Commands.TOUCH_END: self.handle_touch_end,
            Commands.FRAMEBUFF: self._ignore_command,  # TODO: make response command validator
        }
        self.screen = self._new_image()
        self._painted_page: str | None = None
        self._resync_at: float | None = None
        self._index_by_name = {name: index for index, name in self.button_indexes.items()}
        self.partial_repaint = True
        self.pages = {}
        self.current_page = "1"
        self.url: str | None = None
        self.vibration: int | None = None
        self.idle_timeout: float | None = None
        self.idle_brightness = 0
        self.idle = False
        self.last_input = monotonic()
        self._swallow_until: Commands | None = None
        self._button_colors: dict[str, list[int]] = {}

    def setUp(self, application, configuration: dict, url: str):
        self.url = url
        self.application = application
        self.configuration = configuration
        self.conn_configuration = {**self.configuration.get("connection", {})}
        self.partial_repaint = self.configuration.get("partial_repaint", True)
        vibration = self.configuration.get("vibration", False)
        self.vibration = VIBRATIONS.get(vibration) if isinstance(vibration, str) else None
        self.idle_timeout = self.configuration.get("idle_timeout") or None
        self.idle_brightness = self.configuration.get("idle_brightness", 0)
        for key, page_config in self.configuration["pages"].items():
            page = Page()
            page.setUp(self, page_config)
            self.pages[key] = page

    def connection_exists(self):
        return self.url and exists(self.url)

    def _new_image(self):
        return Image.new(DISPLAY_IMAGE_MODE, (self.width, self.height), "black")

    async def repaint_buffer(self):
        page = self.pages[self.current_page]
        full_repaint = self.current_page != self._painted_page
        if self._resync_at is not None and monotonic() >= self._resync_at:
            self._resync_at = None
            full_repaint = True
        if full_repaint:
            # Another page was on the screen: start from black and paint every resolver.
            self._painted_page = self.current_page
            self.screen = self._new_image()
            for resolver in page.get_all_graphic_resolvers():
                resolver.invalidate_image()

        changed_boxes = []
        for resolver in page.get_all_graphic_resolvers():
            image, box = resolver.draw_image()
            if image:
                self.screen.paste(image, box)
                changed_boxes.append(box)

        if full_repaint or (changed_boxes and not self.partial_repaint):
            await self.paint_image(self.screen)
            return
        for left, top, right, bottom in changed_boxes:
            await self.paint_image(self.screen.crop((left, top, right, bottom)), left, top)

    async def paint_image(self, image, x: int = 0, y: int = 0):
        """Send `image` to the screen with its top left corner at (x, y)."""
        width, height = image.size
        imageBuff = image.convert(self.display_mode).tobytes()
        pixelCount = width * height * 2
        if len(imageBuff) != pixelCount:
            raise RuntimeError(f"Expected buffer length of {pixelCount}, got {len(imageBuff)}!")

        header = pack("!HHHH", x, y, width, height)
        await self.write_command(
            Commands.FRAMEBUFF, bytearray(self.display_id + header + imageBuff)
        )

    async def connect(self) -> bool:
        assert self.configuration
        for _ in range(self.retries):  # trie for 2 times
            try:
                self.reader, self.writer = await wait_for(
                    open_serial_connection(url=self.url, **self.conn_configuration),
                    timeout=self.timeout,
                )
                self.writer.write(HANDSHAKE)
                await wait_for(self.writer.drain(), timeout=self.timeout)
                # read() may return only a part of the answer; wait for all of it
                response = await wait_for(
                    self.reader.readexactly(len(HANDSHAKE_RESPONSE)), timeout=self.timeout
                )
                if response != HANDSHAKE_RESPONSE:
                    print("Unexpected handshake response, trying again...")
                    self._close()
                    continue
                # Nothing is on the screen yet, whatever was painted before.
                self._painted_page = None
                self._resync_at = monotonic() + RESYNC_DELAY
                return True
            except (TimeoutError, IncompleteReadError):
                print("Connection not responding, trying again...")
                self._close()
            except SerialException:
                print(f"Filename does not exists {self.url}")
                self.state = False
                return False
        self.state = False
        return False

    def _close(self):
        """Drop a half opened connection so that the next try starts clean."""
        if self.writer:
            self.writer.close()
        self.reader = self.writer = None

    async def send_configuration(self):
        assert self.configuration
        # Always sent: lppy sets brightness 0 on exit and the device keeps it until told otherwise.
        await self.set_brightness(self.configuration.get("brightness", DEFAULT_BRIGHTNESS))
        self._button_colors = {}
        await self.refresh_button_color()

    async def set_brightness(self, brightness: int | None):
        if brightness is not None:
            await self.write_command(Commands.SET_BRIGHTNESS, bytearray(pack("B", brightness)))

    async def vibrate(self, pattern: int | None = None):
        """Vibrate with `pattern`, or with the pattern configured in `vibration` (if any)."""
        pattern = self.vibration if pattern is None else pattern
        if pattern is not None:
            await self.write_command(Commands.SET_VIBRATION, bytearray([pattern]))

    async def check_idle(self):
        """Dim the screen and turn off the buttons after `idle_timeout` seconds without input."""
        if self.idle or not self.idle_timeout:
            return
        if monotonic() - self.last_input < self.idle_timeout:
            return
        self.idle = True
        await self.set_brightness(self.idle_brightness)
        await self.refresh_button_color()

    async def wake_up(self):
        self.idle = False
        assert self.configuration
        await self.set_brightness(self.configuration.get("brightness", DEFAULT_BRIGHTNESS))
        await self.refresh_button_color()

    async def write(
        self,
        buff,
    ):
        assert self.writer
        if len(buff) > 0xFF:
            prep = bytearray(0 for _ in range(14))
            prep[0] = 0x82
            prep[1] = 0xFF
            prep[6:10] = pack("!I", len(buff))

        else:
            prep = bytearray(0 for _ in range(6))
            prep[0] = 0x82
            prep[1] = 0x80 + len(buff)

        self.writer.write(prep)
        self.writer.write(buff)
        await wait_for(self.writer.drain(), timeout=self.timeout)

    def get_next_transaction_id(self):
        self.transaction_id += 1
        if self.transaction_id >= 256:
            self.transaction_id = 1
        return self.transaction_id

    async def write_command(self, command: Commands, payload: bytearray):
        transaction_id = self.get_next_transaction_id()
        buff = bytearray([0])
        buff.append(command.value)  # command
        buff.append(transaction_id)  # transaction id
        buff.extend(payload)
        buff[0] = min([0xFF, len(buff)])
        await self.write(buff)

    async def handle_command(self, payload):
        command = Commands(payload[0])
        if command in (Commands.BUTTON_PRESS, Commands.KNOB_ROTATE, Commands.TOUCH, Commands.TOUCH_END):
            self.last_input = monotonic()
            if self._swallow_until is not None:
                # The rest of the press that woke the device up.
                if command == self._swallow_until:
                    self._swallow_until = None
                return
            if self.idle:
                await self.wake_up()
                self._swallow_until = WAKE_RELEASE.get(command)
                return
        handler = self.handlers.get(command)
        if handler:
            await handler(payload[1:])
        else:
            await self._debug_print(payload[1:], command)

    def get_subscreen_name(self, x_axis: int, y_axis: int) -> str | None:
        for name, display in self.subdisplays.items():
            after_x = x_axis >= display["x"]
            before_x_end = x_axis <= display["x"] + display["width"]
            after_y = y_axis >= display["y"]
            before_y_end = y_axis <= display["y"] + display["height"]
            if after_x and before_x_end and after_y and before_y_end:
                return name
        return None

    async def handle_button_press(self, payload: bytearray):
        button_index = unpack("!H", payload[0:2])[0]
        key = self.button_indexes[button_index]
        command = "unpress" if bool(payload[2]) else "press"
        await self.pages[self.current_page].handle_command(key, command)

    async def handle_knob_rotate(self, payload: bytearray):
        button_index = unpack("!H", payload[0:2])[0]
        key = self.button_indexes[button_index]
        right = payload[2] == 1
        command = "rotate"
        await self.pages[self.current_page].handle_command(key, command, right)

    async def handle_touch(self, payload: bytearray):
        x_axis = unpack("!H", payload[2:4])[0]
        y_axis = unpack("!H", payload[4:6])[0]
        subscreen_name = self.get_subscreen_name(x_axis, y_axis)
        await self.pages[self.current_page].handle_command(subscreen_name, "touch", x_axis, y_axis)

    async def handle_touch_end(self, payload):
        x_axis = unpack("!H", payload[2:4])[0]
        y_axis = unpack("!H", payload[4:6])[0]
        subscreen_name = self.get_subscreen_name(x_axis, y_axis)
        await self.pages[self.current_page].handle_command(
            subscreen_name, "touch_end", x_axis, y_axis
        )

    async def _debug_print(self, payload, command=None):
        ic(command, payload)

    async def _ignore_command(self, payload):
        ...

    def get_button_color(self, button_name: str) -> list[int]:
        if self.idle:
            return [0, 0, 0]
        button = self.pages[self.current_page].action_resolvers.get(button_name)
        if button is None or not hasattr(button, "get_color"):
            return [0, 0, 0]
        try:
            return [int(part) for part in button.get_color()]
        except Exception as error:
            print(f"[{button_name}: color failed: {error!r}]")
            return [0, 0, 0]

    async def refresh_button_color(self):
        """Send the colors of the round buttons that changed since they were last sent."""
        for button_name in self.buttons:
            color = self.get_button_color(button_name)
            if self._button_colors.get(button_name) == color:
                continue
            self._button_colors[button_name] = color
            payload = bytearray([self.get_index(button_name)] + color)
            await self.write_command(Commands.SET_COLOR, payload)

    def get_index(self, name):
        return self._index_by_name[name]


class LoupeDeckLive(LPDevice):
    display_id = b"\x00M"
    display_mode = "BGR;16"
    width = 480
    height = 270
    subdisplays = {
        "key1": {
            "x": 64,
            "y": 0,
            "width": 84,
            "height": 84,
        },
        "key2": {
            "x": 155,
            "y": 0,
            "width": 84,
            "height": 84,
        },
        "key3": {
            "x": 245,
            "y": 0,
            "width": 84,
            "height": 84,
        },
        "key4": {
            "x": 325,
            "y": 0,
            "width": 84,
            "height": 84,
        },
        "key5": {
            "x": 64,
            "y": 90,
            "width": 84,
            "height": 84,
        },
        "key6": {
            "x": 155,
            "y": 90,
            "width": 84,
            "height": 84,
        },
        "key7": {
            "x": 245,
            "y": 90,
            "width": 84,
            "height": 84,
        },
        "key8": {
            "x": 325,
            "y": 90,
            "width": 84,
            "height": 84,
        },
        "key9": {
            "x": 64,
            "y": 180,
            "width": 84,
            "height": 84,
        },
        "key10": {
            "x": 155,
            "y": 180,
            "width": 84,
            "height": 84,
        },
        "key11": {
            "x": 245,
            "y": 180,
            "width": 84,
            "height": 84,
        },
        "key12": {
            "x": 325,
            "y": 180,
            "width": 84,
            "height": 84,
        },
        "knob1": {
            "x": 0,
            "y": 0,
            "width": 60,
            "height": 90,
        },
        "knob2": {
            "x": 0,
            "y": 91,
            "width": 60,
            "height": 90,
        },
        "knob3": {
            "x": 0,
            "y": 181,
            "width": 60,
            "height": 90,
        },
        "knob4": {
            "x": 420,
            "y": 0,
            "width": 60,
            "height": 90,
        },
        "knob5": {
            "x": 420,
            "y": 91,
            "width": 60,
            "height": 90,
        },
        "knob6": {
            "x": 420,
            "y": 181,
            "width": 60,
            "height": 90,
        },
    }

    button_indexes = {
        1: "knob1",
        2: "knob2",
        3: "knob3",
        4: "knob4",
        5: "knob5",
        6: "knob6",
        7: "main",
        8: "button1",
        9: "button2",
        10: "button3",
        11: "button4",
        12: "button5",
        13: "button6",
        14: "button7",
    }

    buttons = [
        "button1",
        "button2",
        "button3",
        "button4",
        "button5",
        "button6",
        "button7",
    ]
