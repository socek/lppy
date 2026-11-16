import asyncio
from time import time

from PIL import Image

from lppy.plugins.homeassistant import keys
from lppy.plugins.homeassistant import knobs
from lppy.plugins.homeassistant.api import resample
from lppy.plugins.homeassistant.common import LOCKED_COLOR
from lppy.plugins.homeassistant.common import ON_COLOR
from lppy.plugins.homeassistant.common import UNLOCKED_COLOR
from lppy.plugins.homeassistant.common import parse_data
from lppy.plugins.homeassistant.plugin import HomeAssistantPlugin


class FakeClient:
    def __init__(self, states=None, history=()):
        self.states = states or {}
        self.calls: list[tuple[str, str, dict]] = []
        self._history = list(history)

    async def state(self, entity_id):
        return self.states.get(entity_id)

    async def call_service(self, domain, service, **data):
        self.calls.append((domain, service, data))
        return True

    async def history(self, entity_id, hours):
        return self._history


class Plugin:
    def __init__(self, client):
        self.client = client


def entity(entity_id, state, **attributes):
    return {entity_id: {"entity_id": entity_id, "state": state, "attributes": attributes}}


def make(cls, client, **configuration):
    resolver = cls()
    resolver.plugin = Plugin(client)
    resolver.setUp(None, "key1", {"name": "", **configuration})
    asyncio.run(resolver.update_state())
    return resolver


def run(coroutine):
    return asyncio.run(coroutine)


def test_lock_colors_and_toggle():
    client = FakeClient(entity("lock.door", "unlocked"))
    lock = make(keys.ToggleSK, client, entity_id="lock.door")
    assert lock.get_paint_configuration()["background"] == UNLOCKED_COLOR
    run(lock.touch(0, 0))
    assert client.calls[-1] == ("lock", "lock", {"entity_id": "lock.door"})
    lock.last_touch = None  # no touch highlight
    client.states["lock.door"]["state"] = "locked"
    run(lock.update_state())
    assert lock.get_paint_configuration()["background"] == LOCKED_COLOR


def test_button_entity_is_pressed():
    client = FakeClient(entity("button.doorbell", "unknown"))
    run(make(keys.ToggleButton, client, entity_id="button.doorbell").press())
    assert client.calls[-1][:2] == ("button", "press")


def test_service_with_json_data_and_flash():
    client = FakeClient()
    service = make(keys.ServiceSK, client, service="light.turn_on", entity_id="light.desk", data='{"brightness_pct": 30}')
    run(service.touch(0, 0))
    assert client.calls[-1] == ("light", "turn_on", {"brightness_pct": 30, "entity_id": "light.desk"})
    assert service.get_paint_configuration()["text"] == "OK"


def test_service_button_without_entity_is_lit():
    button = make(keys.ServiceButton, FakeClient(), service="notify.phone")
    assert button.get_color() == [0x0A, 0x3A, 0x6A]


def test_parse_data():
    assert parse_data({"a": 1}) == {"a": 1}
    assert parse_data('{"a": 1}') == {"a": 1}
    assert parse_data("not json") == {}
    assert parse_data(None) == {}


def test_cover_shows_position_and_runs_the_action():
    client = FakeClient(entity("cover.blinds", "open", current_position=40))
    cover = make(keys.CoverSK, client, entity_id="cover.blinds", action="close")
    assert cover.get_paint_configuration()["text"] == "40%"
    run(cover.touch(0, 0))
    assert client.calls[-1][:2] == ("cover", "close_cover")


def test_media_shows_title_and_mutes():
    client = FakeClient(entity("media_player.tv", "playing", media_title="Song", is_volume_muted=False))
    media = make(keys.MediaSK, client, entity_id="media_player.tv", action="mute")
    assert media.get_paint_configuration()["text"] == "Song"
    run(media.touch(0, 0))
    assert client.calls[-1] == ("media_player", "volume_mute", {"entity_id": "media_player.tv", "is_volume_muted": True})


