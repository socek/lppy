import asyncio

from lppy.driver import page as page_module
from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import ScreenKey
from lppy.tests.helpers import FakePlugin
from lppy.tests.helpers import make_device

EVENTS: list[str] = []


class RecordingKey(ScreenKey):
    async def touch(self, x_axis, y_axis):
        await super().touch(x_axis, y_axis)
        EVENTS.append(f"{self.configuration['tag']}:touch")

    async def touch_end(self, x_axis, y_axis):
        await super().touch_end(x_axis, y_axis)
        EVENTS.append(f"{self.configuration['tag']}:touch_end")


class RecordingButton(Button):
    async def press(self):
        EVENTS.append(f"{self.configuration['tag']}:press")

    async def unpress(self):
        EVENTS.append(f"{self.configuration['tag']}:unpress")


PLUGIN = FakePlugin("test", {"key": RecordingKey, "button": RecordingButton})


def key(tag, **gestures):
    return {"plugin": "test", "type": "key", "tag": tag, **gestures}


def setup(slots, monkeypatch):
    EVENTS.clear()
    monkeypatch.setattr(page_module, "HOLD_TIME", 0.05)
    monkeypatch.setattr(page_module, "DOUBLE_TAP_TIME", 0.05)
    return make_device({"1": slots}, [PLUGIN]).pages["1"]


async def tap(page, slot="key1", hold_for=0.0):
    await page.handle_command(slot, "touch", 1, 1)
    await asyncio.sleep(hold_for)
    await page.handle_command(slot, "touch_end", 1, 1)


def test_without_gestures_the_action_runs_at_once(monkeypatch):
    page = setup({"key1": key("main")}, monkeypatch)

    async def scenario():
        await page.handle_command("key1", "touch", 1, 1)
        assert EVENTS == ["main:touch"]

    asyncio.run(scenario())


def test_hold_runs_the_hold_action_only(monkeypatch):
    page = setup({"key1": key("main", hold=key("hold"))}, monkeypatch)
    asyncio.run(tap(page, hold_for=0.1))
    assert EVENTS == ["hold:touch", "hold:touch_end"]


def test_short_tap_with_hold_configured_runs_main(monkeypatch):
    page = setup({"key1": key("main", hold=key("hold"))}, monkeypatch)
    asyncio.run(tap(page))
    assert EVENTS == ["main:touch", "main:touch_end"]


def test_double_tap(monkeypatch):
    page = setup({"key1": key("main", double_tap=key("double"))}, monkeypatch)

    async def scenario():
        await tap(page)
        await tap(page)
        await asyncio.sleep(0.1)

    asyncio.run(scenario())
    assert EVENTS == ["double:touch", "double:touch_end"]


def test_single_tap_waits_for_a_possible_second_one(monkeypatch):
    page = setup({"key1": key("main", double_tap=key("double"))}, monkeypatch)

    async def scenario():
        await tap(page)
        assert EVENTS == []
        await asyncio.sleep(0.1)

    asyncio.run(scenario())
    assert EVENTS == ["main:touch", "main:touch_end"]


def test_repeated_touch_events_count_as_one_press(monkeypatch):
    page = setup({"key1": key("main", hold=key("hold"))}, monkeypatch)

    async def scenario():
        for _ in range(3):  # the device repeats touch events while the finger moves
            await page.handle_command("key1", "touch", 1, 1)
        await page.handle_command("key1", "touch_end", 1, 1)

    asyncio.run(scenario())
    assert EVENTS == ["main:touch", "main:touch_end"]


def test_gesture_can_run_a_button_action_on_a_key(monkeypatch):
    button = {"plugin": "test", "type": "button", "tag": "btn"}
    page = setup({"key1": key("main", hold=button)}, monkeypatch)
    asyncio.run(tap(page, hold_for=0.1))
    assert EVENTS == ["btn:press", "btn:unpress"]


def test_gesture_resolvers_get_state_updates(monkeypatch):
    page = setup({"key1": key("main", hold=key("hold"))}, monkeypatch)
    tags = [resolver.configuration["tag"] for resolver in page.get_all_resolvers()]
    assert tags == ["main", "hold"]


def test_resolvers_know_their_plugin(monkeypatch):
    page = setup({"key1": key("main")}, monkeypatch)
    assert page.action_resolvers["key1"].plugin is PLUGIN


def test_actions_of_missing_plugins_are_skipped(monkeypatch):
    page = setup({"key1": {"plugin": "off", "type": "x"}, "key2": key("main", hold={"plugin": "off", "type": "x"})}, monkeypatch)
    assert list(page.action_resolvers) == ["key2"]
    assert "key2" not in page.gestures
