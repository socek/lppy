import asyncio

import pytest

from lppy.plugins.obs import keys
from lppy.plugins.obs import knobs
from lppy.plugins.obs.models import ObsClient
from lppy.plugins.obs.models import format_ms
from lppy.plugins.obs.models import format_timecode
from lppy.plugins.obs.plugin import ObsPlugin


class FakeConnection:
    """Answers requests from `answers`: name -> response data, a function of the request data,
    or None for a refused request."""

    def __init__(self, answers):
        self.answers = answers
        self.calls: list[tuple[str, dict]] = []

    def call(self, request):
        self.calls.append((request.name, request.dataout))
        answer = self.answers.get(request.name)
        if callable(answer):
            answer = answer(**request.dataout)
        request.input(answer or {}, answer is not None)
        return request

    def disconnect(self):
        pass


@pytest.fixture
def connection(monkeypatch):
    client = ObsClient()
    fake = FakeConnection({})
    client._connection = fake  # type: ignore[assignment]
    for module in (keys, knobs):
        monkeypatch.setattr(module, "obs", client)
    return fake


def make(cls, **configuration):
    resolver = cls()
    resolver.setUp(None, "key1", {"name": "", **configuration})
    return resolver


def run(coroutine):
    return asyncio.run(coroutine)


def test_timecodes():
    assert format_timecode("00:12:34.567") == "12:34"
    assert format_timecode("01:02:03.000") == "1:02:03"
    assert format_timecode(None) == ""
    assert format_ms(61_500) == "1:01"


def test_queries_are_shared_until_an_action(connection):
    client = keys.obs
    connection.answers["GetRecordStatus"] = {"outputActive": False}
    run(client.query("GetRecordStatus"))
    run(client.query("GetRecordStatus"))
    assert len(connection.calls) == 1
    run(client.request("ToggleRecord"))
    run(client.query("GetRecordStatus"))
    assert [name for name, _ in connection.calls] == ["GetRecordStatus", "ToggleRecord", "GetRecordStatus"]


def test_lost_connection_is_dropped(connection):
    def broken(**data):
        raise OSError("closed")

    connection.answers["GetVersion"] = broken
    assert keys.obs.call("GetVersion") is None
    assert not keys.obs.is_connected


def test_record_shows_time_and_pause(connection):
    record = make(keys.KEYS["record"])
    connection.answers["GetRecordStatus"] = {"outputActive": True, "outputPaused": False, "outputTimecode": "00:01:05.100"}
    run(record.update_state())
    config = record.get_paint_configuration()
    assert config["background"] == keys.RED and config["text"] == "01:05"

    connection.answers["GetRecordStatus"] = {"outputActive": True, "outputPaused": True, "outputTimecode": "00:01:05.100"}
    keys.obs._cache.clear()
    run(record.update_state())
    assert record.get_paint_configuration()["background"] == keys.ORANGE

    run(record.touch(0, 0))
    assert connection.calls[-1] == ("ToggleRecord", {})


def test_offline_key_is_grey(connection):
    keys.obs._connection = None
    keys.obs._next_connect_attempt = float("inf")
    stream = make(keys.KEYS["stream"])
    run(stream.update_state())
    config = stream.get_paint_configuration()
    assert config["background"] == keys.OFFLINE and config["text"] == "(off)"


def test_scene_on_air_and_in_preview(connection):
    connection.answers.update(
        GetCurrentProgramScene={"currentProgramSceneName": "Live"},
        GetStudioModeEnabled={"studioModeEnabled": True},
        GetCurrentPreviewScene={"currentPreviewSceneName": "Next"},
    )
    live, upcoming = make(keys.SetScene, scene="Live"), make(keys.SetScene, scene="Next", target="preview")
    run(live.update_state())
    run(upcoming.update_state())
    assert live.get_paint_configuration()["background"] == keys.GREEN
    assert upcoming.get_paint_configuration()["background"] == keys.ORANGE

    run(upcoming.touch(0, 0))
    assert connection.calls[-1] == ("SetCurrentPreviewScene", {"sceneName": "Next"})


def test_source_visibility_toggles_the_item(connection):
    connection.answers.update(
        GetCurrentProgramScene={"currentProgramSceneName": "Live"},
        GetSceneItemId={"sceneItemId": 7},
        GetSceneItemEnabled={"sceneItemEnabled": True},
    )
    source = make(keys.KEYS["source_visibility"], source="Camera")
    run(source.update_state())
    assert source.get_paint_configuration()["background"] == keys.GREEN
    run(source.touch(0, 0))
    assert connection.calls[-1] == (
        "SetSceneItemEnabled", {"sceneName": "Live", "sceneItemId": 7, "sceneItemEnabled": False},
    )