def test_select_goes_to_the_next_option():
    client = FakeClient(entity("input_select.mode", "Home"))
    select = make(keys.SelectSK, client, entity_id="input_select.mode")
    assert select.get_paint_configuration()["text"] == "Home"
    run(select.touch(0, 0))
    assert client.calls[-1] == ("input_select", "select_next", {"entity_id": "input_select.mode", "cycle": True})


def test_chart_draws_history():
    now = time()
    client = FakeClient(entity("sensor.temp", "21.5", unit_of_measurement="°C"), history=[(now - 7200, 19.0), (now - 3600, 20.0)])
    chart = make(keys.ChartSK, client, entity_id="sensor.temp", hours="3")
    config = chart.get_paint_configuration()
    assert config["text"] == "21.5°C"
    assert config["chart"][0] == 19.0 and config["chart"][-1] == 21.5
    image = Image.new("RGB", (84, 84), "black")
    chart.paint_image(image, config)
    assert image.getbbox() is not None


def test_resample_holds_the_last_value():
    assert resample([(0, 1.0), (10, 5.0)], 0, 20, 5) == [1.0, 1.0, 5.0, 5.0, 5.0]
    assert resample([], 0, 1, 3) == []


def test_knob_turns_add_up_before_the_state_updates():
    client = FakeClient(entity("light.desk", "on", brightness=128))
    knob = make(knobs.BrightnessCK, client, entity_id="light.desk", step="10")
    run(knob.rotate(True))
    run(knob.rotate(True))
    assert client.calls[-1] == ("light", "turn_on", {"entity_id": "light.desk", "brightness_pct": 70})
    assert knob.get_paint_configuration()["percentage"] == "70%"


def test_brightness_to_zero_turns_off():
    client = FakeClient(entity("light.desk", "on", brightness=10))
    knob = make(knobs.BrightnessCK, client, entity_id="light.desk")
    run(knob.rotate(False))
    assert client.calls[-1][:2] == ("light", "turn_off")


def test_climate_knob():
    client = FakeClient(entity(
        "climate.room", "heat", temperature=21, current_temperature=20.4, min_temp=7, max_temp=30,
        target_temp_step=0.5, hvac_action="heating",
    ))
    knob = make(knobs.ClimateCK, client, entity_id="climate.room")
    config = knob.get_paint_configuration()
    assert config["percentage"] == "21°" and config["additional_text"] == "now 20.4°"
    assert config["backbox_color"] == ON_COLOR
    run(knob.rotate(True))
    assert client.calls[-1] == ("climate", "set_temperature", {"entity_id": "climate.room", "temperature": 21.5})
    run(knob.press())
    assert client.calls[-1][:2] == ("climate", "turn_off")


def test_hue_wraps_around():
    client = FakeClient(entity("light.strip", "on", hs_color=[355, 80]))
    knob = make(knobs.HueCK, client, entity_id="light.strip")
    run(knob.rotate(True))
    assert client.calls[-1] == ("light", "turn_on", {"entity_id": "light.strip", "hs_color": [5, 80]})


def test_number_stays_within_bounds():
    client = FakeClient(entity("input_number.x", "9", min=0, max=10, step=2))
    knob = make(knobs.NumberCK, client, entity_id="input_number.x")
    run(knob.rotate(True))
    assert client.calls[-1] == ("input_number", "set_value", {"entity_id": "input_number.x", "value": 10.0})


def test_media_volume_and_offline_knob():
    client = FakeClient(entity("media_player.tv", "on", volume_level=0.25, is_volume_muted=True))
    knob = make(knobs.MediaVolumeCK, client, entity_id="media_player.tv")
    config = knob.get_paint_configuration()
    assert config["percentage"] == "25%" and config["additional_text"] == "MUTED"
    missing = make(knobs.FanSpeedCK, client, entity_id="fan.none")
    assert missing.get_paint_configuration()["percentage"] == "(off)"


def test_plugin_offers_all_actions():
    resolvers = HomeAssistantPlugin().get_action_resolvers()
    assert {"toggle", "service", "chart", "climate", "hue", "select_knob", "cover_button"} <= set(resolvers)
