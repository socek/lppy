import asyncio
from struct import pack

from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.consts import Commands
from lppy.tests.helpers import FakePlugin
from lppy.tests.helpers import frames
from lppy.tests.helpers import make_device
from lppy.tests.helpers import run


class ColorButton(Button):
    color = [1, 2, 3]

    def get_color(self):
        return self.color

    async def press(self):
        self.pressed = True

    async def unpress(self):
        pass


PLUGIN = FakePlugin("test", {"color": ColorButton})


def touch_payload(x, y, command=Commands.TOUCH):
    return bytearray([command.value, 0, 0]) + pack("!HH", x, y)


class TestFrames:
    def test_short_frame_has_6_byte_header(self):
        device = make_device({"1": {}})
        run(device.write_command(Commands.SET_BRIGHTNESS, bytearray([5])))
        data = device.writer.data
        assert data[:6] == bytes([0x82, 0x80 + 4, 0, 0, 0, 0])
        assert data[6:] == bytes([4, Commands.SET_BRIGHTNESS.value, 1, 5])

    def test_long_frame_has_14_byte_header_with_length(self):
        device = make_device({"1": {}})
        run(device.write_command(Commands.FRAMEBUFF, bytearray(300)))
        data = device.writer.data
        assert data[:2] == bytes([0x82, 0xFF])
        assert int.from_bytes(data[6:10], "big") == 303
        assert data[14] == 0xFF  # the length byte is capped

    def test_transaction_id_wraps_to_1(self):
        device = make_device({"1": {}})
        device.transaction_id = 254
        assert [device.get_next_transaction_id() for _ in range(3)] == [255, 1, 2]

    def test_touch_maps_to_screen_area(self):
        device = make_device({"1": {}})
        assert device.get_subscreen_name(70, 10) == "key1"
        assert device.get_subscreen_name(430, 200) == "knob6"
        assert device.get_subscreen_name(152, 10) is None  # between keys


class TestButtonColors:
    def test_sends_only_changed_colors(self):
        device = make_device({"1": {"button2": {"plugin": "test", "type": "color"}}}, [PLUGIN])
        run(device.refresh_button_color())
        assert len(frames(device.writer.data)) == 7  # every button once

        device.writer.data.clear()
        run(device.refresh_button_color())
        assert frames(device.writer.data) == []

        device.pages["1"].action_resolvers["button2"].color = [9, 9, 9]
        run(device.refresh_button_color())
        assert frames(device.writer.data) == [(Commands.SET_COLOR.value, bytes([9, 9, 9, 9]))]

    def test_send_configuration_resends_all(self):
        device = make_device({"1": {}}, brightness=4)
        run(device.refresh_button_color())
        device.writer.data.clear()
        run(device.send_configuration())
        sent = frames(device.writer.data)
        assert sent[0] == (Commands.SET_BRIGHTNESS.value, bytes([4]))
        assert len(sent) == 8


class TestVibration:
    def test_touch_vibrates_when_configured(self):
        device = make_device({"1": {"button1": {"plugin": "test", "type": "color"}}}, [PLUGIN], vibration="short")
        device.pages["1"].action_resolvers["key1"] = ScreenKey()  # any action on the key
        run(device.handle_command(touch_payload(70, 10)))
        assert (Commands.SET_VIBRATION.value, bytes([0x01])) in frames(device.writer.data)

    def test_no_vibration_by_default(self):
        device = make_device({"1": {}})
        device.pages["1"].action_resolvers["key1"] = ScreenKey()
        run(device.handle_command(touch_payload(70, 10)))
        assert all(command != Commands.SET_VIBRATION.value for command, _ in frames(device.writer.data))


class TestIdle:
    def make(self):
        device = make_device(
            {"1": {"button1": {"plugin": "test", "type": "color"}}},
            [PLUGIN],
            brightness=8,
            idle_timeout=30,
            idle_brightness=1,
        )
        run(device.refresh_button_color())
        device.writer.data.clear()
        return device

    def test_dims_after_timeout_and_turns_buttons_off(self):
        device = self.make()
        run(device.check_idle())
        assert not device.idle  # not yet

        device.last_input -= 31
        run(device.check_idle())
        sent = frames(device.writer.data)
        assert device.idle
        assert sent[0] == (Commands.SET_BRIGHTNESS.value, bytes([1]))
        assert (Commands.SET_COLOR.value, bytes([8, 0, 0, 0])) in sent

    def test_wake_up_press_does_not_reach_the_action(self):
        device = self.make()
        device.last_input -= 31
        run(device.check_idle())
        device.writer.data.clear()
        button = device.pages["1"].action_resolvers["button1"]

        press = bytearray([Commands.BUTTON_PRESS.value]) + pack("!H", 8) + bytes([0])
        release = bytearray([Commands.BUTTON_PRESS.value]) + pack("!H", 8) + bytes([1])
        run(device.handle_command(press))
        run(device.handle_command(release))
        assert not device.idle
        assert not hasattr(button, "pressed")
        assert frames(device.writer.data)[0] == (Commands.SET_BRIGHTNESS.value, bytes([8]))

        run(device.handle_command(press))  # the next press works again
        assert button.pressed

    def test_no_timeout_never_dims(self):
        device = make_device({"1": {}})
        device.last_input -= 10_000
        asyncio.run(device.check_idle())
        assert not device.idle