def test_unknown_source_is_grey(connection):
    connection.answers["GetCurrentProgramScene"] = {"currentProgramSceneName": "Live"}
    source = make(keys.KEYS["source_visibility"], source="Nope")
    run(source.update_state())
    assert source.get_paint_configuration()["background"] == keys.OFFLINE
    run(source.touch(0, 0))
    assert all(name != "SetSceneItemEnabled" for name, _ in connection.calls)


def test_buttons(connection):
    connection.answers.update(GetInputMute={"inputMuted": True}, GetVersion={})
    mute = make(keys.BUTTONS["input_mute_button"], input_name="Mic")
    hotkey = make(keys.BUTTONS["hotkey_button"], hotkey="OBSBasic.Screenshot")
    run(mute.update_state())
    run(hotkey.update_state())
    assert mute.get_color() == [0xA0, 0x18, 0x18]
    assert hotkey.get_color() == [0x0A, 0x3A, 0x6A]
    run(hotkey.press())
    assert connection.calls[-1] == ("TriggerHotkeyByName", {"hotkeyName": "OBSBasic.Screenshot"})


def test_save_replay_flashes(connection):
    connection.answers.update(GetReplayBufferStatus={"outputActive": True}, SaveReplayBuffer={})
    save = make(keys.KEYS["save_replay"])
    run(save.update_state())
    run(save.touch(0, 0))
    assert save.get_paint_configuration()["text"] == "saved"


def test_media_play_pause(connection):
    connection.answers.update(
        GetMediaInputStatus={"mediaState": "OBS_MEDIA_STATE_PLAYING", "mediaCursor": 5000, "mediaDuration": 65000},
        TriggerMediaInputAction={},
    )
    media = make(keys.KEYS["media"], input_name="Intro")
    run(media.update_state())
    assert media.get_paint_configuration()["text"] == "0:05/1:05"
    run(media.touch(0, 0))
    assert connection.calls[-1][1]["mediaAction"] == "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_PAUSE"


def test_stats_warns_about_new_dropped_frames(connection):
    stats = make(keys.Stats)
    connection.answers["GetStats"] = {"cpuUsage": 4.2, "activeFps": 60.0, "outputSkippedFrames": 0, "renderSkippedFrames": 1}
    run(stats.update_state())
    assert stats.get_paint_configuration()["text"] == "CPU 4%\n60 fps\ndrop 1"
    connection.answers["GetStats"] = {"cpuUsage": 4.2, "activeFps": 60.0, "outputSkippedFrames": 3, "renderSkippedFrames": 1}
    keys.obs._cache.clear()
    run(stats.update_state())
    assert stats.get_paint_configuration()["background"] == keys.ORANGE


def test_scene_knob_picks_then_switches(connection):
    connection.answers.update(
        GetSceneList={"scenes": [{"sceneName": "C"}, {"sceneName": "B"}, {"sceneName": "A"}]},
        GetCurrentProgramScene={"currentProgramSceneName": "A"},
        GetStudioModeEnabled={"studioModeEnabled": False},
    )
    knob = make(knobs.SceneKnob)
    run(knob.update_state())
    assert knob.scenes == ["A", "B", "C"]
    assert knob.get_paint_configuration() == {"background": keys.GREEN, "text": "A"}
    run(knob.rotate(True))
    assert knob.get_paint_configuration() == {"background": "black", "text": "B"}
    run(knob.press())
    assert connection.calls[-1] == ("SetCurrentProgramScene", {"sceneName": "B"})


def test_volume_knob(connection):
    connection.answers.update(GetInputVolume={"inputVolumeDb": 0.0}, GetInputMute={"inputMuted": False})
    knob = make(knobs.InputVolume, input_name="Mic", step="10")
    run(knob.update_state())
    assert knob.get_paint_configuration()["percentage"] == 100
    run(knob.rotate(False))
    name, data = connection.calls[-1]
    assert name == "SetInputVolume" and data["inputVolumeDb"] < 0


def test_plugin_lists_keys_buttons_and_knobs():
    plugin = ObsPlugin()
    plugin.setUp(None, {"plugins": {"obs": {"port": "4456"}}})
    resolvers = plugin.get_action_resolvers()
    assert {"set_scene", "record", "record_button", "stats", "scenes", "input_volume"} <= set(resolvers)
    assert keys.obs.address == ("localhost", 4456, "")
